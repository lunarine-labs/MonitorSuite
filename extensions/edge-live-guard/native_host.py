"""Local Edge bridge: accepts room IDs only, never commands, cookies or URLs."""
import json
import os
from pathlib import Path
import re
import struct
import sys
import time

ROOT = Path(os.environ["APPDATA"]) / "monitorsuite_community_bili_live" / "edge_tabs"


def read_exact(stream, count):
    result = b""
    while len(result) < count:
        chunk = stream.read(count - len(result))
        if not chunk:
            raise EOFError
        result += chunk
    return result


def snapshot(message):
    instance, rooms = message.get("instance", ""), message.get("rooms")
    if not re.fullmatch(r"[a-f0-9-]{36}", instance) or not isinstance(rooms, list) or len(rooms) > 5000:
        raise ValueError("Invalid snapshot")
    if any(not isinstance(room, str) or not re.fullmatch(r"[0-9]{1,20}", room) for room in rooms):
        raise ValueError("Invalid room")
    ROOT.mkdir(parents=True, exist_ok=True)
    target = ROOT / (instance + ".json")
    temporary = target.with_suffix(f".{os.getpid()}.tmp")
    temporary.write_text(json.dumps({"updated_at": time.time(), "rooms": sorted(set(rooms))}), encoding="utf-8")
    os.replace(temporary, target)
    for old in ROOT.glob("*.json"):
        try:
            if time.time() - old.stat().st_mtime > 86400:
                old.unlink()
        except OSError:
            pass
    return target


def main():
    if os.name == "nt":
        import msvcrt
        msvcrt.setmode(sys.stdin.fileno(), os.O_BINARY)
        msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
    target = None
    try:
        while True:
            size = struct.unpack("<I", read_exact(sys.stdin.buffer, 4))[0]
            if size > 200000:
                return
            target = snapshot(json.loads(read_exact(sys.stdin.buffer, size)))
            reply = b'{"ok":true}'
            sys.stdout.buffer.write(struct.pack("<I", len(reply)) + reply)
            sys.stdout.buffer.flush()
    except (EOFError, OSError, ValueError, TypeError, AttributeError):
        pass
    finally:
        if target:
            try:
                target.unlink(missing_ok=True)
            except OSError:
                pass


if __name__ == "__main__":
    main()
