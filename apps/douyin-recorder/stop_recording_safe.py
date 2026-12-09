"""Safely pause Douyin recording without touching unrelated FFmpeg jobs."""
from __future__ import annotations

import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from dlr_game_gate import kill_dlr_ffmpeg, set_disable_record


def main() -> int:
    if not set_disable_record("是"):
        return 1
    kill_dlr_ffmpeg()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
