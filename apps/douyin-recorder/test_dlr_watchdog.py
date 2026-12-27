import json
import importlib.util
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock


MODULE_PATH = Path(__file__).with_name("dlr_watchdog.py")
MODULE_SPEC = importlib.util.spec_from_file_location("dlr_watchdog", MODULE_PATH)
watchdog = importlib.util.module_from_spec(MODULE_SPEC)
MODULE_SPEC.loader.exec_module(watchdog)


class WatchdogTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.state_file = Path(self.temp_dir.name) / "state.json"
        self.state_patch = mock.patch.object(watchdog, "STATE_FILE", self.state_file)
        self.state_patch.start()
        self.log_patch = mock.patch.object(watchdog, "log", mock.Mock())
        self.log_patch.start()
        self.lease = {
            "instance_id": "test-instance",
            "pid": 123,
            "process_started_at": time.time() - 500,
        }
        self.lease_patch = mock.patch.object(
            watchdog, "read_lease", side_effect=lambda: self.lease
        )
        self.lease_patch.start()
        watchdog._main_seen_at = None
        watchdog._resume_grace_until = 0.0
        watchdog._unverified_snapshot = ("", 0)

    def tearDown(self):
        self.lease_patch.stop()
        self.log_patch.stop()
        self.state_patch.stop()
        self.temp_dir.cleanup()

    def test_failed_alert_is_saved_and_retried(self):
        with mock.patch.object(watchdog, "send_feishu", return_value=False):
            self.assertTrue(watchdog.queue_alert("test message", "test-key"))

        saved = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.assertEqual(len(saved["pending_alerts"]), 1)
        self.assertEqual(saved["pending_alerts"][0]["attempts"], 1)

        with mock.patch.object(watchdog, "send_feishu", return_value=True):
            self.assertEqual(watchdog.flush_pending_alerts(force=True), 0)

        saved = json.loads(self.state_file.read_text(encoding="utf-8"))
        self.assertEqual(saved["pending_alerts"], [])
        self.assertIn("test-key", saved["last_alert_keys"])

    def test_recovery_backoff_grows_and_is_capped(self):
        state = watchdog.default_state()
        with mock.patch.object(watchdog.time, "time", return_value=1000):
            self.assertEqual(watchdog.schedule_recovery_retry(state), 30)
            self.assertEqual(watchdog.schedule_recovery_retry(state), 60)
        self.assertEqual(state["next_recovery_ts"], 1060)

        state["recovery_failures"] = 99
        with mock.patch.object(watchdog.time, "time", return_value=2000):
            self.assertEqual(
                watchdog.schedule_recovery_retry(state),
                watchdog.MAX_RECOVERY_BACKOFF,
            )

    def test_newly_seen_process_gets_startup_grace(self):
        stale_health = {
            **self.lease,
            "last_heartbeat_ts": time.time() - 1000,
            "last_cycle_ts": time.time() - 1000,
            "consecutive_cycle_failures": 0,
        }
        with (
            mock.patch.object(watchdog, "is_main_running", return_value=True),
            mock.patch.object(watchdog, "read_health", return_value=stale_health),
            mock.patch.object(watchdog, "kill_main_tree") as kill,
        ):
            self.assertFalse(watchdog.check_once(do_restart=True))
            kill.assert_not_called()

    def test_resume_gap_activates_grace(self):
        now = time.time()
        with mock.patch.object(watchdog.time, "time", return_value=now):
            self.assertTrue(
                watchdog.update_resume_grace(now - 600, interval=60, heartbeat_stale=180)
            )
        self.assertGreater(watchdog._resume_grace_until, now)

    def test_healthy_process_does_not_restart(self):
        now = time.time()
        health = {
            **self.lease,
            "last_heartbeat_ts": now,
            "last_cycle_ts": now,
            "last_monitor_success_ts": now,
            "consecutive_cycle_failures": 0,
            "consecutive_monitor_failures": 0,
            "monitoring_count": 1,
            "disk_free_gb": 100,
            "disk_limit_gb": 1,
        }
        watchdog._main_seen_at = now - 300
        with (
            mock.patch.object(watchdog, "is_main_running", return_value=True),
            mock.patch.object(watchdog, "read_health", return_value=health),
            mock.patch.object(watchdog, "kill_main_tree") as kill,
            mock.patch.object(watchdog, "start_main") as start,
        ):
            self.assertFalse(watchdog.check_once(do_restart=True))
            kill.assert_not_called()
            start.assert_not_called()

    def test_stale_monitor_probe_is_unhealthy(self):
        now = time.time()
        health = {
            **self.lease,
            "last_heartbeat_ts": now,
            "last_cycle_ts": now,
            "last_monitor_success_ts": now - 1000,
            "consecutive_cycle_failures": 0,
            "consecutive_monitor_failures": 1,
            "monitoring_count": 1,
        }
        watchdog._main_seen_at = now - 300
        with (
            mock.patch.object(watchdog, "is_main_running", return_value=True),
            mock.patch.object(watchdog, "read_health", return_value=health),
        ):
            self.assertTrue(
                watchdog.check_once(do_restart=False, business_stale=900)
            )

    def test_mismatched_instance_is_unhealthy(self):
        now = time.time()
        health = {
            **self.lease,
            "instance_id": "old-instance",
            "last_heartbeat_ts": now,
            "last_cycle_ts": now,
            "last_monitor_success_ts": now,
            "consecutive_cycle_failures": 0,
            "consecutive_monitor_failures": 0,
            "monitoring_count": 1,
        }
        watchdog._main_seen_at = now - 300
        with (
            mock.patch.object(watchdog, "is_main_running", return_value=True),
            mock.patch.object(watchdog, "read_health", return_value=health),
        ):
            self.assertTrue(watchdog.check_once(do_restart=False))

    def test_instance_match_includes_pid_and_start_time(self):
        self.assertTrue(watchdog.same_instance(dict(self.lease), self.lease))
        wrong_pid = dict(self.lease, pid=999)
        self.assertFalse(watchdog.same_instance(wrong_pid, self.lease))
        wrong_start = dict(self.lease, process_started_at=time.time())
        self.assertFalse(watchdog.same_instance(wrong_start, self.lease))

    def test_repeated_health_read_failures_do_not_interrupt_owned_media(self):
        with (mock.patch.object(watchdog, "is_main_running", return_value=True),
              mock.patch.object(watchdog, "read_health", return_value={}),
              mock.patch.object(watchdog, "_capture_may_be_running", return_value=True) as media,
              mock.patch.object(watchdog, "kill_main_tree") as kill,
              mock.patch.object(watchdog, "queue_alert") as alert):
            watchdog.check_once(respect_grace=False)
            watchdog.check_once(respect_grace=False)
            media.assert_not_called()
            watchdog.check_once(respect_grace=False)
            media.assert_called_once()
            kill.assert_not_called()
            alert.assert_called_once()

    def test_windows_process_match_accepts_real_headless_path(self):
        started_at = self.lease["process_started_at"]
        command = str((watchdog.SCRIPT_DIR / "start_headless.py").resolve())
        result = mock.Mock(
            returncode=0,
            stdout=json.dumps({
                "pid": self.lease["pid"],
                "created_at": started_at,
                "command_line": f'python.exe "{command}"',
            }),
        )
        with mock.patch.object(watchdog.subprocess, "run", return_value=result):
            self.assertTrue(watchdog.windows_process_matches_lease(self.lease))

    def test_windows_process_match_rejects_same_filename_outside_suite(self):
        started_at = self.lease["process_started_at"]
        result = mock.Mock(
            returncode=0,
            stdout=json.dumps({
                "pid": self.lease["pid"],
                "created_at": started_at,
                "command_line": r'python.exe C:\\Temp\\start_headless.py',
            }),
        )
        with mock.patch.object(watchdog.subprocess, "run", return_value=result):
            self.assertFalse(watchdog.windows_process_matches_lease(self.lease))

    def test_alert_text_is_plain_language(self):
        text = watchdog.build_alert_text("heartbeat_stale", recovered=True)
        self.assertIn("已经自动重新打开", text)
        self.assertNotIn("Traceback", text)
        self.assertNotIn("heartbeat", text.lower())

    def test_healthy_check_discards_stale_fault_alerts_but_keeps_other_alerts(self):
        now = time.time()
        state = watchdog.default_state()
        state["pending_alerts"] = [
            {"key": "repeated_failures", "text": "old fail", "created_at": now - 7200, "attempts": 5, "next_attempt": now + 3600},
            {"key": "monitor_stale", "text": "old stale", "created_at": now - 3600, "attempts": 2, "next_attempt": now + 1800},
            {"key": "recovered_123", "text": "recovered", "created_at": now - 600, "attempts": 1, "next_attempt": now + 60},
            {"key": "disk_low", "text": "disk low", "created_at": now - 600, "attempts": 1, "next_attempt": now + 60},
        ]
        watchdog.save_state(state)

        health = {
            **self.lease,
            "last_heartbeat_ts": now,
            "last_cycle_ts": now,
            "last_monitor_success_ts": now,
            "consecutive_cycle_failures": 0,
            "consecutive_monitor_failures": 0,
            "monitoring_count": 1,
            "disk_free_gb": 100,
            "disk_limit_gb": 1,
        }
        watchdog._main_seen_at = now - 300
        with (
            mock.patch.object(watchdog, "is_main_running", return_value=True),
            mock.patch.object(watchdog, "read_health", return_value=health),
        ):
            self.assertFalse(watchdog.check_once(do_restart=True))

        saved = json.loads(self.state_file.read_text(encoding="utf-8"))
        keys = [item["key"] for item in saved["pending_alerts"]]
        self.assertEqual(keys, ["recovered_123"])

    def test_repeated_fault_waits_for_due_time_and_resolves(self):
        now = time.time()
        health = dict(self.lease, last_cycle_ts=now, last_monitor_success_ts=now, monitoring_count=2,
                      last_heartbeat_ts=now, room_probes={'a': {'stale': True}, 'b': {'last_media_ts': now}})
        watchdog._main_seen_at = now - 300
        with (mock.patch.object(watchdog, 'is_main_running', return_value=True),
              mock.patch.object(watchdog, 'read_health', return_value=health),
              mock.patch.object(watchdog, 'start_main') as start,
              mock.patch.object(watchdog, 'send_feishu', return_value=False) as send):
            watchdog.check_once()
            watchdog.check_once()
            send.assert_called_once()
            state = watchdog.load_state()
            self.assertEqual(state['pending_alerts'][0]['attempts'], 1)
            state['pending_alerts'][0]['next_attempt'] = 0
            watchdog.save_state(state)
            watchdog._resume_grace_until = now + 60
            watchdog.check_once()
            send.assert_called_once()
            watchdog._resume_grace_until = 0
            health['room_probes']['a'] = dict(stale=False, last_success_ts=now)
            watchdog.check_once()
            send.assert_called_once()
            self.assertFalse(watchdog.load_state()['pending_alerts'])
            start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
