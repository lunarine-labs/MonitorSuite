import os
import time
import unittest
from unittest import mock

import twitch_watchdog as watchdog


class TwitchWatchdogTests(unittest.TestCase):
    def setUp(self):
        watchdog._last_restart_at = 0.0

    def test_windows_pid_probe_does_not_terminate_current_process(self):
        self.assertTrue(watchdog.pid_alive(os.getpid()))
        self.assertFalse(watchdog.pid_alive(999_999_999))

    def test_fresh_transient_error_waits_for_failure_threshold(self):
        now = time.time()
        health = {
            "pid": os.getpid(),
            "status": "ERROR",
            "last_heartbeat_ts": now,
            "last_success_ts": 0,
            "consecutive_failures": 1,
            "auth_failed": False,
        }
        with (
            mock.patch.object(watchdog, "read_json", side_effect=[{"enabled": True}, health]),
            mock.patch.object(watchdog, "pid_alive", return_value=True),
            mock.patch.object(watchdog, "restart_monitor") as restart,
        ):
            self.assertTrue(watchdog.check_once())
            restart.assert_not_called()

    def test_auth_failure_is_reported_without_restart_loop(self):
        now = time.time()
        health = {
            "pid": os.getpid(),
            "status": "ERROR",
            "last_heartbeat_ts": now,
            "last_success_ts": now - 1000,
            "consecutive_failures": 8,
            "auth_failed": True,
        }
        with (
            mock.patch.object(watchdog, "read_json", side_effect=[{"enabled": True}, health]),
            mock.patch.object(watchdog, "pid_alive", return_value=True),
            mock.patch.object(watchdog, "restart_monitor") as restart,
        ):
            self.assertFalse(watchdog.check_once())
            restart.assert_not_called()

    def test_prolonged_api_failure_restarts_fixed_task(self):
        now = time.time()
        health = {
            "pid": os.getpid(),
            "status": "ERROR",
            "last_heartbeat_ts": now,
            "last_success_ts": now - 1000,
            "consecutive_failures": 5,
            "auth_failed": False,
        }
        with (
            mock.patch.object(watchdog, "read_json", side_effect=[{"enabled": True}, health]),
            mock.patch.object(watchdog, "pid_alive", return_value=True),
            mock.patch.object(watchdog, "restart_monitor", return_value=True) as restart,
            mock.patch.object(watchdog, "wait_for_recovery", return_value=True),
        ):
            self.assertTrue(watchdog.check_once())
            restart.assert_called_once_with(os.getpid())

    def test_dead_process_restarts_even_when_old_health_says_auth_failed(self):
        now = time.time()
        health = {
            "pid": 424242,
            "status": "ERROR",
            "last_heartbeat_ts": now - 1000,
            "last_success_ts": now - 2000,
            "consecutive_failures": 8,
            "auth_failed": True,
        }
        with (
            mock.patch.object(watchdog, "read_json", side_effect=[{"enabled": True}, health]),
            mock.patch.object(watchdog, "pid_alive", return_value=False),
            mock.patch.object(watchdog, "restart_monitor", return_value=True) as restart,
            mock.patch.object(watchdog, "wait_for_recovery", return_value=True),
        ):
            self.assertTrue(watchdog.check_once())
            restart.assert_called_once_with(424242)

    def test_business_failure_does_not_interrupt_active_recording(self):
        now = time.time()
        health = {
            "pid": os.getpid(),
            "status": "ERROR",
            "last_heartbeat_ts": now,
            "last_success_ts": now - 1000,
            "consecutive_failures": 5,
            "auth_failed": False,
            "recording_count": 1,
        }
        with (
            mock.patch.object(watchdog, "read_json", side_effect=[{"enabled": True}, health]),
            mock.patch.object(watchdog, "pid_alive", return_value=True),
            mock.patch.object(watchdog, "restart_monitor") as restart,
        ):
            self.assertFalse(watchdog.check_once())
            restart.assert_not_called()


if __name__ == "__main__":
    unittest.main()
