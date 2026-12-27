# -*- coding: utf-8 -*-
"""DouyinLiveRecorder process and business-health watchdog."""
import argparse
import configparser
import datetime
import json
import logging
import os
import subprocess
import sys
import time
import psutil
import urllib.error
import urllib.request
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR.parents[1]))
from shared.watchdog_alert_queue import stage_alert, refill_alerts, discard_alerts
LOG_DIR = SCRIPT_DIR / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
CONFIG_INI = SCRIPT_DIR / "config" / "config.ini"
START_VBS = SCRIPT_DIR / "start_hidden.vbs"
HEALTH_FILE = LOG_DIR / "dlr_health.json"
MAIN_LOCK_FILE = LOG_DIR / "dlr_main.lock"
MAIN_LEASE_FILE = LOG_DIR / "dlr_main_lease.json"
WATCHDOG_LOCK_FILE = LOG_DIR / "dlr_watchdog.lock"
STATE_FILE = SCRIPT_DIR / "dlr_watchdog_state.json"

DEFAULT_HEARTBEAT_STALE = 180
DEFAULT_BUSINESS_STALE = 900
DEFAULT_INTERVAL = 60
STALE_ON_HEALTHY_ALERT_KEYS = frozenset({
    "repeated_failures", "monitor_stale", "recovery_failed", "recovery_waiting_recording",
})
MAX_PENDING_ALERTS = 20
MAX_RECOVERY_BACKOFF = 15 * 60

_watchdog_lock_handle = None
_main_seen_at = None
_resume_grace_until = 0.0

log = logging.getLogger("dlr-watchdog")
if not log.handlers:
    log.setLevel(logging.INFO)
    handler = logging.FileHandler(LOG_DIR / "dlr_watchdog.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"
    ))
    log.addHandler(handler)
    log.propagate = False


def atomic_write_json(path: Path, data: dict) -> bool:
    tmp = path.with_suffix(path.suffix + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        return True
    except OSError as e:
        log.error("状态写入失败 %s: %s", path, e)
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def load_feishu_creds() -> dict:
    creds = {"app_id": "", "app_secret": "", "chat_id": ""}
    try:
        cp = configparser.ConfigParser()
        cp.read(CONFIG_INI, encoding="utf-8-sig")
        if cp.has_section("推送配置"):
            creds["app_id"] = cp.get("推送配置", "飞书应用AppID", fallback="").strip()
            creds["app_secret"] = cp.get("推送配置", "飞书应用AppSecret", fallback="").strip()
            creds["chat_id"] = cp.get("推送配置", "飞书群聊ChatID", fallback="").strip()
    except (OSError, configparser.Error) as e:
        log.warning("读取飞书配置失败: %s", e)
    return creds


def send_feishu(text: str) -> bool:
    creds = load_feishu_creds()
    if not all(creds.values()):
        log.warning("飞书配置不完整，提醒保留在待发队列")
        return False
    try:
        token_req = urllib.request.Request(
            "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
            data=json.dumps({
                "app_id": creds["app_id"], "app_secret": creds["app_secret"]
            }).encode("utf-8"),
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        with urllib.request.urlopen(token_req, timeout=10) as response:
            token_data = json.loads(response.read().decode("utf-8"))
        token = token_data.get("tenant_access_token", "")
        if not token:
            log.error("飞书令牌获取失败: %s", token_data.get("msg") or "无令牌")
            return False
        message_req = urllib.request.Request(
            "https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id",
            data=json.dumps({
                "receive_id": creds["chat_id"],
                "msg_type": "text",
                "content": json.dumps({"text": text}, ensure_ascii=False),
            }, ensure_ascii=False).encode("utf-8"),
            headers={
                "Content-Type": "application/json; charset=utf-8",
                "Authorization": f"Bearer {token}",
            },
        )
        with urllib.request.urlopen(message_req, timeout=10) as response:
            result = json.loads(response.read().decode("utf-8"))
        if result.get("code") != 0:
            log.error("飞书提醒发送失败: %s", result.get("msg") or result)
            return False
        return True
    except (OSError, ValueError, urllib.error.URLError) as e:
        log.error("飞书提醒暂时发不出去: %s", e)
        return False


def _try_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")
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
        return None
    return handle


def _unlock(handle) -> None:
    try:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except (OSError, ValueError):
        pass
    try:
        handle.close()
    except OSError:
        pass


def is_main_running() -> bool:
    handle = _try_lock(MAIN_LOCK_FILE)
    if handle is None:
        return True
    _unlock(handle)
    return False


def ensure_single_instance() -> bool:
    global _watchdog_lock_handle
    handle = _try_lock(WATCHDOG_LOCK_FILE)
    if handle is None:
        log.info("已有 DLR 看门狗实例在运行，本实例退出")
        return False
    _watchdog_lock_handle = handle
    return True


def read_json_file(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, json.JSONDecodeError):
        return {}


def read_health() -> dict:
    return read_json_file(HEALTH_FILE)


def read_lease() -> dict:
    return read_json_file(MAIN_LEASE_FILE)


def same_instance(health: dict, lease: dict) -> bool:
    try:
        return (
            bool(health.get("instance_id"))
            and health.get("instance_id") == lease.get("instance_id")
            and int(health.get("pid") or 0) == int(lease.get("pid") or 0)
            and abs(
                float(health.get("process_started_at") or 0)
                - float(lease.get("process_started_at") or 0)
            ) < 0.01
        )
    except (TypeError, ValueError):
        return False


def value_age(data: dict, field: str) -> float:
    value = data.get(field)
    if not isinstance(value, (int, float)) or value <= 0:
        return -1.0
    return max(0.0, time.time() - float(value))


def windows_process_matches_lease(lease: dict) -> bool:
    try:
        pid = int(lease.get("pid") or 0)
        started_at = float(lease.get("process_started_at") or 0)
    except (TypeError, ValueError):
        return False
    if pid <= 0 or started_at <= 0:
        return False
    script = (
        "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
        f"$p=Get-CimInstance Win32_Process -Filter 'ProcessId = {pid}';"
        "if(-not $p){exit 3};"
        "$created=([DateTimeOffset]$p.CreationDate).ToUnixTimeMilliseconds()/1000.0;"
        "[pscustomobject]@{pid=$p.ProcessId;created_at=$created;"
        "command_line=$p.CommandLine}|ConvertTo-Json -Compress"
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True, encoding="utf-8", errors="replace", timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if result.returncode != 0:
            return False
        process = json.loads(result.stdout)
        command_line = str(process.get("command_line") or "").casefold().replace("/", "\\")
        expected_root = str(SCRIPT_DIR.resolve()).casefold().replace("/", "\\").rstrip("\\") + "\\"
        expected_entries = tuple(
            str((SCRIPT_DIR / name).resolve()).casefold().replace("/", "\\")
            for name in ("start_headless.py", "main.py")
        )
        return (
            int(process.get("pid") or 0) == pid
            and abs(float(process.get("created_at") or 0) - started_at) <= 30
            and expected_root in command_line
            and any(entry in command_line for entry in expected_entries)
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def kill_main_tree(lease: dict) -> bool:
    try:
        pid = int(lease.get("pid") or 0)
    except (TypeError, ValueError):
        pid = 0
    if pid <= 0 or pid == os.getpid() or not windows_process_matches_lease(lease):
        log.error("主进程租约与实际进程不一致，为避免误杀已停止自动结束")
        return False
    try:
        if os.name == "nt":
            result = subprocess.run(
                ["taskkill", "/PID", str(pid), "/T", "/F"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if result.returncode != 0:
                log.error("结束 DLR 进程树失败(pid=%s)，退出码=%s", pid, result.returncode)
                return False
            return True
        os.kill(pid, 9)
        return True
    except (OSError, subprocess.SubprocessError) as e:
        log.error("结束 DLR 进程树失败(pid=%s): %s", pid, e)
        return False


def start_main() -> bool:
    try:
        creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        subprocess.Popen(
            ["wscript.exe", str(START_VBS)], cwd=str(SCRIPT_DIR),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=creationflags, close_fds=True,
        )
        return True
    except OSError as e:
        log.error("启动 DLR 失败: %s", e)
        return False


def default_state() -> dict:
    return {
        "restart_count": 0,
        "recovery_failures": 0,
        "next_recovery_ts": 0,
        "last_alert_keys": {},
        "pending_alerts": [],
    }


def load_state() -> dict:
    state = default_state()
    try:
        loaded = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            state.update(loaded)
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    if not isinstance(state.get("last_alert_keys"), dict):
        state["last_alert_keys"] = {}
    if not isinstance(state.get("pending_alerts"), list):
        state["pending_alerts"] = []
    return state


def save_state(state: dict) -> bool:
    return atomic_write_json(STATE_FILE, state)


def flush_pending_alerts(state=None, force=False, max_items=2) -> int:
    state = state or load_state()
    try:
        refill_alerts(state, STATE_FILE.with_suffix('.overflow.sqlite3'), save_state, MAX_PENDING_ALERTS)
    except Exception as error:
        log.error("溢出提醒暂时无法回填，继续检查主程序: %s", type(error).__name__)
    now = time.time()
    sent = 0
    for item in list(state["pending_alerts"]):
        if sent >= max_items:
            break
        if not force and float(item.get("next_attempt", 0)) > now:
            continue
        if send_feishu(str(item.get("text") or "")):
            state["pending_alerts"].remove(item)
            state["last_alert_keys"][str(item.get("key") or "")] = now
            sent += 1
            save_state(state)
            continue
        attempts = int(item.get("attempts", 0)) + 1
        item["attempts"] = attempts
        item["next_attempt"] = now + min(3600, 60 * (2 ** min(attempts - 1, 6)))
        save_state(state)
        break
    return len(state["pending_alerts"])


def queue_alert(text: str, key: str, cooldown=0) -> bool:
    state = load_state()
    now = time.time()
    if cooldown and now - float(state["last_alert_keys"].get(key, 0)) < cooldown:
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


def build_alert_text(problem: str, recovered: bool, detail="") -> str:
    situations = {
        "not_running": "抖音录制程序刚才意外退出了。",
        "health_missing": "抖音录制程序还在，但无法确认它是否正常工作。",
        "heartbeat_stale": "抖音录制程序已经几分钟没有更新运行状态，可能卡住了。",
        "business_stale": "抖音录制程序还在，但很久没有完成一轮直播间检查。",
        "monitor_stale": "抖音录制程序还在，但已经很久没有成功取得直播间状态，可能是网络或接口卡住了。",
        "lease_missing": "抖音录制程序还在，但它的实例身份记录缺失，无法安全确认该操作哪个进程。",
        "instance_mismatch": "抖音录制程序的运行身份与健康记录对不上，可能残留了上一次运行的数据。",
        "repeated_failures": "抖音录制程序连续多轮检查失败，继续运行也可能漏掉直播。",
        "stop_failed": "发现抖音录制程序异常，但 Windows 没有允许我关闭旧进程。",
        "start_failed": "我尝试重新打开抖音录制程序，但没有成功。",
    }
    situation = situations.get(problem, "抖音录制程序出现异常。")
    if detail:
        situation += f"\n{detail}"
    when = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    if recovered:
        action = "我已经自动重新打开，现在会继续检查和录制，你不用操作。"
        return f"抖音录制监控已自动恢复\n\n{situation}\n{action}\n\n时间：{when}"
    action = "请重启一次电脑。开机后会自动恢复，不需要重新设置。"
    return f"抖音录制监控需要你处理一下\n\n{situation}\n{action}\n\n时间：{when}"


def schedule_recovery_retry(state: dict) -> int:
    failures = int(state.get("recovery_failures", 0)) + 1
    delay = min(MAX_RECOVERY_BACKOFF, 30 * (2 ** min(failures - 1, 5)))
    state["recovery_failures"] = failures
    state["next_recovery_ts"] = time.time() + delay
    save_state(state)
    log.warning("自动恢复失败，第 %d 次；%d 秒后再试", failures, delay)
    return delay


def clear_recovery_backoff(state: dict) -> None:
    if state.get("recovery_failures") or state.get("next_recovery_ts"):
        state["recovery_failures"] = 0
        state["next_recovery_ts"] = 0
        save_state(state)


def clear_stale_fault_alerts(state: dict, health=None) -> int:
    resolved = set(STALE_ON_HEALTHY_ALERT_KEYS)
    health = health or {}
    try:
        if float(health['disk_free_gb']) >= float(health['disk_limit_gb']) >= 0:
            resolved.add('disk_low')
    except (TypeError, ValueError, KeyError):
        pass
    probes = health.get('room_probes')
    if isinstance(probes, dict) and len(probes) == health.get('monitoring_count'):
        if all(isinstance(item, dict) and not item.get('stale') and (item.get('last_success_ts') or item.get('last_media_ts'))
               for item in probes.values()):
            resolved.add('room_probe_failed')
    try:
        removed = discard_alerts(
            state,
            resolved,
            STATE_FILE.with_suffix(".overflow.sqlite3"),
            save_state,
        )
    except Exception as error:
        log.error("清理过期故障提醒失败，继续检查主程序: %s", type(error).__name__)
        return 0
    if removed:
        log.info("主程序已恢复健康，撤销 %d 条过时的故障待发提醒", removed)
    return removed


def maybe_alert_disk(health: dict) -> None:
    try:
        free = float(health.get("disk_free_gb"))
        limit = float(health.get("disk_limit_gb"))
    except (TypeError, ValueError):
        return
    if free < 0 or free >= limit:
        return
    text = (
        "抖音录制空间不足\n\n"
        f"录制磁盘只剩 {free:.1f} GB，低于设置的 {limit:.1f} GB。\n"
        "程序会暂停新录制，请清理空间后再继续。"
    )
    queue_alert(text, "disk_low", cooldown=6 * 3600)


def update_resume_grace(last_cycle_ts: float, interval: int, heartbeat_stale: int) -> bool:
    global _resume_grace_until
    now = time.time()
    if now - last_cycle_ts <= max(120, interval * 3):
        return False
    grace = min(heartbeat_stale, 120)
    _resume_grace_until = now + grace
    log.info("检测到电脑可能刚从休眠中恢复，宽限 %d 秒", grace)
    return True


_unverified_snapshot = ("", 0)


def _capture_may_be_running(lease: dict) -> bool:
    """A stale text heartbeat alone cannot authorize terminating an active capture."""
    try:
        owner = psutil.Process(int(lease.get("pid") or 0))
        if abs(owner.create_time() - float(lease.get("process_started_at") or 0)) >= 1:
            return True
        for child in owner.children(recursive=True):
            try:
                if child.name().lower() in ("ffmpeg", "ffmpeg.exe"):
                    return True
            except psutil.NoSuchProcess:
                continue
        return False
    except (TypeError, ValueError, psutil.Error, OSError):
        return True


def check_once(do_restart=True, heartbeat_stale=DEFAULT_HEARTBEAT_STALE,
               business_stale=DEFAULT_BUSINESS_STALE, respect_grace=True, startup=False) -> bool:
    global _main_seen_at, _unverified_snapshot
    now = time.time()
    running = is_main_running()
    health = read_health()
    lease = read_lease()
    generation_matches = same_instance(health, lease)
    heartbeat_age = value_age(health, "last_heartbeat_ts")
    business_age = value_age(health, "last_cycle_ts")
    monitor_age = value_age(health, "last_monitor_success_ts")
    cycle_failures = int(health.get("consecutive_cycle_failures") or 0)
    monitor_failures = int(health.get("consecutive_monitor_failures") or 0)
    monitoring_count = int(health.get("monitoring_count") or 0)

    if running:
        if _main_seen_at is None:
            _main_seen_at = now
        process_age = now - _main_seen_at
    else:
        _main_seen_at = None
        process_age = -1

    if respect_grace and running and now < _resume_grace_until:
        return False
    if respect_grace and running and process_age <= min(heartbeat_stale, 120):
        return False

    healthy = (
        running and 0 <= heartbeat_age <= heartbeat_stale
        and generation_matches
        and 0 <= business_age <= business_stale and cycle_failures < 5
        and (monitoring_count <= 0 or 0 <= monitor_age <= business_stale)
        and monitor_failures < 5
    )
    if healthy:
        _unverified_snapshot = ("", 0)
        state = load_state()
        clear_recovery_backoff(state)
        clear_stale_fault_alerts(state, health)
        probes = health.get("room_probes")
        problems = [key for key, item in probes.items() if not isinstance(item, dict) or item.get("stale")] \
            if isinstance(probes, dict) else []
        if problems:
            rooms = health.get('room_states') or {}
            names = [(rooms.get(key) or {}).get('anchor_name') or key[:8] for key in problems]
            queue_alert("抖音有房间连续探测失败或长时间未更新，请检查 " + "、".join(names)
                        + "。其他房间继续监控。", "room_probe_failed", cooldown=3600)
        maybe_alert_disk(health)
        flush_pending_alerts()
        return False

    if not running:
        problem, reason = "not_running", "主进程未运行"
    elif not lease:
        problem, reason = "lease_missing", "主进程租约缺失或损坏"
    elif not health:
        problem, reason = "health_missing", "健康状态文件缺失或损坏"
    elif not generation_matches:
        problem, reason = "instance_mismatch", "锁、租约与健康文件不属于同一运行实例"
    elif heartbeat_age < 0 or heartbeat_age > heartbeat_stale:
        problem, reason = "heartbeat_stale", f"进程心跳已停 {int(max(0, heartbeat_age))}s"
    elif business_age < 0 or business_age > business_stale:
        problem, reason = "business_stale", f"业务循环已停 {int(max(0, business_age))}s"
    elif monitoring_count > 0 and (monitor_age < 0 or monitor_age > business_stale):
        problem, reason = "monitor_stale", f"直播间状态已连续 {int(max(0, monitor_age))}s 未成功获取"
    else:
        failures = max(cycle_failures, monitor_failures)
        problem, reason = "repeated_failures", f"连续业务失败 {failures} 轮"
    bootstrapping = startup and not running
    if bootstrapping:
        log.info("看门狗启动，准备拉起抖音主任务")
    else:
        log.warning("[WATCHDOG] %s", reason)
    if not do_restart:
        return True

    if problem in ("health_missing", "lease_missing", "instance_mismatch"):
        previous, count = _unverified_snapshot
        count = count + 1 if previous == problem else 1
        _unverified_snapshot = (problem, count)
        if count < 3:
            log.info("运行状态未能复核（%d/3），稍后重读，保留主进程", count)
            return True
    else:
        _unverified_snapshot = ("", 0)

    # 进程还活着、心跳新鲜、实例一致、主循环也仍在迭代，只是"取得直播间状态"这层出了问题
    # （抖音风控、网络抖动、cookie 失效、对方长期未开播导致的接口异常等）。重启主进程
    # 无法解决这类业务层问题，只会造成反复的自杀式重启，并让网页在重启窗口误显示"崩了"。
    # 因此这类只发告警提醒人工排查，不杀进程、不重启。真正的进程死亡/卡死（not_running、
    # heartbeat_stale、instance_mismatch、business_stale 等）仍照常走下面的重启恢复。
    if problem in ("monitor_stale", "repeated_failures"):
        queue_alert(build_alert_text(problem, False), problem, cooldown=3600)
        return True

    state = load_state()
    next_recovery = float(state.get("next_recovery_ts", 0))
    if now < next_recovery:
        return True

    if running:
        if _capture_may_be_running(lease):
            log.warning("有录制或无法排除录制，暂缓重启主进程")
            queue_alert("抖音监控状态异常，检测到录制进程或无法核实录制状态，暂未重启。"
                        "看门狗会继续复查。", "recovery_waiting_recording", cooldown=3600)
            return True
        if not kill_main_tree(lease):
            schedule_recovery_retry(state)
            queue_alert(build_alert_text("stop_failed", False),
                        "recovery_failed", cooldown=3600)
            return True
        deadline = time.time() + 15
        while time.time() < deadline and is_main_running():
            time.sleep(0.5)
        if is_main_running():
            schedule_recovery_retry(state)
            queue_alert(build_alert_text("stop_failed", False),
                        "recovery_failed", cooldown=3600)
            return True

    previous_instance_id = str(lease.get("instance_id") or "")
    if not start_main():
        schedule_recovery_retry(state)
        queue_alert(build_alert_text("start_failed", False),
                    "recovery_failed", cooldown=3600)
        return True
    deadline = time.time() + 30
    new_health = {}
    while time.time() < deadline:
        new_health = read_health()
        new_lease = read_lease()
        if (is_main_running()
                and same_instance(new_health, new_lease)
                and str(new_lease.get("instance_id") or "") != previous_instance_id
                and 0 <= value_age(new_health, "last_heartbeat_ts") <= 30):
            break
        time.sleep(0.5)
    else:
        schedule_recovery_retry(state)
        queue_alert(build_alert_text("start_failed", False),
                    "recovery_failed", cooldown=3600)
        return True

    _main_seen_at = time.time()
    state = load_state()
    count_key = "startup_count" if bootstrapping else "restart_count"
    state[count_key] = int(state.get(count_key, 0)) + 1
    state["recovery_failures"] = 0
    state["next_recovery_ts"] = 0
    save_state(state)
    clear_stale_fault_alerts(state, new_health)
    if bootstrapping:
        log.info("抖音主任务随看门狗启动（累计第 %d 次）", state[count_key])
    else:
        queue_alert(build_alert_text(problem, True), f"recovered_{int(time.time())}")
        log.info("DLR 已自动恢复（累计第 %d 次）", state[count_key])
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description="DouyinLiveRecorder 看门狗")
    parser.add_argument("--check", action="store_true", help="只检查一次，不重启")
    parser.add_argument("--stale", type=int, default=DEFAULT_HEARTBEAT_STALE,
                        help="进程心跳超时秒数")
    parser.add_argument("--business-stale", type=int, default=DEFAULT_BUSINESS_STALE,
                        help="业务循环超时秒数")
    parser.add_argument("--interval", type=int, default=DEFAULT_INTERVAL,
                        help="检查间隔秒数")
    args = parser.parse_args()
    log.info("DLR 看门狗启动：每 %ds 检查，进程阈值 %ds，业务阈值 %ds",
             args.interval, args.stale, args.business_stale)
    if args.check:
        abnormal = check_once(
            do_restart=False, heartbeat_stale=args.stale,
            business_stale=args.business_stale, respect_grace=False,
        )
        log.info("单次检查完成，异常=%s", abnormal)
        return 1 if abnormal else 0
    if not ensure_single_instance():
        return 0

    last_cycle_ts = time.time()
    startup = True
    try:
        while True:
            try:
                update_resume_grace(last_cycle_ts, args.interval, args.stale)
                check_once(
                    do_restart=True, heartbeat_stale=args.stale,
                    business_stale=args.business_stale, startup=startup,
                )
            except Exception as e:
                log.exception("看门狗检查异常: %s", e)
            last_cycle_ts = time.time()
            startup = False
            time.sleep(max(10, args.interval))
    except KeyboardInterrupt:
        log.info("DLR 看门狗退出")
    finally:
        if _watchdog_lock_handle is not None:
            _unlock(_watchdog_lock_handle)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
