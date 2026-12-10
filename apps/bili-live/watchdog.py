# -*- coding: utf-8 -*-
"""Compatibility entry point for the scheduled watchdog task."""
import runpy
from pathlib import Path


def main():
    target = Path(__file__).resolve().with_name("live_monitor_watchdog.py")
    runpy.run_path(str(target), run_name="__main__")


if __name__ == "__main__":
    main()
