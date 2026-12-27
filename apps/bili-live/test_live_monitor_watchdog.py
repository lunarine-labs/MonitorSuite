#!/usr/bin/env python3
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import live_monitor_watchdog as wd


class TestWatchdogMessages(unittest.TestCase):
    def test_recovered_message_is_plain_language(self):
        text = wd.build_alert_text("heartbeat_stale", True, stale=300)
        self.assertIn("超过 5 分钟没有完成检查", text)
        self.assertIn("已经自动重新打开", text)
        self.assertIn("你不用操作", text)
        self.assertNotIn("heartbeat.json", text)
        self.assertNotIn("PID", text)

    def test_failure_message_tells_user_what_to_do(self):
        text = wd.build_alert_text("stop_denied", False)
        self.assertIn("Windows 没有允许我关闭", text)
        self.assertIn("请重启一次电脑", text)
        self.assertIn("不需要重新设置", text)


class TestWatchdogDurability(unittest.TestCase):
    def test_failed_alert_is_persisted_and_retried(self):
        with tempfile.TemporaryDirectory() as td:
            state_file = Path(td) / "state.json"
            with mock.patch.object(wd, "STATE_FILE", state_file):
                with mock.patch.object(wd, "send_feishu", return_value=False):
                    self.assertTrue(wd.queue_alert("测试消息", "test_key"))
                state = wd.load_state()
                self.assertEqual(len(state["pending_alerts"]), 1)
                self.assertEqual(state["pending_alerts"][0]["attempts"], 1)

                with mock.patch.object(wd, "send_feishu", return_value=True):
                    self.assertEqual(wd.flush_pending_alerts(force=True), 0)
                state = wd.load_state()
                self.assertEqual(state["pending_alerts"], [])
                self.assertIn("test_key", state["last_alert_keys"])

    def test_recovery_backoff_grows(self):
        with tempfile.TemporaryDirectory() as td:
            state_file = Path(td) / "state.json"
            with mock.patch.object(wd, "STATE_FILE", state_file):
                state = wd.load_state()
                with mock.patch.object(wd.time, "time", return_value=1000):
                    self.assertEqual(wd.schedule_recovery_retry(state), 30)
                state = wd.load_state()
                with mock.patch.object(wd.time, "time", return_value=1030):
                    self.assertEqual(wd.schedule_recovery_retry(state), 60)
                self.assertEqual(wd.load_state()["next_recovery_ts"], 1090)


class TestWatchdogTermination(unittest.TestCase):
    def test_task_start_timeout_defers_to_process_confirmation_without_fallback(self):
        timeout = wd.subprocess.TimeoutExpired("schtasks.exe", 15)
        with mock.patch.object(wd.subprocess, "run", side_effect=timeout) as run, \
             mock.patch.object(wd.subprocess, "Popen") as fallback:
            self.assertTrue(wd.start_main())
        self.assertEqual(run.call_args.kwargs["timeout"], 15)
        fallback.assert_not_called()

    def test_process_identity_requires_entry_point_and_own_runtime(self):
        script = str(wd.MAIN_SCRIPT)
        self.assertTrue(wd._is_monitor_command(["python", "-B", script, "--config", "config.json"]))
        for args in (["python", "-c", script], ["python", script + ".old"],
                     ["python", "other.py", script], ["python", wd.MAIN_SCRIPT.name], []):
            self.assertFalse(wd._is_monitor_command(args))
        proc = mock.Mock()
        proc.cmdline.return_value = ["python", script]
        proc.exe.return_value = str(wd.SCRIPT_DIR / "bin" / "python.exe")
        parent = proc.parent.return_value
        parent.exe.return_value = str(wd.PYTHONW.with_name("python.exe"))
        parent.cmdline.return_value = ["python", script]
        with mock.patch.object(wd.psutil, "Process", return_value=proc), mock.patch.object(wd.os, "name", "nt"):
            self.assertTrue(wd._pid_matches_main(123))
            parent.cmdline.return_value = ["python", "unrelated.py", script]
            self.assertFalse(wd._pid_matches_main(123))
            proc.parent.return_value = None
            self.assertFalse(wd._pid_matches_main(123))

    def test_windows_kill_targets_verified_process_tree(self):
        with tempfile.TemporaryDirectory() as td:
            heartbeat = Path(td) / "heartbeat.json"
            heartbeat.write_text('{"pid": 321}', encoding="utf-8")
            completed = mock.Mock(returncode=0)
            with mock.patch.object(wd, "HEARTBEAT_FILE", heartbeat), \
                    mock.patch.object(wd, "_pid_matches_main", return_value=True), \
                    mock.patch.object(wd.os, "name", "nt"), \
                    mock.patch.object(wd.subprocess, "run", return_value=completed) as run:
                self.assertTrue(wd.kill_main())

            self.assertEqual(run.call_args.args[0], ["taskkill.exe", "/PID", "321", "/T", "/F"])

    def test_reused_pid_is_never_killed(self):
        with tempfile.TemporaryDirectory() as td:
            heartbeat = Path(td) / "heartbeat.json"
            heartbeat.write_text('{"pid": 321}', encoding="utf-8")
            with mock.patch.object(wd, "HEARTBEAT_FILE", heartbeat), \
                    mock.patch.object(wd, "_pid_matches_main", return_value=False), \
                    mock.patch.object(wd.subprocess, "run") as run:
                self.assertFalse(wd.kill_main())
            run.assert_not_called()


class TestWatchdogSleepHandling(unittest.TestCase):
    def test_recovered_heartbeat_retires_only_the_stale_fault_before_retry(self):
        with tempfile.TemporaryDirectory() as folder, (
            mock.patch.object(wd, "STATE_FILE", Path(folder) / "state.json")
        ), mock.patch.object(wd, "is_main_running", return_value=True), \
                mock.patch.object(wd, "heartbeat_age", return_value=3), \
                mock.patch.object(wd, "send_feishu", return_value=True) as send:
            state = wd.load_state()
            state["pending_alerts"] = [{"key": key, "text": key} for key in
                                       ("recovery_failed", "writer_protected", "recovered_1")]
            wd.save_state(state)
            self.assertFalse(wd.check_once(respect_grace=False))
            send.assert_called_once_with("recovered_1")
            self.assertFalse(wd.load_state()["pending_alerts"])

    def test_watchdog_bootstrap_has_its_own_count_without_recovery_alert(self):
        with (mock.patch.object(wd, 'is_main_running', side_effect=[False, True, True]),
              mock.patch.object(wd, 'heartbeat_age', return_value=-1),
              mock.patch.object(wd, 'crash_circuit_remaining', return_value=0),
              mock.patch.object(wd, 'load_state', return_value={'restart_count': 89}),
              mock.patch.object(wd, 'start_main', return_value=True),
              mock.patch.object(wd, 'queue_alert') as alert,
              mock.patch.object(wd, 'save_state') as save):
            self.assertTrue(wd.check_once(startup=True))
        alert.assert_not_called()
        self.assertEqual(save.call_args.args[0]['startup_count'], 1)
        self.assertEqual(save.call_args.args[0]['restart_count'], 89)

    def setUp(self):
        wd._resume_grace_until = 0
        wd._main_seen_at = None

    def test_long_gap_enables_resume_grace(self):
        with mock.patch.object(wd.time, "time", return_value=1000):
            self.assertTrue(wd.update_resume_grace(500, interval=60, stale=300))
        self.assertEqual(wd._resume_grace_until, 1120)

    def test_resume_grace_prevents_restart(self):
        wd._resume_grace_until = time.time() + 120
        wd._main_seen_at = time.time() - 1000
        with mock.patch.object(wd, "is_main_running", return_value=True), \
             mock.patch.object(wd, "heartbeat_age", return_value=999), \
             mock.patch.object(wd, "kill_main") as kill:
            self.assertFalse(wd.check_once(do_restart=True, stale=300))
            kill.assert_not_called()

    def test_diagnostic_check_can_bypass_grace(self):
        wd._resume_grace_until = time.time() + 120
        with mock.patch.object(wd, "is_main_running", return_value=True), \
             mock.patch.object(wd, "heartbeat_age", return_value=999):
            self.assertTrue(wd.check_once(
                do_restart=False, stale=300, respect_grace=False
            ))

    def test_stale_but_growing_writer_is_protected_and_recovery_is_rechecked(self):
        with (mock.patch.object(wd, "is_main_running", return_value=True),
              mock.patch.object(wd, "heartbeat_age", side_effect=[999, 999, 999, 0]),
              mock.patch.object(wd, "crash_circuit_remaining", return_value=0),
              mock.patch.object(wd, "writer_progress", return_value=True),
              mock.patch.object(wd, "load_state", return_value={}),
              mock.patch.object(wd, "queue_alert") as alert,
              mock.patch.object(wd, "kill_main") as kill):
            self.assertTrue(wd.check_once(respect_grace=False))
            self.assertFalse(wd.check_once(respect_grace=False))
            alert.assert_called_once()
            kill.assert_not_called()

    def test_crash_circuit_prevents_watchdog_restart(self):
        wd._main_seen_at = None
        with mock.patch.object(wd, "is_main_running", return_value=False), \
             mock.patch.object(wd, "heartbeat_age", return_value=-1), \
             mock.patch.object(wd, "crash_circuit_remaining", return_value=600), \
             mock.patch.object(wd, "queue_alert"), \
             mock.patch.object(wd, "start_main") as start:
            self.assertTrue(wd.check_once(
                do_restart=True, stale=700, respect_grace=False
            ))
            start.assert_not_called()


if __name__ == "__main__":
    unittest.main(verbosity=2)
