"""Best-effort Robin Relay sender shared by all monitor processes.

The relay is an independent notification path. A failure here never changes the
monitor result or the existing Feishu delivery path.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes
import json
import os
import socket
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

try:
    # Monitor apps import this module as ``shared.robin_relay``.
    from .robin_http import request_json
except ImportError:
    # The standalone control agent places ``shared`` directly on sys.path.
    from robin_http import request_json

try:
    from .robin_relay_outbox import RelayOutbox
except ImportError:
    from robin_relay_outbox import RelayOutbox


ROOT = Path(__file__).resolve().parents[1]
SECRET_FILE = ROOT / "services" / "robin-relay" / ".secrets" / "relay-secrets.dpapi.json"
LOCAL_CONFIG = ROOT / "var" / "robin-relay.local.json"
try:
    _local_config = json.loads(LOCAL_CONFIG.read_text(encoding="utf-8-sig"))
except FileNotFoundError:
    _local_config = {}
BASE_URL = str(_local_config.get("url", "")).rstrip("/")
if BASE_URL and not BASE_URL.startswith("https://"):
    raise ValueError("Robin Relay URL must start with https://")
RELAY_URL = BASE_URL + "/v1/events" if BASE_URL else ""
SOCKS_HOST = str(_local_config.get("socks_host", "127.0.0.1"))
SOCKS_PORT = int(_local_config.get("socks_port", 0))


def relay_enabled():
    return bool(RELAY_URL and SECRET_FILE.is_file())
OUTBOX_FILE = ROOT / "var" / "robin-relay-outbox.sqlite3"
LOG_FILE = ROOT / "logs" / "robin-relay.log"

IMPORTANT_TERMS = (
    "开播", "直播开始", "重新开播", "新动态", "发布动态",
    "监控异常", "录制失败", "录制异常", "cookie失效", "cookie 失效",
    "连接失败", "连续失败", "需要介入", "掉线", "崩溃", "风控",
)


class _Blob(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _unprotect(hex_value: str) -> str:
    # Use private ctypes function objects. Bilibili's secure_store registers
    # its own DataBlob pointer type on the shared ctypes.windll functions.
    wt = ctypes.wintypes
    unprotect = ctypes.WinDLL("crypt32", use_last_error=True).CryptUnprotectData
    unprotect.argtypes = (
        ctypes.POINTER(_Blob), ctypes.POINTER(wt.LPWSTR),
        ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.c_void_p,
        wt.DWORD, ctypes.POINTER(_Blob),
    )
    unprotect.restype = wt.BOOL
    local_free = ctypes.WinDLL("kernel32").LocalFree
    local_free.argtypes = (ctypes.c_void_p,)
    local_free.restype = ctypes.c_void_p

    encrypted = bytes.fromhex(hex_value)
    source_buffer = ctypes.create_string_buffer(encrypted)
    source = _Blob(len(encrypted), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_ubyte)))
    result = _Blob()
    flags = 0x1  # CRYPTPROTECT_UI_FORBIDDEN for unattended tasks.
    if not unprotect(ctypes.byref(source), None, None, None, None, flags, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(result.pbData, result.cbData).decode("utf-16-le")
    finally:
        local_free(result.pbData)


def _token() -> str:
    values = json.loads(SECRET_FILE.read_text(encoding="utf-8-sig"))
    return _unprotect(str(values["INGEST_TOKEN"]))


def _event_type(text: str) -> str:
    lowered = text.lower()
    if "开播" in lowered or "直播开始" in lowered:
        return "live_start"
    if "动态" in lowered:
        return "dynamic_update"
    if "录制" in lowered:
        return "recording_error"
    if "cookie" in lowered or "风控" in lowered:
        return "authentication_error"
    return "monitor_error"


def _important(title: str, body: str) -> bool:
    combined = f"{title}\n{body}".lower()
    return any(term.lower() in combined for term in IMPORTANT_TERMS)


def _socks_available() -> bool:
    if not SOCKS_PORT:
        return False
    try:
        with socket.create_connection((SOCKS_HOST, SOCKS_PORT), timeout=0.5):
            return True
    except OSError:
        return False


_worker_lock = threading.Lock()
_worker_wakeup = threading.Event()
_worker_thread: Optional[threading.Thread] = None
_outbox_instance: Optional[RelayOutbox] = None


def _log(message: str) -> None:
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > 1024 * 1024:
            backup = LOG_FILE.with_suffix(".log.1")
            try:
                backup.unlink(missing_ok=True)
                LOG_FILE.replace(backup)
            except OSError:
                pass
        with LOG_FILE.open("a", encoding="utf-8") as handle:
            stamp = datetime.now().astimezone().isoformat(timespec="seconds")
            handle.write(f"[{stamp}] {message}\n")
    except OSError:
        pass


def _outbox() -> RelayOutbox:
    global _outbox_instance
    with _worker_lock:
        if _outbox_instance is None:
            _outbox_instance = RelayOutbox(OUTBOX_FILE)
        return _outbox_instance


def _send_payload(payload: dict) -> bool:
    if not SECRET_FILE.exists():
        raise FileNotFoundError(f"Robin Relay 凭据不存在: {SECRET_FILE}")
    request_json(
        "POST",
        RELAY_URL,
        token=_token(),
        body=payload,
        socks_proxy=(SOCKS_HOST, SOCKS_PORT) if _socks_available() else None,
        timeout=15,
    )
    return True


def deliver_live_event(title, body, event_id, event_type, occurred_at):
    """The Bilibili session queue owns retries until the relay acknowledges the event."""
    if not relay_enabled():
        return True
    return _send_payload({
        'id': event_id, 'recipientId': 'owner', 'source': 'bilibili-live',
        'type': event_type, 'title': title[:240], 'body': body[:4000],
        'occurredAt': occurred_at,
    })


def flush_relay_outbox(max_items: int = 20) -> int:
    """Try due relay events and return the number still pending."""
    store = _outbox()
    for item in store.due(max_items):
        event_id = item["event_id"]
        try:
            _send_payload(item["payload"])
            store.mark_delivered(event_id)
            _log(f"delivered event_id={event_id}")
        except Exception as error:
            store.mark_failed(event_id, error)
            _log(f"failed event_id={event_id} error={type(error).__name__}: {error}")
    store.prune_delivered()
    return store.pending_count()


def _worker_loop() -> None:
    while True:
        _worker_wakeup.wait(30)
        _worker_wakeup.clear()
        try:
            flush_relay_outbox()
        except Exception as error:
            _log(f"worker_error {type(error).__name__}: {error}")


def start_relay_worker() -> None:
    """Start one lightweight retry worker in the current process."""
    global _worker_thread
    if not relay_enabled():
        return
    with _worker_lock:
        if _worker_thread is not None and _worker_thread.is_alive():
            _worker_wakeup.set()
            return
        _worker_thread = threading.Thread(
            target=_worker_loop,
            name="robin-relay-outbox",
            daemon=True,
        )
        _worker_thread.start()
    _worker_wakeup.set()


def notify_robin_async(title: str, body: str, source: str, event_id: Optional[str] = None, *,
                       event_type: Optional[str] = None) -> Optional[str]:
    """Durably enqueue one important event, then deliver it in the background."""
    if not relay_enabled():
        return None
    title = str(title or "Robin 提醒")
    body = str(body or "")
    source = str(source or "monitor")
    if event_type is None and not _important(title, body):
        return None

    occurred_at = datetime.now(timezone.utc).isoformat()
    event_id = str(event_id or f"{source}:{uuid.uuid4().hex}")[:160]
    payload = {
        "id": event_id,
        "recipientId": "owner",
        "type": event_type or _event_type(f"{title}\n{body}"),
        "source": source,
        "title": title[:240],
        "body": body[:4000],
        "occurredAt": occurred_at,
    }

    try:
        inserted = _outbox().enqueue(event_id, payload)
    except Exception as error:
        _log(f"enqueue_failed event_id={event_id} error={type(error).__name__}: {error}")
        return None

    if inserted:
        _log(f"queued event_id={event_id} source={source}")
    start_relay_worker()
    return event_id
