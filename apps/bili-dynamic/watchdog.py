#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
看门狗：监控 bili_dynamic_watch.py 主进程存活，崩溃/卡死时自动重启并飞书告警。

判定逻辑（满足任一即重启）：
1. 主进程不在运行（被 kill / 崩溃退出）
2. 心跳超时：data/heartbeat.txt 超过 watchdog.stale_seconds 没更新（进程卡死）

用法：
    python watchdog.py              # 常驻监控
    python watchdog.py --check      # 只检查一次，不做动作（用于测试）

建议用任务计划程序或开终端常驻运行本脚本。
"""

import argparse
import atexit
import logging
from logging.handlers import RotatingFileHandler
import os
import subprocess
import sys
import time
from pathlib import Path


def _reexec_project_venv():
    """Ensure legacy scheduled tasks use the project-owned runtime."""
    base_dir = Path(__file__).resolve().parent
    executable_name = "pythonw.exe" if Path(sys.executable).name.lower() == "pythonw.exe" else "python.exe"
    targets = [
        base_dir / ".runtime" / "Scripts" / executable_name,
        base_dir / ".venv" / "Scripts" / executable_name,
    ]
    for target in targets:
        try:
            if target.exists() and Path(sys.executable).resolve() != target.resolve():
                import os
                args = [str(target), str(Path(__file__).resolve()), *sys.argv[1:]]
                if os.name == "nt":
                    raise SystemExit(subprocess.call(args))
                os.execv(str(target), args)
        except OSError:
            continue


_reexec_project_venv()

import psutil  # 进程检测

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bili_dynamic_watch import build_notifier, load_config
from shared.robin_relay import notify_robin_async

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.yaml"
MAIN_SCRIPT = BASE_DIR / "bili_dynamic_watch.py"
HEARTBEAT_PATH = BASE_DIR / "data" / "heartbeat.txt"
HEALTH_PATH = BASE_DIR / "data" / "health.json"
LOCK_PATH = BASE_DIR / "data" / "bili_watch.lock"
WATCHDOG_STATE = BASE_DIR / "data" / "watchdog_state.json"
WATCHDOG_LOCK_PATH = BASE_DIR / "data" / "watchdog.lock"
LOG_PATH = BASE_DIR / "logs" / "watchdog.log"
_watchdog_lock_handle = None

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("bili-watchdog")


def ensure_watchdog_single_instance():
    """旧、新计划任务同时触发时，只保留一个看门狗实例。"""
    global _watchdog_lock_handle
    WATCHDOG_LOCK_PATH.parent.mkdir(parents=True, exist_ok=True)
    handle = open(WATCHDOG_LOCK_PATH, "a+b")
    if handle.tell() == 0:
        handle.write(b"\0")
        handle.flush()
    handle.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        log.info("已有看门狗实例在运行，本实例退出。")
        return False
    _watchdog_lock_handle = handle
    atexit.register(handle.close)
    return True


def load_cfg():
    return load_config()


def _is_main_process(process):
    try:
        cmdline = getattr(process, "info", {}).get("cmdline") if hasattr(process, "info") else None
        for arg in (cmdline or process.cmdline())[1:]:
            try:
                if Path(arg).resolve() == MAIN_SCRIPT.resolve():
                    return True
            except (OSError, ValueError):
                continue
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False
    return False


def find_main_processes():
    processes = []
    if LOCK_PATH.exists():
        try:
            process = psutil.Process(int(LOCK_PATH.read_text(encoding="utf-8").strip()))
            if _is_main_process(process):
                processes.append(process)
        except (ValueError, OSError, psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    if processes:
        return processes
    known_pids = {process.pid for process in processes}
    for process in psutil.process_iter(["pid", "cmdline"]):
        if process.pid not in known_pids and _is_main_process(process):
            processes.append(process)
    return processes


def is_main_running():
    """检查准确指向当前目录主脚本的进程。"""
    return bool(find_main_processes())


def read_heartbeat_age():
    """返回心跳距今秒数。无心跳返回 -1。"""
    if not HEARTBEAT_PATH.exists():
        return -1
    try:
        ts = float(HEARTBEAT_PATH.read_text(encoding="utf-8").strip())
        return max(time.time() - ts, 0)
    except (ValueError, OSError):
        return -1


def load_health():
    if not HEALTH_PATH.exists():
        return {}
    import json
    try:
        with HEALTH_PATH.open("r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError):
        return {}


def start_main(python_exe):
    """通过任务计划拉起主脚本，避免产生无法被网页重启接管的孤儿进程。"""
    log.info("正在拉起主进程……")
    if sys.platform == "win32":
        try:
            task = subprocess.run(
                ["schtasks.exe", "/Run", "/TN", r"\BiliDynamicWatch_MonitorSuiteCommunity"],
                cwd=str(BASE_DIR),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                creationflags=subprocess.CREATE_NO_WINDOW,
                check=False,
            )
        except subprocess.TimeoutExpired:
            log.warning("任务计划启动请求超时，等待下一轮核实，避免重复拉起")
            return False
        if task.returncode == 0:
            return True
        log.warning("任务计划启动主进程失败（exit=%s），回退到直接启动", task.returncode)

    # Manual/non-Windows fallback. Do not use DETACHED_PROCESS on Windows: the
    # watchdog task must retain ownership so stopping it cannot leave an orphan.
    creationflags = 0
    if sys.platform == "win32":
        creationflags = subprocess.CREATE_NO_WINDOW
    subprocess.Popen(
        [python_exe, str(MAIN_SCRIPT)],
        cwd=str(BASE_DIR),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
        close_fds=True,
    )
    return True


def load_state():
    if not WATCHDOG_STATE.exists():
        return {"last_alert_ts": 0, "restart_count": 0, "failure_streak": 0}
    import json
    try:
        with WATCHDOG_STATE.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"last_alert_ts": 0, "restart_count": 0}


def save_state(state):
    import json
    try:
        WATCHDOG_STATE.parent.mkdir(parents=True, exist_ok=True)
        tmp = WATCHDOG_STATE.with_suffix(WATCHDOG_STATE.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        tmp.replace(WATCHDOG_STATE)
    except OSError as e:
        log.error("看门狗状态写入失败：%s", e)


def send_watchdog_alert(cfg, reason, *, restarted=True):
    """飞书告警，带冷却（避免反复重启反复告警刷屏）。"""
    wcfg = cfg.get("watchdog") or {}
    cooldown = int(wcfg.get("alert_cooldown", 3600))
    state = load_state()
    reason_key = "business" if restarted is False else "recovery"
    last_alerts = state.get("last_alert_by_kind")
    if not isinstance(last_alerts, dict):
        last_alerts = {}
    if time.time() - last_alerts.get(reason_key, 0) < cooldown:
        log.info("告警冷却中，跳过。")
        return
    # 飞书本身投递失败时，不能再只依赖同一渠道报障。稳定事件ID防止
    # 飞书失败后的每轮重试重复提醒；Robin使用已有的独立持久化队列。
    try:
        notify_robin_async("⚠️ B站动态监控异常", reason, "bili-dynamic-watchdog",
            event_id=f"bili-dynamic-health:{reason_key}:{int(time.time() // max(60, cooldown))}", event_type="monitor_error")
    except Exception as error:
        log.error("Robin 健康告警入队失败：%s", type(error).__name__)
    try:
        notifier = build_notifier(cfg)
        notifier.throttle = 0
        if restarted is None:
            recovery = "还未确认新的主进程已启动，看门狗将继续复查。"
        elif restarted:
            recovery = f"已自动重启，累计第 {state.get('restart_count', 0)} 次。"
        else:
            recovery = "进程与心跳正常，未重启；请检查网络、平台限制或登录状态。"
        notifier.send(
            "B站动态监控：看门狗已介入",
            [
                f"触发原因：{reason}",
                recovery,
                "如频繁重启请检查 logs/bili.log 和 data/health.json。",
            ],
        )
        state["last_alert_ts"] = time.time()
        last_alerts[reason_key] = state["last_alert_ts"]
        state["last_alert_by_kind"] = last_alerts
        save_state(state)
    except Exception as e:
        log.error("看门狗告警发送失败：%s", e)


def wait_for_new_main(previous_pids):
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        if any(proc.pid not in previous_pids for proc in find_main_processes()):
            return True
        time.sleep(.5)
    return False


def check_once(cfg, python_exe, do_restart=True):
    """检查一次，必要时重启 + 告警。返回是否触发了重启。"""
    wcfg = cfg.get("watchdog") or {}
    stale_threshold = int(wcfg.get("stale_seconds", 900))  # 默认 15 分钟无心跳=卡死
    business_stale = int(wcfg.get("business_stale_seconds", 1800))
    max_all_failed = int(wcfg.get("max_consecutive_all_failed", 3))

    processes = find_main_processes()
    running = bool(processes)
    heartbeat_age = read_heartbeat_age()
    process_age = min((time.time() - p.create_time() for p in processes), default=0)
    health = load_health()

    # 首次启动后还没写过心跳（启动初期），不判卡死，只判进程在不在
    heartbeat_stale = process_age > stale_threshold and (heartbeat_age < 0 or heartbeat_age > stale_threshold)

    last_success = float(health.get("last_success_fetch_ts") or 0)
    success_age = time.time() - last_success if last_success else -1
    health_belongs_to_process = float(health.get("last_cycle_ts") or 0) >= min(
        (p.create_time() for p in processes), default=0
    )
    all_failed = int(health.get("consecutive_all_failed") or 0)
    failed_targets = [str(item.get("name") or mid) for mid, item in (health.get("targets") or {}).items()
                      if not item.get("ok") and int(item.get("consecutive_failures", 0)) >= max_all_failed]
    backlog = int(health.get("delivery_pending_count") or 0) > 0 and (
        float(health.get("delivery_oldest_pending_age_sec") or 0) >= float(health.get("delivery_backlog_warn_seconds") or 900)
        or int(health.get("delivery_max_attempts") or 0) >= int(health.get("delivery_backlog_warn_attempts") or 3))
    business_unhealthy = bool(
        running and health_belongs_to_process and (
            (success_age > business_stale) or (all_failed >= max_all_failed) or failed_targets or backlog
        )
    )

    if running and not heartbeat_stale and not business_unhealthy:
        log.info(
            "主进程正常（心跳 %ds 前，成功抓取 %ds 前）。",
            heartbeat_age if heartbeat_age >= 0 else -1,
            success_age if success_age >= 0 else -1,
        )
        state = load_state()
        if state.get("failure_streak") or state.get("next_restart_ts"):
            state["failure_streak"] = 0
            state["next_restart_ts"] = 0
            save_state(state)
        return False

    # 异常：进程不在 或 心跳超时
    if not running:
        reason = f"主进程未运行"
    elif heartbeat_stale:
        reason = f"心跳超时（{heartbeat_age}s 未更新，阈值 {stale_threshold}s），疑似卡死"
    else:
        reason = (
            f"业务抓取异常（成功抓取距今 {int(success_age)}s，"
            f"连续全量失败 {all_failed} 轮）"
        )
        if failed_targets:
            reason += "；持续抓取失败目标：" + "、".join(failed_targets)
        if backlog:
            reason += "；通知队列积压超过阈值（抓取可能仍正常）"

    log.warning("[WATCHDOG] %s", reason)

    if not do_restart:
        return True

    if running and not heartbeat_stale and business_unhealthy:
        if wcfg.get("alert_enabled", True):
            send_watchdog_alert(cfg, reason, restarted=False)
        return True

    state = load_state()
    now = time.time()
    if now < float(state.get("next_restart_ts") or 0):
        log.warning("重启退避中，本轮不重复拉起。")
        return True

    # 心跳超时时进程还在 → 先杀掉再拉起
    if running:
        log.info("结束异常主进程……")
        kill_main()

    # 重启
    submitted = start_main(python_exe)
    started = wait_for_new_main({proc.pid for proc in processes})
    if started:
        state["restart_count"] = state.get("restart_count", 0) + 1
    state["failure_streak"] = state.get("failure_streak", 0) + 1
    base_delay = int(wcfg.get("restart_base_delay", 30))
    max_delay = int(wcfg.get("restart_max_delay", 1800))
    delay = min(base_delay * (2 ** (state["failure_streak"] - 1)), max_delay)
    state["next_restart_ts"] = time.time() + delay
    save_state(state)
    if started:
        log.info("已重启（累计第 %d 次）。", state["restart_count"])

    # 告警
    if wcfg.get("alert_enabled", True):
        if started:
            send_watchdog_alert(cfg, reason)
        else:
            detail = "启动请求已发出但未确认新进程" if submitted else "启动请求超时且未确认新进程"
            send_watchdog_alert(cfg, reason + "；" + detail, restarted=None)
    return True


def kill_main():
    """只杀掉准确指向当前目录主脚本的进程。"""
    for p in find_main_processes():
        try:
            p.kill()
            p.wait(timeout=5)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.TimeoutExpired):
            continue


def main():
    try:
        LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(LOG_PATH, maxBytes=2 * 1024 * 1024, backupCount=2, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S"))
        log.addHandler(handler)
    except OSError as exc:
        log.error("无法写入看门狗日志：%s", exc)
    parser = argparse.ArgumentParser(description="B站动态监控 - 看门狗")
    parser.add_argument("--check", action="store_true", help="只检查一次，不重启（测试用）")
    parser.add_argument("--python", default=sys.executable, help="拉起主脚本用的 python 路径")
    args = parser.parse_args()

    cfg = load_cfg()
    wcfg = cfg.get("watchdog") or {}
    if not wcfg.get("enabled", True):
        log.info("watchdog.enabled=false，看门狗不启动。")
        return
    interval = max(int(wcfg.get("interval", 180)), 60)  # 看门狗检查间隔，默认 3 分钟

    log.info("看门狗启动：每 %ds 检查，心跳超时阈值 %ds。",
             interval, int(wcfg.get("stale_seconds", 900)))

    if args.check:
        triggered = check_once(cfg, args.python, do_restart=False)
        log.info("单次检查完成，异常=%s。", triggered)
        return

    if not ensure_watchdog_single_instance():
        return

    try:
        while True:
            try:
                check_once(cfg, args.python, do_restart=True)
            except Exception as e:
                log.exception("看门狗检查异常：%s", e)
            time.sleep(interval)
    except KeyboardInterrupt:
        log.info("看门狗退出。")


if __name__ == "__main__":
    main()
