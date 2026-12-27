# -*- coding: utf-8 -*-
"""
BiliLiveMonitor 看门狗
──────────────────────
监控 bili_live_monitor.py 主进程存活，崩溃/卡死时自动重启并飞书告警。

判定逻辑（满足任一即重启）：
1. 主进程不在运行
2. 心跳超时：%APPDATA%/monitorsuite_community_bili_live/heartbeat.json 的 last_check
   超过 stale_seconds 没更新（主进程每 interval 秒写一次，卡死则停）

与 bili_live_monitor 内置的"崩溃自动重启"互补：
内置只管脚本自己 catch 到的崩溃；本看门狗兜底"进程被杀/整体卡死"。

用法：
    python live_monitor_watchdog.py            # 常驻
    python live_monitor_watchdog.py --check    # 单次检查不重启（测试）
"""
import argparse
import datetime
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path

import psutil

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
sys.path.insert(0, str(SCRIPT_DIR.parents[1]))
from shared.watchdog_alert_queue import stage_alert, refill_alerts, discard_alerts
from secure_store import load_secure_config

CONFIG_JSON = SCRIPT_DIR / "config.json"
SECRETS_FILE = SCRIPT_DIR / "secrets.dpapi.json"
PYTHONW = SCRIPT_DIR / ".runtime" / "Scripts" / "pythonw.exe"
MAIN_SCRIPT = SCRIPT_DIR / "bili_live_monitor.py"
MAIN_TASK = r"\BiliLiveMonitor_MonitorSuiteCommunity"
DATA_DIR = Path(os.environ.get("APPDATA", "")) / "monitorsuite_community_bili_live"
HEARTBEAT_FILE = DATA_DIR / "heartbeat.json"
STATE_FILE = DATA_DIR / "live_monitor_watchdog_state.json"
MAIN_LOCK_FILE = DATA_DIR / "monitor.lock"
WATCHDOG_LOCK_FILE = DATA_DIR / "watchdog.lock"
CRASH_CIRCUIT_FILE = DATA_DIR / "crash_circuit.json"
_watchdog_lock_handle = None
_main_seen_at = None
_resume_grace_until = 0.0

log = logging.getLogger("blm-watchdog")
if not log.handlers:
    log.setLevel(logging.INFO)
    _handler = logging.FileHandler(
        SCRIPT_DIR / "live_monitor_watchdog.log", encoding="utf-8"
    )
    _handler.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    ))
    log.addHandler(_handler)
    log.propagate = False

DEFAULT_STATE = {
    "last_alert_ts": 0,
    "restart_count": 0,
    "recovery_failures": 0,
    "next_recovery_ts": 0,
    "last_alert_keys": {},
    "pending_alerts": [],
}
MAX_PENDING_ALERTS = 20
RECOVERY_BACKOFF_MAX = 15 * 60


def crash_circuit_remaining():
    try:
        data = json.loads(CRASH_CIRCUIT_FILE.read_text(encoding="utf-8"))
        remaining = float(data.get("open_until", 0)) - time.time()
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return 0.0
    if remaining > 0:
        return remaining
    try:
        CRASH_CIRCUIT_FILE.unlink(missing_ok=True)
    except OSError:
        pass
    return 0.0


def load_feishu_creds():
    """从 config.json 读飞书 app 凭据（单一真相源）。"""
    creds = {"app_id": "", "app_secret": "", "chat_id": ""}
    try:
        cfg = json.loads(CONFIG_JSON.read_text(encoding="utf-8"))
        f = cfg.get("feishu") or {}
        secure = load_secure_config(SECRETS_FILE)
        secure_feishu = secure.get("feishu") or {}
        if isinstance(secure_feishu, dict):
            f = {**f, **{k: v for k, v in secure_feishu.items() if v}}
        creds["app_id"] = (f.get("app_id") or "").strip()
        creds["app_secret"] = (f.get("app_secret") or "").strip()
        creds["chat_id"] = (f.get("chat_id") or "").strip()
    except Exception as e:
        log.warning("读 config.json 飞书凭据失败: %s", e)
    return creds


def send_feishu(text):
    creds = load_feishu_creds()
    if not all(creds.values()):
        log.warning("飞书凭据不全，跳过告警。")
        return False
    try:
        import urllib.request
        req = urllib.request.Request(
            "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
            data=json.dumps({"app_id": creds["app_id"], "app_secret": creds["app_secret"]}).encode(),
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        tok = json.loads(urllib.request.urlopen(req, timeout=10).read()).get("tenant_access_token", "")
        if not tok:
            log.warning("拿不到 tenant_access_token")
            return False
        req2 = urllib.request.Request(
            "https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id",
            data=json.dumps({
                "receive_id": creds["chat_id"],
                "msg_type": "text",
                "content": json.dumps({"text": text}),
            }).encode(),
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "Authorization": f"Bearer {tok}",
            },
        )
        result = json.loads(urllib.request.urlopen(req2, timeout=10).read())
        if result.get("code") != 0:
            log.error("飞书告警返回失败: %s", result)
            return False
        return True
    except Exception as e:
        log.error("飞书告警失败: %s", e)
        return False


def is_main_running():
    """主程序持有 monitor.lock 首字节的排他锁；拿不到锁即精确判定正在运行。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    handle = open(MAIN_LOCK_FILE, "a+b")
    try:
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                return True
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            return False
        import fcntl
        try:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        return False
    finally:
        handle.close()


def heartbeat_age():
    """返回 heartbeat.json 里 last_check 距今秒数。无/读失败返回 -1。"""
    if not HEARTBEAT_FILE.exists():
        return -1.0
    try:
        d = json.loads(HEARTBEAT_FILE.read_text(encoding="utf-8"))
        epoch = d.get("last_check_ts")
        if isinstance(epoch, (int, float)):
            return max(time.time() - epoch, 0.0)
        ts = d.get("last_check")
        if not ts:
            return -1.0
        last = datetime.datetime.fromisoformat(ts)
        if last.tzinfo is None:
            last = last.astimezone()
        return max((datetime.datetime.now(datetime.timezone.utc) - last.astimezone(datetime.timezone.utc)).total_seconds(), 0.0)
    except Exception:
        return -1.0


def _is_monitor_command(argv):
    if len(argv) < 2:
        return False
    entry = 2 if argv[1] == "-B" else 1
    return (len(argv) > entry and os.path.isabs(argv[entry]) and
            os.path.normcase(os.path.normpath(argv[entry])) == os.path.normcase(str(MAIN_SCRIPT)))


def _pid_matches_main(pid):
    """Require this script as the entry point, including for Windows venv children."""
    try:
        proc = psutil.Process(pid)
        if not _is_monitor_command(proc.cmdline()):
            return False
        if os.name != "nt":
            return proc.is_running()
        allowed = {os.path.normcase(str(PYTHONW)), os.path.normcase(str(PYTHONW.with_name('python.exe')))}
        if os.path.normcase(proc.exe()) in allowed:
            return proc.is_running()
        parent = proc.parent()
        return bool(parent and os.path.normcase(parent.exe()) in allowed
                    and os.path.basename(proc.exe()).casefold() == os.path.basename(parent.exe()).casefold()
                    and _is_monitor_command(parent.cmdline()) and proc.is_running())
    except (OSError, psutil.Error, ValueError):
        return False


def writer_progress():
    """Only check direct FFmpeg children of this monitor. Never return their command lines."""
    if os.name != "nt":
        return False
    try:
        pid = int(json.loads(HEARTBEAT_FILE.read_text(encoding="utf-8")).get("pid") or 0)
        if not pid or not _pid_matches_main(pid):
            return None
        command = (
            "$ErrorActionPreference='Stop'; "
            f"$filter=\"ParentProcessId={pid} AND Name='ffmpeg.exe'\"; "
            "$first=@{}; Get-CimInstance Win32_Process -Filter $filter | ForEach-Object {"
            "$first[$_.ProcessId]=[long]$_.WriteTransferCount}; "
            "if($first.Count){Start-Sleep -Seconds 3; "
            "Get-CimInstance Win32_Process -Filter $filter | ForEach-Object {"
            "if(-not $first.ContainsKey($_.ProcessId) -or [long]$_.WriteTransferCount -gt $first[$_.ProcessId])"
            "{'growing'}}}"
        )
        check = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                               capture_output=True, timeout=12, creationflags=_no_window_flags())
        return b"growing" in check.stdout if check.returncode == 0 else None
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError):
        return None


def kill_main():
    pid = None
    try:
        data = json.loads(HEARTBEAT_FILE.read_text(encoding="utf-8"))
        pid = int(data.get("pid") or 0)
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    # 兼容旧版心跳无 pid：主锁只锁第 1 字节，从第 2 字节读取并补回开头的 "{"。
    if not pid:
        try:
            with open(MAIN_LOCK_FILE, "rb") as f:
                f.seek(1)
                owner = json.loads((b"{" + f.read()).decode("utf-8"))
                pid = int(owner.get("pid") or 0)
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass
    if not pid:
        log.error("无法确定卡死主进程 PID，拒绝模糊终止其他 Python 进程")
        return False
    if not _pid_matches_main(pid):
        log.error("心跳中的 PID=%s 已不属于 bili_live_monitor，拒绝终止", pid)
        return False
    try:
        if os.name == "nt":
            # Kill the process tree, not just Python. Otherwise an FFmpeg child
            # can continue writing while the replacement monitor seals and
            # packages the same session manifest.
            result = subprocess.run(
                ["taskkill.exe", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=15,
                creationflags=_no_window_flags(),
                check=False,
            )
            return result.returncode == 0
        os.kill(pid, 9)
        return True
    except (OSError, subprocess.SubprocessError) as e:
        log.error("终止主进程 pid=%s 失败: %s", pid, e)
        return False


def _no_window_flags():
    if sys.platform != "win32":
        return 0
    return subprocess.CREATE_NO_WINDOW


def start_main():
    log.info("拉起 bili_live_monitor …")
    hidden = _no_window_flags()
    try:
        started = subprocess.run(
            ["schtasks.exe", "/Run", "/TN", MAIN_TASK],
            cwd=str(SCRIPT_DIR),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
            creationflags=hidden,
            check=False,
        )
        if started.returncode == 0:
            return True
        log.warning("任务计划启动主程序失败（exit=%s），回退到直接启动", started.returncode)
    except subprocess.TimeoutExpired:
        # Task Scheduler may have accepted /Run before the CLI timed out.
        # Let the caller's normal process check confirm recovery.
        log.warning("任务计划启动请求超时，正在核实主进程")
        return True
    except OSError as e:
        log.warning("无法调用任务计划启动主程序，回退到直接启动: %s", e)

    try:
        pythonw = str(PYTHONW if PYTHONW.is_file() else sys.executable)
        subprocess.Popen(
            [pythonw, str(MAIN_SCRIPT), "--config", str(CONFIG_JSON)],
            cwd=str(SCRIPT_DIR),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            # Keep the fallback inside the watchdog task's process job. Using
            # DETACHED_PROCESS here would leave an orphan after schtasks /End.
            creationflags=hidden,
            close_fds=True,
        )
        return True
    except OSError as e:
        log.error("启动主程序失败: %s", e)
        return False


def load_state():
    state = {
        **DEFAULT_STATE,
        "last_alert_keys": {},
        "pending_alerts": [],
    }
    if not STATE_FILE.exists():
        return state
    try:
        loaded = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            state.update(loaded)
    except Exception:
        return state
    if not isinstance(state.get("last_alert_keys"), dict):
        state["last_alert_keys"] = {}
    if not isinstance(state.get("pending_alerts"), list):
        state["pending_alerts"] = []
    return state


def save_state(s):
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_FILE.with_suffix(STATE_FILE.suffix + ".tmp")
        tmp.write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, STATE_FILE)
        return True
    except OSError as e:
        log.error("状态写入失败: %s", e)
        return False


def build_alert_text(problem: str, recovered: bool, stale: int = 300) -> str:
    """生成只包含用户需要知道的信息，不暴露内部异常和文件名。"""
    if problem == "not_running":
        situation = "直播监控刚才意外退出了。"
    elif problem == "heartbeat_missing":
        situation = "直播监控还在运行，但已经无法确认它是否正常工作。"
    elif problem == "heartbeat_stale":
        minutes = max(1, round(stale / 60))
        situation = f"直播监控已经超过 {minutes} 分钟没有完成检查，可能卡住了。"
    elif problem == "stop_denied":
        situation = "直播监控可能卡住了，但 Windows 没有允许我关闭旧程序。"
    elif problem == "start_failed":
        situation = "直播监控停止后，我尝试重新打开它，但没有成功。"
    else:
        situation = "直播监控出现异常，自动恢复没有完成。"

    when = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    if recovered:
        action = "我已经自动重新打开，现在会继续检查直播间，你不用操作。"
        return f"直播监控已自动恢复\n\n{situation}\n{action}\n\n时间：{when}"
    action = "请重启一次电脑。开机后监控会自动恢复，不需要重新设置。"
    return f"直播监控需要你处理一下\n\n{situation}\n{action}\n\n时间：{when}"


def flush_pending_alerts(state=None, max_items=2, force=False):
    """重试已落盘的飞书通知；网络恢复后旧故障也不会丢。"""
    state = state or load_state()
    try:
        refill_alerts(state, STATE_FILE.with_suffix('.overflow.sqlite3'), save_state, MAX_PENDING_ALERTS)
    except Exception as error:
        log.error("溢出提醒暂时无法回填，继续检查主程序: %s", type(error).__name__)
    now = time.time()
    sent = 0
    for item in list(state.get("pending_alerts", [])):
        if sent >= max_items:
            break
        if not force and float(item.get("next_attempt", 0)) > now:
            continue
        if send_feishu(str(item.get("text", ""))):
            state["pending_alerts"].remove(item)
            state["last_alert_ts"] = now
            state["last_alert_keys"][str(item.get("key", ""))] = now
            sent += 1
            save_state(state)
            continue
        attempts = int(item.get("attempts", 0)) + 1
        item["attempts"] = attempts
        item["next_attempt"] = now + min(3600, 60 * (2 ** min(attempts - 1, 6)))
        save_state(state)
        break
    return len(state.get("pending_alerts", []))


def queue_alert(text: str, key: str, cooldown: int = 0):
    state = load_state()
    now = time.time()
    last = float(state["last_alert_keys"].get(key, 0))
    if cooldown and now - last < cooldown:
        log.info("同类飞书提醒仍在冷却中: %s", key)
        return False
    if not any(item.get("key") == key for item in state["pending_alerts"]):
        try:
            stage_alert(state, text, key, STATE_FILE.with_suffix('.overflow.sqlite3'), MAX_PENDING_ALERTS)
        except Exception as error:
            log.error("看门狗告警保存失败，未丢弃旧提醒: %s", type(error).__name__)
            return False
        if not save_state(state):
            return False
    flush_pending_alerts(state)
    return True


def schedule_recovery_retry(state):
    failures = int(state.get("recovery_failures", 0)) + 1
    delay = min(RECOVERY_BACKOFF_MAX, 30 * (2 ** min(failures - 1, 5)))
    state["recovery_failures"] = failures
    state["next_recovery_ts"] = time.time() + delay
    save_state(state)
    log.warning("自动恢复失败，第 %d 次；%d 秒后再试", failures, delay)
    return delay


def discard_resolved_alerts(state):
    try:
        discard_alerts(state, {"writer_protected", "recovery_failed", "crash_circuit"},
                       STATE_FILE.with_suffix(".overflow.sqlite3"), save_state)
    except Exception as exc:
        log.error("撤销过期提醒失败，将在下次检查重试: %s", type(exc).__name__)


def clear_recovery_backoff(state):
    if state.pop("unverified_writer_checks", None) or state.get("recovery_failures") or state.get("next_recovery_ts"):
        state["recovery_failures"] = 0
        state["next_recovery_ts"] = 0
        save_state(state)


def check_once(do_restart=True, stale=300, respect_grace=True, startup=False):
    global _main_seen_at
    now = time.time()
    running = is_main_running()
    age = heartbeat_age()
    if running:
        if _main_seen_at is None:
            _main_seen_at = now
        process_age = now - _main_seen_at
    else:
        _main_seen_at = None
        process_age = -1

    startup_grace = min(stale, 120)
    if respect_grace and running and now < _resume_grace_until:
        log.info("电脑刚从休眠中恢复，暂缓卡死判定")
        return False
    if respect_grace and running and process_age <= startup_grace:
        return False
    if running and 0 <= age <= stale:
        if do_restart:
            state = load_state()
            clear_recovery_backoff(state)
            discard_resolved_alerts(state)
            flush_pending_alerts(state)
        return False

    if not running:
        problem = "not_running"
        reason = "主进程未运行"
    elif age < 0:
        problem = "heartbeat_missing"
        reason = f"心跳缺失或损坏，主进程已运行 {int(process_age)}s"
    else:
        problem = "heartbeat_stale"
        reason = f"心跳 {int(age)}s 未更新，阈值 {stale}s"
    bootstrapping = startup and not running
    if bootstrapping:
        log.info("看门狗启动，准备拉起直播主任务")
    else:
        log.warning("[WATCHDOG] %s", reason)
    if not do_restart:
        return True

    circuit_remaining = crash_circuit_remaining()
    if circuit_remaining > 0:
        log.error("崩溃熔断中，暂停自动重启，剩余约 %d 分钟", int(circuit_remaining / 60) + 1)
        queue_alert(
            "B站直播监控连续崩溃次数过多，已暂停自动重启。\n"
            f"大约 {int(circuit_remaining / 60) + 1} 分钟后会自动解除，请先检查日志。",
            key="crash_circuit",
            cooldown=3600,
        )
        return True

    state = load_state()
    next_recovery = float(state.get("next_recovery_ts", 0))
    if now < next_recovery:
        log.info("自动恢复退避中，约 %d 秒后再试", max(1, int(next_recovery - now)))
        return True

    if running:
        growing = writer_progress()
        # The heartbeat can recover during the sample. Do not kill a recovered writer.
        if 0 <= heartbeat_age() <= stale:
            clear_recovery_backoff(state)
            discard_resolved_alerts(state)
            return False
        if growing is None:
            state["unverified_writer_checks"] = state.get("unverified_writer_checks", 0) + 1
            save_state(state)
        if growing or (growing is None and state["unverified_writer_checks"] <= 2):
            log.warning("心跳异常，但 FFmpeg 仍在写入或状态待复核，暂缓自动重启")
            queue_alert("B站监控心跳异常，录像仍在写入或暂时无法核实。已保留进程，将继续复核。",
                        key="writer_protected", cooldown=1800)
            return True
        if not kill_main():
            log.error("[WATCHDOG] %s；无法终止卡死进程", reason)
            schedule_recovery_retry(state)
            queue_alert(build_alert_text("stop_denied", False, stale),
                        key="recovery_failed", cooldown=3600)
            return True
        deadline = time.time() + 10
        while time.time() < deadline and is_main_running():
            time.sleep(0.5)
        if is_main_running():
            schedule_recovery_retry(state)
            queue_alert(build_alert_text("stop_denied", False, stale),
                        key="recovery_failed", cooldown=3600)
            return True

    if not start_main():
        schedule_recovery_retry(state)
        queue_alert(build_alert_text("start_failed", False, stale),
                    key="recovery_failed", cooldown=3600)
        return True
    deadline = time.time() + 15
    while time.time() < deadline and not is_main_running():
        time.sleep(0.5)
    if not is_main_running():
        schedule_recovery_retry(state)
        queue_alert(build_alert_text("start_failed", False, stale),
                    key="recovery_failed", cooldown=3600)
        return True

    _main_seen_at = time.time()
    state = load_state()
    count_key = "startup_count" if bootstrapping else "restart_count"
    state[count_key] = int(state.get(count_key, 0)) + 1
    state["recovery_failures"] = 0
    state["next_recovery_ts"] = 0
    save_state(state)
    discard_resolved_alerts(state)
    if bootstrapping:
        log.info("直播主任务随看门狗启动（累计第 %d 次）。", state[count_key])
    else:
        log.info("已重启（累计第 %d 次）。", state[count_key])
        queue_alert(build_alert_text(problem, True, stale),
                    key=f"recovered_{int(time.time())}")
    return True


def ensure_single_instance():
    global _watchdog_lock_handle
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    handle = open(WATCHDOG_LOCK_FILE, "a+b")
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
        log.warning("已有另一个看门狗实例，本实例退出。")
        sys.exit(0)
    _watchdog_lock_handle = handle


def update_resume_grace(last_cycle_ts: float, interval: int, stale: int) -> bool:
    """检测电脑长时间休眠；唤醒后给主程序一段恢复网络和心跳的时间。"""
    global _resume_grace_until
    now = time.time()
    gap = now - last_cycle_ts
    if gap <= max(120, interval * 3):
        return False
    grace = min(stale, 120)
    _resume_grace_until = now + grace
    log.info("检测到电脑可能刚从休眠中恢复（间隔 %ds），宽限 %ds", int(gap), grace)
    return True


def main():
    ap = argparse.ArgumentParser(description="BiliLiveMonitor 看门狗")
    ap.add_argument("--check", action="store_true", help="只检查一次，不重启（测试用）")
    ap.add_argument("--stale", type=int, default=700, help="心跳超时阈值秒（默认 700）")
    ap.add_argument("--interval", type=int, default=60, help="检查间隔秒（默认 60）")
    args = ap.parse_args()
    log.info("BiliLiveMonitor 看门狗启动：每 %ds 检查，心跳超时 %ds。", args.interval, args.stale)
    if args.check:
        triggered = check_once(do_restart=False, stale=args.stale, respect_grace=False)
        log.info("单次检查完成，异常=%s。", triggered)
        return
    ensure_single_instance()
    last_cycle_ts = time.time()
    startup = True
    try:
        while True:
            try:
                update_resume_grace(last_cycle_ts, args.interval, args.stale)
                check_once(do_restart=True, stale=args.stale, startup=startup)
            except Exception as e:
                log.exception("看门狗检查异常：%s", e)
            last_cycle_ts = time.time()
            startup = False
            time.sleep(args.interval)
    except KeyboardInterrupt:
        log.info("看门狗退出。")


if __name__ == "__main__":
    main()
