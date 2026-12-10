from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import re
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
from typing import Any

import requests

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
LOG_DIR = BASE_DIR / "logs"
HEALTH_PATH = DATA_DIR / "health.json"
STATE_PATH = DATA_DIR / "state.json"
EVENTS_PATH = DATA_DIR / "events.jsonl"
LOCK_PATH = DATA_DIR / "monitor.lock"

for directory in (DATA_DIR, LOG_DIR):
    directory.mkdir(parents=True, exist_ok=True)

log = logging.getLogger("twitch-live")
log.setLevel(logging.INFO)
handler = RotatingFileHandler(LOG_DIR / "twitch-live.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8")
handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
log.addHandler(handler)

STOP = threading.Event()
WAKE = threading.Event()
RECORDERS: dict[str, subprocess.Popen] = {}


def _try_file_lock(path: Path):
    """Acquire one byte without using PID probing, which is destructive on Windows."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, "a+b")
    if path.stat().st_size == 0:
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


def _unlock_file(handle) -> None:
    if handle is None:
        return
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


def atomic_json(path: Path, value: Any) -> None:
    temporary = path.with_suffix(path.suffix + f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, path)


def read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def load_config(path: Path) -> dict[str, Any]:
    config = read_json(path, {})
    secrets = read_json(BASE_DIR / "secrets.local.json", {})
    for key in ("client_id", "client_secret", "user_access_token"):
        if secrets.get(key):
            config[key] = secrets[key]
    if secrets.get("feishu"):
        config["feishu"] = secrets["feishu"]
    channels = config.get("channels", [])
    if not isinstance(channels, list):
        raise ValueError("channels 必须是数组")
    normalized = []
    for item in channels:
        if isinstance(item, str):
            item = {"login": item}
        login = str(item.get("login", "")).strip().lower()
        if login and login.replace("_", "").isalnum():
            normalized.append({
                "login": login,
                "display_name": str(item.get("display_name", "")).strip(),
                "record": bool(item.get("record", True)),
                "note": str(item.get("note", "")).strip(),
            })
    config["channels"] = normalized
    config["poll_interval"] = max(20, int(config.get("poll_interval", 60)))
    return config


class SingleInstance:
    def __init__(self):
        self.handle = None

    def __enter__(self):
        self.handle = _try_file_lock(LOCK_PATH)
        if self.handle is None:
            raise RuntimeError("Twitch 监控已运行")
        self.handle.seek(1)
        self.handle.truncate()
        self.handle.write(str(os.getpid()).encode("ascii"))
        self.handle.flush()
        return self

    def __exit__(self, *_):
        _unlock_file(self.handle)
        self.handle = None


class TwitchApi:
    def __init__(self, config: dict[str, Any]):
        self.client_id = str(config.get("client_id", "")).strip()
        self.client_secret = str(config.get("client_secret", "")).strip()
        self.token = ""
        self.expires_at = 0.0
        self.session = requests.Session()

    def app_token(self) -> str:
        if self.token and time.time() < self.expires_at - 120:
            return self.token
        response = self.session.post(
            "https://id.twitch.tv/oauth2/token",
            data={"client_id": self.client_id, "client_secret": self.client_secret, "grant_type": "client_credentials"},
            timeout=20,
        )
        response.raise_for_status()
        payload = response.json()
        self.token = payload["access_token"]
        self.expires_at = time.time() + int(payload.get("expires_in", 3600))
        return self.token

    def get(
        self,
        endpoint: str,
        params: list[tuple[str, str]],
        *,
        retry_auth: bool = True,
    ) -> list[dict[str, Any]]:
        response = self.session.get(
            "https://api.twitch.tv/helix/" + endpoint,
            params=params,
            headers={"Client-Id": self.client_id, "Authorization": "Bearer " + self.app_token()},
            timeout=20,
        )
        if response.status_code == 401 and retry_auth:
            self.token = ""
            return self.get(endpoint, params, retry_auth=False)
        response.raise_for_status()
        return response.json().get("data", [])

    def users(self, logins: list[str]) -> dict[str, dict[str, Any]]:
        rows = self.get("users", [("login", login) for login in logins]) if logins else []
        return {str(row["login"]).lower(): row for row in rows}

    def streams(self, user_ids: list[str]) -> dict[str, dict[str, Any]]:
        rows = self.get("streams", [("user_id", user_id) for user_id in user_ids]) if user_ids else []
        return {str(row["user_id"]): row for row in rows}


class EventSubListener(threading.Thread):
    """Optional low-latency hint channel; Helix polling remains the source of truth."""

    def __init__(self, config: dict[str, Any], users: dict[str, dict[str, Any]]):
        super().__init__(name="twitch-eventsub", daemon=True)
        self.client_id = str(config.get("client_id", "")).strip()
        self.user_token = str(config.get("user_access_token", "")).strip()
        self.user_ids = [str(user.get("id", "")) for user in users.values() if user.get("id")]

    def subscribe(self, session_id: str) -> None:
        headers = {"Client-Id": self.client_id, "Authorization": "Bearer " + self.user_token, "Content-Type": "application/json"}
        for user_id in self.user_ids:
            for event_type in ("stream.online", "stream.offline"):
                response = requests.post(
                    "https://api.twitch.tv/helix/eventsub/subscriptions",
                    headers=headers,
                    json={
                        "type": event_type,
                        "version": "1",
                        "condition": {"broadcaster_user_id": user_id},
                        "transport": {"method": "websocket", "session_id": session_id},
                    },
                    timeout=15,
                )
                if response.status_code not in (202, 409):
                    log.warning("EventSub 订阅失败 %s/%s: %s", event_type, user_id, response.text[:300])

    def run(self) -> None:
        try:
            import websocket
        except ImportError:
            log.warning("未安装 websocket-client，继续使用 Helix 轮询")
            return
        backoff = 2
        reconnect_url = "wss://eventsub.wss.twitch.tv/ws?keepalive_timeout_seconds=30"
        while not STOP.is_set():
            try:
                def on_message(_socket, raw):
                    nonlocal reconnect_url
                    message = json.loads(raw)
                    message_type = str(message.get("metadata", {}).get("message_type", ""))
                    if message_type == "session_welcome":
                        self.subscribe(str(message["payload"]["session"]["id"]))
                    elif message_type == "notification":
                        WAKE.set()
                    elif message_type == "session_reconnect":
                        reconnect_url = str(message.get("payload", {}).get("session", {}).get("reconnect_url") or reconnect_url)
                        _socket.close()

                app = websocket.WebSocketApp(reconnect_url, on_message=on_message)
                app.run_forever(ping_interval=20, ping_timeout=10)
                backoff = 2
            except Exception as exc:
                log.warning("EventSub 连接中断: %s", exc)
            STOP.wait(backoff)
            backoff = min(backoff * 2, 60)


def append_event(event: dict[str, Any]) -> None:
    with EVENTS_PATH.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False) + "\n")


def feishu_sign(secret: str, timestamp: str) -> str:
    import base64
    return base64.b64encode(hmac.new((timestamp + "\n" + secret).encode(), digestmod=hashlib.sha256).digest()).decode()


def notify_feishu(config: dict[str, Any], title: str, detail: str) -> bool:
    feishu = config.get("feishu") or {}
    webhook = str(feishu.get("webhook_url", "")).strip()
    if not webhook:
        return False
    payload: dict[str, Any] = {"msg_type": "text", "content": {"text": title + "\n" + detail}}
    secret = str(feishu.get("webhook_secret", "")).strip()
    if secret:
        timestamp = str(int(time.time()))
        payload.update({"timestamp": timestamp, "sign": feishu_sign(secret, timestamp)})
    try:
        response = requests.post(webhook, json=payload, timeout=10)
        response.raise_for_status()
        result = response.json()
        accepted = isinstance(result, dict) and result.get("code", result.get("StatusCode")) == 0
        if not accepted:
            log.warning("飞书未确认 Twitch 通知，将按退避重试")
        return accepted
    except (requests.RequestException, ValueError) as exc:
        log.warning("飞书通知失败，将重试: %s", type(exc).__name__)
        return False


def flush_feishu_jobs(config, pending, save, now):
    if not (config.get("feishu") or {}).get("webhook_url"):
        return
    due = [key for key, job in pending.items() if job.get("next_attempt", 0) <= now]
    for key in due[:3]:
        job = pending[key]
        if notify_feishu(config, job["title"], job["detail"]):
            del pending[key]
        else:
            attempts = job.get("attempts", 0) + 1
            pending[key] = dict(job, attempts=attempts, next_attempt=now + min(3600, 30 * 2 ** min(attempts - 1, 7)))
        try:
            save()
        except OSError:
            pending[key] = job
            raise


def recorder_command(config: dict[str, Any], login: str, output: Path) -> list[str]:
    executable = str(config.get("streamlink_path") or "streamlink")
    return [
        executable,
        "--retry-streams", "5",
        "--retry-max", "12",
        "--twitch-supported-codecs", "h264",
        "--force",
        "--output", str(output),
        f"https://www.twitch.tv/{login}",
        str(config.get("record_quality") or "best"),
    ]


def start_recording(config: dict[str, Any], channel: dict[str, Any], display_name: str) -> None:
    login = channel["login"]
    if not config.get("record_enabled", True) or not channel.get("record", True) or login in RECORDERS:
        return
    root = Path(str(config.get("record_dir") or BASE_DIR / "recordings")).resolve()
    # Twitch display names are presentation text, never a path.
    clean = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", display_name).replace("..", "_").strip(" .")
    if not clean or re.fullmatch(r"(?i)(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³])(?:\..*)?", clean):
        clean = login
    directory = (root / clean).resolve()
    if directory.parent != root:
        log.error("拒绝将 Twitch 录制写入录像根目录之外")
        return
    directory.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    output = directory / f"{login}_{stamp}.ts"
    try:
        RECORDERS[login] = subprocess.Popen(
            recorder_command(config, login, output),
            cwd=BASE_DIR,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        log.info("开始录制 %s -> %s", login, output)
    except OSError as exc:
        log.error("启动录制失败 %s: %s", login, exc)


def stop_recording(login: str) -> None:
    process = RECORDERS.pop(login, None)
    if not process or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()


def write_health(
    configured: bool,
    status: str,
    states: dict[str, Any],
    error: str = "",
    *,
    consecutive_failures: int = 0,
    last_success_ts: float | None = None,
    auth_failed: bool = False,
) -> None:
    now = time.time()
    if status == "OK":
        last_success_ts = now
    elif last_success_ts is None:
        previous = read_json(HEALTH_PATH, {})
        last_success_ts = previous.get("last_success_ts")
    active = [value for value in states.values() if value.get("active")]
    atomic_json(HEALTH_PATH, {
        "service": "twitch_live",
        "pid": os.getpid(),
        "configured": configured,
        "status": status,
        "last_heartbeat_ts": now,
        "last_success_ts": last_success_ts,
        "consecutive_failures": consecutive_failures,
        "auth_failed": auth_failed,
        "targets": len(states),
        "active_count": len(active),
        "recording_count": sum(1 for process in RECORDERS.values() if process.poll() is None),
        "channel_states": states,
        "error": error,
    })


def run(config_path: Path, once: bool = False) -> int:
    config = load_config(config_path)
    state = read_json(STATE_PATH, {"channels": {}})
    states = state.get("channels", {}) if isinstance(state.get("channels"), dict) else {}
    pending = state.get("feishu_pending", {}) if isinstance(state.get("feishu_pending"), dict) else {}

    def save_state():
        atomic_json(STATE_PATH, {"version": 1, "updated_at": time.time(), "channels": states, "feishu_pending": pending})
    if not config.get("enabled"):
        write_health(False, "DISABLED", {}, "等待填写 Twitch 开发者信息并启用")
        log.info("Twitch 模块尚未启用")
        return 0
    if not config.get("client_id") or not config.get("client_secret"):
        write_health(False, "NEEDS_CONFIG", {}, "缺少 client_id 或 client_secret")
        return 2

    api = TwitchApi(config)
    eventsub: EventSubListener | None = None
    failures = 0
    previous_health = read_json(HEALTH_PATH, {})
    last_success_ts = previous_health.get("last_success_ts")
    while not STOP.is_set():
        try:
            flush_feishu_jobs(config, pending, save_state, time.time())
        except OSError:
            log.warning("无法保存 Twitch 飞书队列，保留待发状态")
        try:
            channel_config = {item["login"]: item for item in config["channels"]}
            users = api.users(list(channel_config))
            if eventsub is None and config.get("eventsub_enabled") and config.get("user_access_token") and users:
                eventsub = EventSubListener(config, users)
                eventsub.start()
            streams = api.streams([str(row["id"]) for row in users.values()])
            now = time.time()
            next_states: dict[str, Any] = {}
            fresh_notifications = {}
            for login, channel in channel_config.items():
                user = users.get(login, {})
                stream = streams.get(str(user.get("id", "")))
                active = bool(stream)
                display_name = str(user.get("display_name") or channel.get("display_name") or login)
                previous = states.get(login, {})
                next_states[login] = {
                    "login": login,
                    "display_name": display_name,
                    "user_id": str(user.get("id", "")),
                    "active": active,
                    "title": str(stream.get("title", "")) if stream else "",
                    "game_name": str(stream.get("game_name", "")) if stream else "",
                    "started_at": stream.get("started_at") if stream else None,
                    "checked_at_ts": now,
                }
                if previous and bool(previous.get("active")) != active:
                    event_type = "live_start" if active else "live_end"
                    title = display_name + (" 开播了" if active else " 下播了")
                    detail = (str(stream.get("title") or "Twitch 直播已开始") if active else "本场 Twitch 直播已经结束")
                    event_id = f"twitch:{login}:{event_type}:{int(now)}"
                    append_event({
                        "id": event_id,
                        "type": event_type,
                        "sourceId": "twitch_live",
                        "sourceName": "Twitch直播",
                        "title": title,
                        "detail": detail,
                        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
                        "url": f"https://www.twitch.tv/{login}",
                    })
                    if (config.get("feishu") or {}).get("webhook_url"):
                        fresh_notifications.setdefault(event_id, {"title": title, "detail": detail})
                if active:
                    start_recording(config, channel, display_name)
                else:
                    stop_recording(login)
            for login in set(RECORDERS) - set(channel_config):
                stop_recording(login)
            previous_states = states
            previous_pending = pending
            states = next_states
            pending = pending | {key: value for key, value in fresh_notifications.items() if key not in pending}
            try:
                save_state()
            except OSError:
                states = previous_states
                pending = previous_pending
                raise
            try:
                flush_feishu_jobs(config, pending, save_state, now)
            except OSError:
                log.warning("无法保存 Twitch 飞书队列，保留待发状态")
            last_success_ts = now
            write_health(True, "OK", states, last_success_ts=last_success_ts)
            failures = 0
        except Exception as exc:  # keep monitor alive; watchdog handles prolonged failure
            failures += 1
            log.warning("检测循环失败 (%s, HTTP %s)", type(exc).__name__, getattr(getattr(exc, "response", None), "status_code", None))
            response = getattr(exc, "response", None)
            status_code = getattr(response, "status_code", None)
            response_url = str(getattr(response, "url", "") or "")
            auth_failed = status_code in (401, 403) or (
                status_code == 400 and "oauth2/token" in response_url
            )
            write_health(
                True,
                "ERROR",
                states,
                f"连续失败 {failures} 次：{type(exc).__name__}",
                consecutive_failures=failures,
                last_success_ts=last_success_ts,
                auth_failed=auth_failed,
            )
        if once:
            break
        WAKE.wait(config["poll_interval"])
        WAKE.clear()
    for login in list(RECORDERS):
        stop_recording(login)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Twitch 直播监控与录制")
    parser.add_argument("--config", default=str(BASE_DIR / "config.json"))
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    signal.signal(signal.SIGINT, lambda *_: STOP.set())
    signal.signal(signal.SIGTERM, lambda *_: STOP.set())
    try:
        with SingleInstance():
            return run(Path(args.config), args.once)
    except RuntimeError as exc:
        log.error("%s", exc)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
