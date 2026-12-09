# -*- coding: utf-8 -*-

import time
from unittest.mock import Mock, patch

import watchdog


def _cfg():
    return {
        "watchdog": {
            "stale_seconds": 900,
            "business_stale_seconds": 1800,
            "max_consecutive_all_failed": 3,
        }
    }


def _process(age=3600):
    process = Mock()
    process.create_time.return_value = time.time() - age
    return process


def test_business_failures_trigger_even_with_fresh_heartbeat():
    health = {
        "last_cycle_ts": time.time(),
        "last_success_fetch_ts": time.time() - 2000,
        "consecutive_all_failed": 3,
    }
    with patch("watchdog.find_main_processes", return_value=[_process()]), \
         patch("watchdog.read_heartbeat_age", return_value=10), \
         patch("watchdog.load_health", return_value=health):
        assert watchdog.check_once(_cfg(), "python", do_restart=False) is True


def test_recent_success_is_healthy():
    health = {
        "last_cycle_ts": time.time(),
        "last_success_fetch_ts": time.time() - 30,
        "consecutive_all_failed": 0,
    }
    with patch("watchdog.find_main_processes", return_value=[_process()]), \
         patch("watchdog.read_heartbeat_age", return_value=10), \
         patch("watchdog.load_health", return_value=health), \
         patch("watchdog.load_state", return_value={}):
        assert watchdog.check_once(_cfg(), "python", do_restart=False) is False


def test_old_heartbeat_does_not_kill_fresh_process_during_startup():
    with patch("watchdog.find_main_processes", return_value=[_process(age=10)]), \
         patch("watchdog.read_heartbeat_age", return_value=5000), \
         patch("watchdog.load_health", return_value={}):
        assert watchdog.check_once(_cfg(), "python", do_restart=False) is False


def test_read_heartbeat_age_from_file(tmp_path):
    heartbeat = tmp_path / "heartbeat.txt"
    heartbeat.write_text(str(time.time() - 5), encoding="utf-8")
    with patch.object(watchdog, "HEARTBEAT_PATH", heartbeat):
        age = watchdog.read_heartbeat_age()
    assert 4 <= age <= 10


def test_business_failure_alerts_without_restart_but_stale_heartbeat_restarts():
    health = {"last_cycle_ts": time.time(), "last_success_fetch_ts": time.time() - 2000,
              "consecutive_all_failed": 3}
    with patch("watchdog.find_main_processes", return_value=[_process()]), \
         patch("watchdog.load_health", return_value=health), \
         patch("watchdog.load_state", return_value={}), \
         patch("watchdog.save_state"), patch("watchdog.kill_main") as kill, \
         patch("watchdog.start_main") as start, \
         patch("watchdog.wait_for_new_main", return_value=True), \
         patch("watchdog.send_watchdog_alert") as alert, \
         patch("watchdog.read_heartbeat_age", return_value=10) as age:
        watchdog.check_once(_cfg(), "python")
        kill.assert_not_called()
        start.assert_not_called()
        assert alert.call_args.kwargs == {"restarted": False}
        age.return_value = 2000
        watchdog.check_once(_cfg(), "python")
        kill.assert_called_once()
        start.assert_called_once()


def test_timed_out_task_start_defers_to_backoff_without_a_second_process():
    timeout = watchdog.subprocess.TimeoutExpired("schtasks.exe", 15)
    with patch.object(watchdog.sys, "platform", "win32"), \
         patch.object(watchdog.subprocess, "CREATE_NO_WINDOW", 0, create=True), \
         patch.object(watchdog.subprocess, "run", side_effect=timeout) as run, \
         patch.object(watchdog.subprocess, "Popen") as fallback:
        assert watchdog.start_main("python") is False
    assert run.call_args.kwargs["timeout"] == 15
    fallback.assert_not_called()
