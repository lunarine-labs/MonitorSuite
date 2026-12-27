from __future__ import annotations

import hashlib
import json
import os
import subprocess
import threading
import time
import uuid
from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from typing import Any


_NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0


def classify_recording_outcome(media_ok: bool, stalled: bool) -> str:
    """Classify an FFmpeg exit without discarding already-valid media."""
    if not media_ok:
        return "invalid"
    return "stalled_valid" if stalled else "valid"


def resolve_audio_only_save_type(save_type: str) -> str:
    """Pick the output format for a stream that carries no video track.

    Keeps an already audio-typed configuration untouched; every video
    container falls back to M4A so the recorder skips video validation and
    the TS-to-MP4 packaging chain, both of which require a video stream.
    """
    normalized = str(save_type or "").upper()
    if any(token in normalized for token in ("MP3", "M4A", "音频")):
        return save_type
    return "M4A音频"


def build_audio_ffmpeg_output_args(
    save_type: str,
    *,
    split_by_time: bool,
    split_time: str,
    output_path: str,
) -> list[str]:
    """Build FFmpeg output arguments for audio recording.

    A segmented ``.m4a`` output must use the MP4 muxer.  Using MPEG-TS behind
    an M4A extension produces playable data for FFmpeg/VLC, but the file is not
    a real M4A container and is rejected by common players and taggers.
    """
    is_mp3 = "MP3" in str(save_type or "").upper()
    args = [
        "-map", "0:a",
        "-c:a", "libmp3lame" if is_mp3 else "aac",
    ]
    if not is_mp3:
        args.extend(["-bsf:a", "aac_adtstoasc"])
    args.extend(["-ab", "320k"])

    if split_by_time:
        args.extend(["-f", "segment", "-segment_time", str(split_time)])
        if not is_mp3:
            args.extend([
                "-segment_format", "mp4",
                "-segment_format_options",
                "movflags=+empty_moov+default_base_moof:frag_duration=1000000:flush_packets=1",
            ])
        args.extend(["-reset_timestamps", "1"])
    elif not is_mp3:
        # Write the header immediately and flush one-second fragments. A hard
        # stop may lose the last fragment, not the entire current audio file.
        args.extend(["-movflags", "+empty_moov+default_base_moof", "-frag_duration", "1000000"])

    args.extend(["-flush_packets", "1"])
    args.append(str(output_path))
    return args


def should_terminate_room_worker(*, commented: bool, recording_paused: bool) -> bool:
    """Only a removed/commented target ends monitoring; a global pause ends FFmpeg only."""
    if recording_paused and not commented:
        return False
    return bool(commented)


def game_capture_paused(marker: Path, *, now: float | None = None) -> bool:
    try:
        expires = json.loads(marker.read_text(encoding="utf-8")).get("expires_at")
        return (time.time() if now is None else now) < float(expires)
    except (OSError, TypeError, ValueError, AttributeError):
        return False


def atomic_write_json(
    file_path: str | Path,
    payload: Any,
    lock: threading.Lock | threading.RLock | None = None,
) -> None:
    """Atomically replace JSON without sharing a fixed temporary filename."""
    target = Path(file_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    guard = lock if lock is not None else nullcontext()
    with guard:
        temporary = target.with_name(
            f"{target.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex}.tmp"
        )
        try:
            with open(temporary, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            for attempt in range(3):
                try:
                    os.replace(temporary, target)
                    break
                except PermissionError:
                    if attempt == 2:
                        raise
                    time.sleep(.05 * (attempt + 1))
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass


def room_key(url: str) -> str:
    return hashlib.sha1(str(url).strip().encode("utf-8")).hexdigest()[:16]


class RoomProbes:
    """Only configured rooms count. Writer progress substitutes for a blocked probe loop."""

    def __init__(self):
        self.lock = threading.Lock()
        self.targets = {}

    def configure(self, urls):
        keys = {room_key(url) for url in urls}
        with self.lock:
            self.targets = {key: self.targets.get(key) or dict(
                started_at=time.time(), last_probe_ts=0, last_success_ts=0,
                last_media_ts=0, failures=0) for key in keys}

    def observe(self, url, success, media=False):
        with self.lock:
            item = self.targets.get(room_key(url))
            if item is None:
                return
            now = time.time()
            if media:
                item['last_media_ts'] = now
                return
            item['last_probe_ts'] = now
            if success:
                item.update(last_success_ts=now, failures=0)
            else:
                item['failures'] += 1

    def snapshot(self, stale_seconds=900):
        with self.lock:
            items = {key: dict(value) for key, value in self.targets.items()}
        now = time.time()
        for item in items.values():
            reference = max(item['last_success_ts'], item['last_media_ts'], item['started_at'])
            item['stale'] = (item['failures'] >= 5 or now - reference > stale_seconds)
        return items


class RoomEventStore:
    """Durable per-room live state and transition journal for the dashboard."""

    def __init__(self, state_path: str | Path, events_path: str | Path):
        self.state_path = Path(state_path)
        self.events_path = Path(events_path)
        self.lock = threading.RLock()
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.events_path.parent.mkdir(parents=True, exist_ok=True)
        self.rooms: dict[str, dict[str, Any]] = self._load()

    def _load(self) -> dict[str, dict[str, Any]]:
        try:
            parsed = json.loads(self.state_path.read_text(encoding="utf-8"))
            rooms = parsed.get("rooms", parsed)
            return rooms if isinstance(rooms, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self.lock:
            return json.loads(json.dumps(self.rooms, ensure_ascii=False))

    def live_event_id(self, url: str) -> str:
        with self.lock:
            return self.rooms.get(room_key(url), {}).get("live_event_id", "")

    def _save(self, rooms) -> None:
        payload = {"version": 1, "rooms": rooms, "updated_at": datetime.now().astimezone().isoformat()}
        temporary = self.state_path.with_name(f"{self.state_path.name}.{os.getpid()}.tmp")
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self.state_path)

    def update(
        self,
        url: str,
        anchor_name: str = "",
        *,
        active: bool | None = None,
        recording: bool | None = None,
        unrecordable: bool | None = None,
        title: str = "",
        requested_quality: str = "",
        selected_quality: str = "",
        available_qualities: list[str] | tuple[str, ...] | None = None,
        recording_output_pattern: str = "",
        recording_save_type: str = "",
        recording_live_title: str = "",
        recording_cover_base: str = "",
        recording_started_at: str = "",
        recording_package_requested: bool | None = None,
        recording_delete_origin: bool | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any] | None:
        key = room_key(url)
        observed_at = timestamp or datetime.now().astimezone().isoformat()
        with self.lock:
            if self.rooms.get(key, {}).get("pending_event"):
                self._finish_event(key, recovering=True)
            previous = dict(self.rooms.get(key) or {})
            current = {
                "room_key": key,
                "url": str(url),
                "anchor_name": anchor_name or previous.get("anchor_name") or "抖音主播",
                "title": title or previous.get("title") or "",
                "active": bool(previous.get("active", False)),
                "recording": bool(previous.get("recording", False)),
                "unrecordable": bool(previous.get("unrecordable", False)),
                "requested_quality": (
                    str(requested_quality).strip()
                    or str(previous.get("requested_quality") or "")
                ),
                "selected_quality": (
                    str(selected_quality).strip()
                    or str(previous.get("selected_quality") or "")
                ),
                "available_qualities": list(previous.get("available_qualities") or []),
                "recording_output_pattern": (
                    str(recording_output_pattern).strip()
                    or str(previous.get("recording_output_pattern") or "")
                ),
                "recording_save_type": (
                    str(recording_save_type).strip()
                    or str(previous.get("recording_save_type") or "")
                ),
                "recording_live_title": (
                    str(recording_live_title).strip()
                    or str(previous.get("recording_live_title") or "")
                ),
                "recording_cover_base": (
                    str(recording_cover_base).strip()
                    or str(previous.get("recording_cover_base") or "")
                ),
                "recording_started_at": (
                    str(recording_started_at).strip()
                    or str(previous.get("recording_started_at") or "")
                ),
                "recording_package_requested": bool(previous.get("recording_package_requested", False)),
                "recording_delete_origin": bool(previous.get("recording_delete_origin", False)),
                "updated_at": observed_at,
            }
            if available_qualities is not None:
                current["available_qualities"] = [
                    str(item).strip()
                    for item in available_qualities
                    if str(item).strip()
                ]
            if active is not None:
                current["active"] = bool(active)
            if current["active"]:
                current["live_event_id"] = previous.get("live_event_id") or f"douyin:{key}:{uuid.uuid4().hex}"
            if recording is not None:
                current["recording"] = bool(recording)
            if unrecordable is not None:
                current["unrecordable"] = bool(unrecordable)
            if recording_package_requested is not None:
                current["recording_package_requested"] = bool(recording_package_requested)
            if recording_delete_origin is not None:
                current["recording_delete_origin"] = bool(recording_delete_origin)
            if not current["active"]:
                current["recording"] = False
                current["unrecordable"] = False

            previous_active = bool(previous.get("active", False))
            if active is None or previous_active == current["active"]:
                self._commit_room(key, current)
                return None
            event_type = "live_start" if current["active"] else "live_end"
            name = current["anchor_name"]
            event = {
                "id": f"douyin:{key}:{event_type}:{int(time.time() * 1000)}",
                "type": event_type,
                "relayEventId": current.get("live_event_id", ""),
                "sourceId": "douyin_live",
                "sourceName": f"抖音直播 · {name}",
                "title": f"{name}{' 开播了' if current['active'] else ' 下播了'}",
                "detail": current["title"] or f"抖音直播 · {name}",
                "timestamp": observed_at,
                "url": current["url"],
                "roomKey": key,
                "anchorName": name,
            }
            self._commit_room(key, {**current, "pending_event": event})
            self._finish_event(key, recovering=False)
            return event

    def _commit_room(self, key, current):
        rooms = {**self.rooms, key: current}
        self._save(rooms)
        self.rooms = rooms

    def _finish_event(self, key, recovering):
        current = dict(self.rooms[key])
        event = current.pop("pending_event")
        present = False
        needs_newline = False
        if recovering and self.events_path.exists():
            with self.events_path.open("rb") as journal:
                for line in journal:
                    needs_newline = not line.endswith(b"\n")
                    try:
                        row = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(row, dict) and row.get("id") == event["id"]:
                        present = True
        if not present or needs_newline:
            with open(self.events_path, "ab") as handle:
                if needs_newline:
                    handle.write(b"\n")
                if not present:
                    handle.write((json.dumps(event, ensure_ascii=False) + "\n").encode("utf-8"))
                handle.flush()
                os.fsync(handle.fileno())
        self._commit_room(key, current)


def output_files(output_pattern: str | Path) -> list[Path]:
    path = Path(output_pattern)
    name = path.name
    if "%" not in name:
        return [path] if path.exists() else []
    import re

    parts = re.split(r"(%0?\d*d)", name)
    exact = ''.join(r'([0-9]+)' if re.fullmatch(r'%0?\d*d', part) else re.escape(part) for part in parts)
    if not path.parent.is_dir():
        return []
    matches = [(tuple(map(int, match.groups())), item) for item in path.parent.iterdir()
               if (match := re.fullmatch(exact, item.name)) and item.is_file()]
    return [item for _, item in sorted(matches)]


def capture_stop_requested(runtime_dir: Path, pid: int, created: float) -> bool:
    request = runtime_dir / 'stop_capture' / f'{pid}.json'
    try:
        data = json.loads(request.read_text(encoding='utf-8'))
        return (abs(float(data['created']) - created) < 1
                and 0 <= time.time() - float(data['requested_at']) < 60)
    except (OSError, ValueError, KeyError, TypeError):
        return False


def total_output_size(output_pattern: str | Path) -> int:
    total = 0
    for path in output_files(output_pattern):
        try:
            total += path.stat().st_size
        except OSError:
            pass
    return total


def _capture_log_tail(log_path: str | Path) -> str:
    try:
        with open(log_path, 'rb') as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - 16384))
            return handle.read().decode('utf-8', errors='replace').lower()
    except OSError:
        return ''


def capture_transport_failed(log_path: str | Path) -> bool:
    """Inspect a bounded stderr tail; do not expose signed URLs to callers."""
    tail = _capture_log_tail(log_path)
    return any(token in tail for token in (
        'stream ends prematurely', 'error during demuxing', 'failed to resolve hostname',
        'connection timed out', 'connection reset', 'i/o error', 'http error',
    ))


def classify_capture_failure(log_path: str | Path) -> str:
    tail = _capture_log_tail(log_path)
    for code in ('403', '404', '410'):
        if f'http error {code}' in tail or f'server returned {code}' in tail:
            return 'http_' + code
    if any(term in tail for term in ('could not write header', 'error writing trailer', 'cannot be muxed')):
        return 'muxer'
    if any(term in tail for term in ('invalid data found', 'could not find codec parameters', 'error during demuxing')):
        return 'demuxer'
    if any(term in tail for term in ('timed out', 'connection reset', 'failed to resolve', 'i/o error')):
        return 'transport'
    return 'unknown'


def validate_media(output_pattern: str | Path, require_video: bool = True, *, thorough: bool = True) -> tuple[bool, str]:
    import sys
    suite_root = str(Path(__file__).resolve().parents[3])
    if suite_root not in sys.path:
        sys.path.insert(0, suite_root)
    from shared.media_validation import validate_media_file
    files = [path for path in output_files(output_pattern) if path.stat().st_size > 0]
    if not files:
        return False, "未生成非空媒体文件"
    for target in files:
        ok, detail = validate_media_file(target, require_video=require_video, thorough=thorough)
        if not ok:
            return False, detail
    return True, f"已验收 {len(files)} 个分段"
