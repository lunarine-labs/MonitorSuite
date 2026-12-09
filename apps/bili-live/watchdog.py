# -*- coding: utf-8 -*-
"""Compatibility entry point for the scheduled watchdog task."""
import os
import sys
from pathlib import Path


def main():
    target = Path(__file__).resolve().with_name("live_monitor_watchdog.py")
    os.execv(sys.executable, [sys.executable, str(target), *sys.argv[1:]])


if __name__ == "__main__":
    main()
