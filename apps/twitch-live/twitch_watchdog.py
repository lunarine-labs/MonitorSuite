from __future__ import annotations

import argparse
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import subprocess
import sys
import time

BASE_DIR = Path(__file__).resolve().parent
HEALTH_PATH = BASE_DIR / "data" / "health.json"
CONFIG_PATH = BASE_DIR / "config.json"
LOG_DIR = BASE_DIR / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
MAIN_TASK_NAME = r"\TwitchLiveMonitor_MonitorSuiteCommunity"
DEFAULT_BUSINESS_STALE = 10 * 60
DEFAULT_MAX_FAILURES = 5
RESTART_COOLDOWN = 5 * 60

_last_restart_at = 0.0

log = logging.getLogger("twitch-watchdog")
log.setLevel(logging.INFO)
handler = RotatingFileHandler(LOG_DIR / "watchdog.log", maxBytes=2_000_000, backupCount=4, encoding="utf-8")
handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
log.addHandler(handler)


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def pid_alive(pid: object) -> bool:
    try:
        pid_value = int(pid)
    except (TypeError, ValueError):
        return False
    if pid_value <= 0:
        return False
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        process_query_limited_information = 0x1000
        still_active = 259
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(process_query_limited_information, False, pid_value)
        if not handle:
            return False
        try:
            exit_code = wintypes.DWORD()
            return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))) and exit_code.value == still_active
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid_value, 0)
        return True
    except OSError:
        return False


def restart_monitor(previous_pid: int = 0) -> bool:
    """Restart only the fixed scheduled task; never spawn a competing orphan."""
    global _last_restart_at
    now = time.time()
    if now - _last_restart_at < RESTART_COOLDOWN:
        log.warning("Twitch 重启仍在冷却期，本轮不重复执行")
        return False
    if os.name == "nt":
        hidden = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        end_result = subprocess.run(
            ["schtasks.exe", "/End", "/TN", MAIN_TASK_NAME],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=hidden,
            check=False,
        )
        if previous_pid > 0:
            deadline = time.time() + 15
            while pid_alive(previous_pid) and time.time() < deadline:
                time.sleep(0.25)
            if pid_alive(previous_pid):
                log.error(
                    "Twitch 主任务未能结束旧进程 pid=%s: %s",
                    previous_pid,
                    (end_result.stderr or end_result.stdout).strip(),
                )
                return False
        result = subprocess.run(
            ["schtasks.exe", "/Run", "/TN", MAIN_TASK_NAME],
            capture_output=True,
            text=True,
            timeout=20,
            creationflags=hidden,
            check=False,
        )
        if result.returncode != 0:
            log.error("启动 Twitch 计划任务失败: %s", (result.stderr or result.stdout).strip())
            return False
    else:
        subprocess.Popen(
            [sys.executable, str(BASE_DIR / "twitch_monitor.py"), "--config", str(CONFIG_PATH)],
            cwd=BASE_DIR,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    _last_restart_at = now
    return True


def wait_for_recovery(
    timeout: float = 45,
    *,
    previous_pid: int = 0,
    after_ts: float = 0,
) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        time.sleep(1)
        renewed = read_json(HEALTH_PATH)
        heartbeat_ts = float(renewed.get("last_heartbeat_ts") or 0)
        renewed_pid = int(renewed.get("pid") or 0)
        age = time.time() - heartbeat_ts
        if (
            renewed_pid > 0
            and (previous_pid <= 0 or renewed_pid != previous_pid)
            and heartbeat_ts >= after_ts
            and pid_alive(renewed_pid)
            and 0 <= age <= 30
            and str(renewed.get("status") or "").upper() == "OK"
        ):
            return True
    return False


def check_once(
    stale: int = 180,
    restart: bool = True,
    business_stale: int = DEFAULT_BUSINESS_STALE,
    max_failures: int = DEFAULT_MAX_FAILURES,
) -> bool:
    config = read_json(CONFIG_PATH)
    if not config.get("enabled"):
        return True
    health = read_json(HEALTH_PATH)
    now = time.time()
    age = now - float(health.get("last_heartbeat_ts") or 0)
    last_success = float(health.get("last_success_ts") or 0)
    success_age = now - last_success if last_success > 0 else float("inf")
    failures = int(health.get("consecutive_failures") or 0)
    auth_failed = bool(health.get("auth_failed"))
    process_healthy = pid_alive(health.get("pid")) and 0 <= age <= stale
    business_failed = str(health.get("status") or "").upper() == "ERROR" and (
        auth_failed
        or (failures >= max_failures and (last_success <= 0 or success_age > business_stale))
    )
    recording_count = int(health.get("recording_count") or 0)
    healthy = process_healthy and not business_failed
    if healthy:
        return True
    log.warning(
        "Twitch 主程序异常：pid=%s heartbeat_age=%.1f failures=%s success_age=%.1f auth_failed=%s",
        health.get("pid"), age, failures, success_age, auth_failed,
    )
    if auth_failed and process_healthy:
        log.error("Twitch 鉴权失败，需要更新开发者凭据；为避免重启循环，本轮不自动重启")
        return False
    if process_healthy and business_failed and recording_count > 0:
        log.error("Twitch 官方接口持续失败，但仍有 %s 路录像进行中；本轮不重启以免损坏录像", recording_count)
        return False
    if restart:
        previous_pid = int(health.get("pid") or 0)
        recovery_started_at = time.time()
        return restart_monitor(previous_pid) and wait_for_recovery(
            previous_pid=previous_pid,
            after_ts=recovery_started_at,
        )
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Twitch 监控看门狗")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--stale", type=int, default=180)
    args = parser.parse_args()
    if args.check:
        return 0 if check_once(args.stale, restart=False) else 2
    while True:
        try:
            check_once(args.stale, restart=True)
        except Exception:
            log.exception("看门狗循环异常")
        time.sleep(30)


if __name__ == "__main__":
    raise SystemExit(main())
