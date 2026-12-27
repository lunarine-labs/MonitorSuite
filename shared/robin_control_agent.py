"""Cloud heartbeat and narrowly-scoped remote control agent for MonitorSuite."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
from robin_relay import SOCKS_HOST, SOCKS_PORT, BASE_URL, _token, relay_enabled, start_relay_worker
from robin_http import request_json


ROOT = Path(__file__).resolve().parents[1]
DEVICE_ID = "monitor-pc"
STATE_FILE = ROOT / "var/robin-control-agent.json"
CONTROL_COMMAND_FILE = ROOT / "var/monitor-control-command.json"
CONTROL_STATE_FILE = ROOT / "var/monitor-control-state.json"
CONTROL_SCRIPT = ROOT / "launchers/monitoring-control.ps1"
RECORDING_GUARD_SCRIPT = ROOT / "shared/check-recording-idle.ps1"
RESTART_SCRIPT = Path(__file__).resolve().parents[1] / 'dashboard' / 'runtime' / 'restart-monitor-service.ps1'
LOOP_SECONDS = 5
COMMAND_POLL_SECONDS = 10
NOTIFICATION_SYNC_SECONDS = 5
LOCAL_CONTROL_POLL_SECONDS = 1
HEARTBEAT_SECONDS = 30
RESULT_DIR = STATE_FILE.parent / "command-results"
LOCAL_ACK_REQUEST = ROOT / "dashboard/var/notification-ack-request.json"

MAIN_TASKS = (
    "BiliDynamicWatch_MonitorSuiteCommunity",
    "BiliLiveMonitor_MonitorSuiteCommunity",
    "DouyinLiveRecorder_MonitorSuiteCommunity",
)
WATCHDOG_TASKS = (
    "BiliDynamicWatchdog_MonitorSuiteCommunity",
    "BiliLiveMonitor_Watchdog_MonitorSuiteCommunity",
    "DouyinLiveRecorder_Watchdog_MonitorSuiteCommunity",
)
RESTART_TASKS = {
    "restart_bili_dynamic": "BiliDynamicWatch_MonitorSuiteCommunity",
    "restart_bili_live": "BiliLiveMonitor_MonitorSuiteCommunity",
    "restart_douyin": "DouyinLiveRecorder_MonitorSuiteCommunity",
}
_last_local_ack_id = ""
_last_cloud_ack_id = ""
_control_busy = threading.Lock()
_unsaved_results: dict[Path, dict] = {}

MONITOR_HEALTH = {
    "bili_dynamic": {
        "label": "B站动态",
        "task": "BiliDynamicWatch_MonitorSuiteCommunity",
        "path": ROOT / "apps/bili-dynamic/data/health.json",
        "stale_after": 180,
    },
    "bili_live": {
        "label": "B站直播",
        "task": "BiliLiveMonitor_MonitorSuiteCommunity",
        "path": Path(os.environ["APPDATA"]) / "monitorsuite_community_bili_live" / "heartbeat.json",
        "stale_after": 180,
    },
    "douyin_live": {
        "label": "抖音直播",
        "task": "DouyinLiveRecorder_MonitorSuiteCommunity",
        "path": ROOT / "apps/douyin-recorder/logs/dlr_health.json",
        "stale_after": 180,
    },
}


def _socks_available() -> bool:
    if not SOCKS_PORT:
        return False
    try:
        with socket.create_connection((SOCKS_HOST, SOCKS_PORT), timeout=0.5):
            return True
    except OSError:
        return False


def _request(method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    proxy = (SOCKS_HOST, SOCKS_PORT) if _socks_available() else None
    return request_json(
        method,
        BASE_URL + path,
        token=_token(),
        body=body,
        socks_proxy=proxy,
        timeout=20,
    )


def _local_post(path: str, body: dict[str, Any]) -> None:
    request_json(
        "POST", "http://127.0.0.1:19527" + path, body=body, timeout=5
    )


def _hidden_subprocess_options() -> dict[str, Any]:
    options: dict[str, Any] = {
        "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0),
    }
    if sys.platform == "win32":
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 0
        options["startupinfo"] = startupinfo
    return options


def _powershell(script: str, *, timeout: float = 90, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    script = '[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); ' + script
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        env=env,
        **_hidden_subprocess_options(),
        check=False,
    )


def _recording_guard(scope: str) -> tuple[bool, str]:
    result = _powershell(
        '& $env:MONITORSUITE_CONTROL_SCRIPT -Scope $env:MONITORSUITE_CONTROL_ARGUMENT; exit $LASTEXITCODE',
        env={**os.environ, "MONITORSUITE_CONTROL_SCRIPT": str(RECORDING_GUARD_SCRIPT), "MONITORSUITE_CONTROL_ARGUMENT": scope},
    )
    if result.returncode == 0:
        return True, ""
    return False, (result.stdout or result.stderr or "无法确认当前录制状态")[-500:].strip()


_task_read_lock = threading.Lock()


def _com_task_rows(names):
    # Dynamic dispatch needs no generated wrappers or user-site packages.
    from comtypes import CoInitialize, CoUninitialize, COMError
    from comtypes.client import CreateObject

    def read():
        scheduler = CreateObject("Schedule.Service", dynamic=True)
        scheduler.Connect()
        folder = scheduler.GetFolder("\\")
        out = []
        for name in names:
            try:
                state = int(folder.GetTask(name).State)
            except COMError as error:
                state = -1 if error.hresult == -2147024894 else 0
            out.append(dict(name=name, state=state))
        return out

    CoInitialize()
    try:
        return read()
    finally:
        CoUninitialize()


def _compat_task_rows(names):
    # Older installations may not have the optional COM binding yet.
    quoted = ",".join("'" + name.replace("'", "''") + "'" for name in names)
    # One Task Scheduler connection for all six names. Six separate CIM
    # lookups have exceeded 90 seconds under memory pressure on Windows.
    script = (
        "$ErrorActionPreference='Stop';"
        "$scheduler=New-Object -ComObject Schedule.Service;$scheduler.Connect();"
        "$root=$scheduler.GetFolder('\\');"
        f"$names=@({quoted});$items=foreach($name in $names){{"
        "try{$state=[int]$root.GetTask($name).State}"
        "catch{$state=if($_.Exception.HResult -eq -2147024894){-1}else{0}};"
        "[pscustomobject]@{name=$name;state=$state}};"
        "$items|ConvertTo-Json -Compress"
    )
    result = _powershell(script, timeout=12)
    return json.loads(result.stdout) if result.returncode == 0 else []


def _task_states(*, timeout=5.0) -> dict[str, str]:
    names = MAIN_TASKS + WATCHDOG_TASKS
    states = {name: "Unknown" for name in names}
    labels = {-1: "Missing", 1: "Disabled", 2: "Queued", 3: "Ready", 4: "Running"}
    values = None
    if not _task_read_lock.acquire(timeout=min(1., timeout)):
        return states

    def collect():
        nonlocal values
        try:
            try:
                values = _com_task_rows(names)
            except ImportError:
                values = _compat_task_rows(names)
        except Exception:
            values = None
        finally:
            _task_read_lock.release()

    # At most one native scheduler call may be outstanding. An unresponsive
    # service must not starve ACKs, spawn unbounded threads or replay stale data.
    worker = threading.Thread(target=collect, daemon=True, name="scheduler-status")
    try:
        worker.start()
    except RuntimeError:
        _task_read_lock.release()
        return states
    worker.join(timeout)
    if worker.is_alive() or not isinstance(values, list):
        return states
    seen = set()
    for item in values:
        if not isinstance(item, dict):
            continue
        name, state = item.get("name"), item.get("state")
        if not isinstance(name, str) or name not in states:
            continue
        states[name] = labels.get(state, "Unknown") if name not in seen and type(state) is int else "Unknown"
        seen.add(name)
    return states


def _control_mode(tasks: dict[str, str]) -> str:
    values = [tasks.get(name, "Unknown") for name in MAIN_TASKS + WATCHDOG_TASKS]
    if values and all(value == "Disabled" for value in values):
        return "paused"
    if values and all(value not in {"Disabled", "Missing", "Unknown"} for value in values):
        return "active"
    return "mixed"


def _write_control_state(
    mode: str | None = None,
    *,
    command_id: str = "",
    success: bool | None = None,
    message: str = "",
    tasks: dict[str, str] | None = None,
) -> dict[str, Any]:
    current_tasks = tasks or _task_states()
    payload = {
        "mode": mode or _control_mode(current_tasks),
        "commandId": command_id,
        "taskStates": current_tasks,
        "lastResult": success,
        "message": message,
        "updatedAt": datetime.now(timezone.utc).isoformat(),
    }
    CONTROL_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = CONTROL_STATE_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(CONTROL_STATE_FILE)
    return payload


def _run_local_control(action: str) -> tuple[bool, str]:
    mode = {"pause_all_force": "PauseForce", "pause_all": "Pause", "resume_all": "Resume"}[action]
    result = _powershell(
        '& $env:MONITORSUITE_CONTROL_SCRIPT -Mode $env:MONITORSUITE_CONTROL_ARGUMENT; exit $LASTEXITCODE',
        env={**os.environ, "MONITORSUITE_CONTROL_SCRIPT": str(CONTROL_SCRIPT), "MONITORSUITE_CONTROL_ARGUMENT": mode},
    )
    if result.returncode == 0:
        return True, "三个监控已恢复" if mode == "Resume" else "三个监控已暂停"
    return False, (result.stderr or result.stdout or "本机控制执行失败")[-500:]


def _poll_local_control() -> None:
    claimed = CONTROL_COMMAND_FILE.with_suffix(".executing.json")
    if not (claimed.exists() or CONTROL_COMMAND_FILE.exists()) or not _control_busy.acquire(blocking=False):
        return
    try:
        if claimed.exists():
            # The previous agent stopped mid-command. Report the observed task state
            # without repeating an action that may already have taken effect.
            previous = json.loads(claimed.read_text(encoding="utf-8-sig"))
            _write_control_state(command_id=str(previous.get("commandId", "")), success=False,
                                 message="代理曾中断，请按当前任务状态核对操作结果")
            claimed.unlink()
            return
        CONTROL_COMMAND_FILE.rename(claimed)
        _consume_local_control(claimed)
    finally:
        _control_busy.release()


def _consume_local_control(claimed: Path) -> None:
    command_id = ""
    try:
        command = json.loads(claimed.read_text(encoding="utf-8-sig"))
        command_id = str(command.get("commandId", ""))
        action = str(command.get("action", ""))
        if not command_id or action not in {"pause_all_force", "resume_all"}:
            raise ValueError("本机控制请求无效")

        transient_mode = "pausing" if action == "pause_all_force" else "resuming"
        _write_control_state(transient_mode, command_id=command_id, message="命令正在执行")
        success, message = _run_local_control(action)
        tasks = _task_states()
        actual_mode = _control_mode(tasks)
        expected_mode = "paused" if action == "pause_all_force" else "active"
        success = success and actual_mode == expected_mode
        if not success and actual_mode != expected_mode:
            message = f"{message}；当前任务状态未完全一致"
        _write_control_state(
            actual_mode,
            command_id=command_id,
            success=success,
            message=message,
            tasks=tasks,
        )
    except Exception as error:
        _write_control_state("mixed", command_id=command_id, success=False, message=str(error)[-500:])
    claimed.unlink(missing_ok=True)



def _local_control_loop() -> None:
    try:
        _write_control_state(message="本机控制代理已就绪")
    except Exception:
        pass
    while True:
        try:
            _poll_local_control()
        except Exception:
            pass
        time.sleep(LOCAL_CONTROL_POLL_SECONDS)


def _share_summary() -> dict[str, Any]:
    shanghai = timezone(timedelta(hours=8))
    now = datetime.now(shanghai)
    year = now.year
    report = request_json("GET", f"http://127.0.0.1:19527/api/annual-reports/{year}", timeout=5)
    stats = report["stats"]
    days = {day["date"]: {"count": day["sessions"], "minutes": round(day["liveSeconds"] / 60)}
            for day in report["days"] if day["sessions"] or day["liveSeconds"]}
    sources = defaultdict(lambda: {"count": 0, "seconds": 0})
    for row in stats["sources"]:
        platform = {"bili": "B站", "douyin": "抖音", "twitch": "Twitch"}.get(row["sourceId"].split("_")[0], "其他")
        sources[platform]["count"] += row["sessions"]
        sources[platform]["seconds"] += row["liveSeconds"]
    return {"year": year, "generatedAt": report["generatedAt"], "days": days,
            "sources": {key: {"count": value["count"], "minutes": round(value["seconds"] / 60)}
                        for key, value in sources.items()}, "totalCount": stats["liveSessions"],
            "totalMinutes": round(stats["totalLiveSeconds"] / 60), "activeDays": stats["activeDays"]}


def _monitor_health(tasks: dict[str, str]) -> dict[str, dict[str, Any]]:
    now = time.time()
    result: dict[str, dict[str, Any]] = {}
    for key, spec in MONITOR_HEALTH.items():
        path = spec["path"]
        exists = path.exists()
        try:
            age_seconds = max(0, round(now - path.stat().st_mtime, 1)) if exists else None
        except OSError:
            exists = False
            age_seconds = None
        task_state = tasks.get(str(spec["task"]), "Unknown")
        fresh = bool(exists and age_seconds is not None and age_seconds <= int(spec["stale_after"]))
        result[key] = {
            "label": spec["label"],
            "taskState": task_state,
            "fresh": fresh,
            "ageSeconds": age_seconds,
            "staleAfterSeconds": spec["stale_after"],
        }
    return result


def _heartbeat() -> None:
    tasks = _task_states()
    if _control_busy.acquire(blocking=False):
        try:
            _write_control_state(tasks=tasks)
        finally:
            _control_busy.release()
    running = sum(state == "Running" for state in tasks.values())
    health = _monitor_health(tasks)
    unknown = sum(state == "Unknown" for state in tasks.values())
    if unknown:
        summary = f"{running} 个监控任务确认运行，{unknown} 个状态暂未取得"
    elif tasks and all(state == "Disabled" for state in tasks.values()):
        summary = "监控已暂停"
    else:
        stale = [value["label"] for value in health.values()
                 if value["taskState"] == "Running" and not value["fresh"]]
        summary = f"{running}/{len(tasks)} 个监控任务正在运行"
        if stale:
            summary += "；" + "、".join(stale) + "心跳过期"
    try:
        share = {"share": _share_summary()}
    except (OSError, RuntimeError, ValueError, KeyError, TypeError):
        share = {}
    _request("POST", f"/v1/devices/{DEVICE_ID}/heartbeat", {
        "recipientId": "owner",
        "displayName": "监控电脑",
        "offlineAfterSeconds": 180,
        "payload": {
            "summary": summary,
            "tasks": tasks,
            "health": health,
            "computer": socket.gethostname(),
            **share,
        },
    })


def _run_action(action: str) -> tuple[bool, str]:
    guard_scope = {
        "pause_all": "all",
        "restart_bili_live": "bili_live",
        "restart_douyin": "douyin_live",
    }.get(action)
    if guard_scope:
        safe, reason = _recording_guard(guard_scope)
        if not safe:
            return False, reason
    if action in {"pause_all", "resume_all"}:
        return _run_local_control(action)
    if action in RESTART_TASKS:
        service_id = {'restart_bili_dynamic': 'bili_dynamic', 'restart_bili_live': 'bili_live',
                      'restart_douyin': 'douyin_live'}[action]
        result = _powershell(
            '& $env:MONITORSUITE_CONTROL_SCRIPT -ServiceId $env:MONITORSUITE_CONTROL_ARGUMENT; '
            'if (-not $?) { exit $LASTEXITCODE }',
            env={**os.environ, "MONITORSUITE_CONTROL_SCRIPT": str(RESTART_SCRIPT),
                 "MONITORSUITE_CONTROL_ARGUMENT": service_id},
        )
        if result.returncode in (73, 74):
            return False, ('录制已开始，已取消重启' if result.returncode == 73 else '无法确认录制空闲，已取消重启')
        if result.returncode == 0:
            try:
                verified = json.loads(result.stdout.strip())
                if verified.get('ok') and int(verified.get('verifiedPid') or 0) > 0:
                    return True, '监控已重启，新进程和心跳已确认'
            except (ValueError, TypeError, AttributeError):
                pass
            return False, '重启命令已结束，但未取得新进程与心跳确认'
        return False, "重启失败，请检查本机任务和监控日志"
    return False, "不支持的远程操作"


def _save_result(path, result):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(result, handle, ensure_ascii=False)
        handle.flush()
        os.fsync(handle.fileno())
    temporary.replace(path)


def _report_result(path):
    result = json.loads(path.read_text(encoding="utf-8"))
    response = _request("POST", f"/v1/commands/{path.stem}/complete", result)
    if response.get("completed") or response.get("expired"):
        path.unlink(missing_ok=True)


def _poll_commands() -> None:
    for path, result in list(_unsaved_results.items()):
        try:
            _save_result(path, result)
            del _unsaved_results[path]
        except OSError:
            pass
    for path in RESULT_DIR.glob("*.json"):
        if path in _unsaved_results:
            continue
        try:
            _report_result(path)
        except (OSError, ValueError, RuntimeError):
            continue
    response = _request("GET", f"/v1/commands/pending?deviceId={DEVICE_ID}")
    for command in response.get("commands", []):
        command_id = str(command.get("id", ""))
        action = str(command.get("action", ""))
        if not command_id or not all(c.isalnum() or c in "-_" for c in command_id):
            continue
        if not _control_busy.acquire(blocking=False):
            return
        try:
            try:
                _request("POST", f"/v1/commands/{command_id}/claim", {})
            except Exception:
                continue
            path = RESULT_DIR / f"{command_id}.json"
            try:
                _save_result(path, {"success": False, "message": "代理中断，未能确认动作结果，请核对任务状态"})
            except OSError:
                result = {"success": False, "message": "本机无法保存结果，命令未执行"}
                _unsaved_results[path] = result
                continue
            try:
                success, message = _run_action(action)
            except Exception as error:
                success, message = False, f"本机动作异常：{type(error).__name__}"
            result = {"success": success, "message": message}
            _unsaved_results[path] = result
            _save_result(path, result)
            del _unsaved_results[path]
            _report_result(path)
        finally:
            _control_busy.release()


def _sync_notification_actions() -> None:
    global _last_local_ack_id, _last_cloud_ack_id
    if LOCAL_ACK_REQUEST.exists():
        try:
            action = json.loads(LOCAL_ACK_REQUEST.read_text(encoding="utf-8-sig"))
            action_id = str(action.get("actionId", ""))
            if action_id and action_id != _last_local_ack_id:
                cursor = LOCAL_ACK_REQUEST.with_suffix(".consumed")
                if not cursor.exists() or cursor.read_text(encoding="utf-8") != action_id:
                    reply = _request("POST", "/v1/notifications/acknowledge-through",
                                     {"eventId": "*", "source": "website", "through": action["occurredAt"]})
                    if reply.get("acknowledged") is not True:
                        raise ValueError("未收到通知确认回执")
                    temporary = cursor.with_suffix(".consumed.tmp")
                    temporary.write_text(action_id, encoding="utf-8")
                    temporary.replace(cursor)
                _last_local_ack_id = action_id
        except (OSError, ValueError, KeyError, RuntimeError):
            # Keep the original cutoff for retry; incoming phone ACKs can still be read.
            pass

    state = _request("GET", "/v1/notifications/state").get("state")
    if not isinstance(state, dict):
        return
    action_id = str(state.get("actionId", ""))
    if not action_id or action_id == _last_cloud_ack_id:
        return
    try:
        occurred = datetime.fromisoformat(str(state.get("occurredAt", "")).replace("Z", "+00:00"))
        recent = (datetime.now(timezone.utc) - occurred.astimezone(timezone.utc)).total_seconds() <= 15 * 60
    except (TypeError, ValueError):
        recent = False
    if recent and state.get("source") != "website":
        _local_post("/api/notifications/remote-ack", state)
    # Only consume the action after local delivery succeeds; an unavailable
    # dashboard must leave this action eligible for the next poll.
    _last_cloud_ack_id = action_id


def _write_state(ok: bool, error: str = "") -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    temporary = STATE_FILE.with_suffix(".tmp")
    temporary.write_text(json.dumps({
        "updatedAt": datetime.now(timezone.utc).isoformat(),
        "connected": ok,
        "error": error[-500:],
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(STATE_FILE)


def _run_due(due: dict[str, float], errors: dict[str, str]) -> None:
    # A failed or slow heartbeat must not skip the command and notification polls.
    for name, seconds, action in (("heartbeat", HEARTBEAT_SECONDS, _heartbeat),
                                  ("commands", COMMAND_POLL_SECONDS, _poll_commands),
                                  ("notifications", NOTIFICATION_SYNC_SECONDS, _sync_notification_actions)):
        now = time.monotonic()
        if now < due.get(name, 0):
            continue
        due[name] = now + seconds
        try:
            action()
        except Exception as exc:
            errors[name] = f"{name}: {type(exc).__name__}"
        else:
            errors.pop(name, None)


def main() -> None:
    start_relay_worker()
    threading.Thread(target=_local_control_loop, name="local-monitor-control", daemon=True).start()
    if not relay_enabled():
        while True:
            time.sleep(LOOP_SECONDS)
    due: dict[str, float] = {}
    errors: dict[str, str] = {}
    while True:
        _run_due(due, errors)
        try:
            _write_state(not errors, " | ".join(errors.values()))
        except OSError:
            pass  # Disks may be full. Keep polling and retry the state file next cycle.
        time.sleep(LOOP_SECONDS)


if __name__ == "__main__":
    main()
