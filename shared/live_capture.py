"""Shared FFmpeg history controls and privacy-preserving stage timing."""
import json
import logging
import math
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import urlsplit


def history_segments(value):
    value = str(value).strip()
    return int(value) if value in {str(n) for n in range(4, 13)} else 0


def media_protocol(url):
    try:
        address = urlsplit(url or '')
    except ValueError:
        return 'other'
    if address.scheme in ('http', 'https'):
        path = address.path.lower()
        if path.endswith('.m3u8'):
            return 'hls'
        if path.endswith('.flv'):
            return 'flv'
    return 'other'


def with_hls_history(command, count):
    """Extend one HLS input only. The same writer continues at the live edge."""
    index = command.index('-i')
    if history_segments(count) and media_protocol(command[index + 1]) == 'hls':
        return command[:index] + ['-live_start_index', str(-int(count))] + command[index:]
    return command


def platform_start(value, observed_at):
    """Accept a plausible Unix timestamp. Platform-specific fields are selected upstream."""
    try:
        stamp = float(value)
    except (ValueError, TypeError, OverflowError):
        return None
    return stamp if math.isfinite(stamp) and 1_500_000_000 <= stamp <= observed_at else None


class QuietRotatingHandler(RotatingFileHandler):
    def handleError(self, record):
        # Telemetry must never stop detection/capture or repeat a disk-full error.
        pass


class LiveTrace:
    def __init__(self, path, platform):
        self.platform = platform
        self.logger = logging.Logger(f'live-trace-{platform}')
        self.logger.addHandler(QuietRotatingHandler(Path(path), maxBytes=2**20, backupCount=3,
                                                   encoding='utf-8', delay=True))

    def mark(self, event, stage, *, at=None, **fields):
        if event:
            self.logger.info(json.dumps(dict(platform=self.platform, event=event, stage=stage,
                                             ts=time.time() if at is None else at, **fields),
                                        ensure_ascii=False, allow_nan=False))


def watch_muxed_media(pipe, trace, event, attempt, *, ready=None, progress=None):
    """Record first advancing output timestamp, drain the pipe until exit."""
    def read():
        seen = False
        try:
            for line in pipe:
                key, _, value = line.strip().partition(b'=')
                if key == b'out_time_us' and value.isdigit() and int(value) > 0:
                    if progress is not None and int(value) > progress.get("media_us", 0):
                        now = time.time()
                        progress.setdefault("first_media_ts", now)
                        progress.update(media_us=int(value), last_media_ts=now)
                    if seen:
                        continue
                    seen = True
                    if ready is not None:
                        ready.set()
                    if trace:
                        trace.mark(event, 'first_media_muxed', attempt=attempt, media_us=int(value))
        except (OSError, ValueError):
            pass
        finally:
            pipe.close()

    worker = threading.Thread(target=read, name='ffmpeg-progress', daemon=True)
    worker.start()
    return worker
