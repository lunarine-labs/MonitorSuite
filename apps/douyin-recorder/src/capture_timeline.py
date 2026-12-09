"""Cheap, bounded capture-time checks; no decoding or extra platform requests.

TS checks use audio PTS/video DTS (never reordered video PTS). FFmpeg warnings
cover timestamps already clamped by the muxer. Neither is a completeness proof.
"""
from collections import deque
from pathlib import Path
import re

from .recording_runtime import output_files


class CaptureTimelineGuard:
    MAX_MEDIA_BYTES = 2 * 1024 * 1024
    MAX_LOG_BYTES = 64 * 1024
    WRAP = 1 << 33
    WARNING = re.compile(r'non[- ]monoton(?:ous|ic).*dts|timestamp discontinuity|'
                         r'dts .* out of order', re.I)

    def __init__(self):
        self.media_path = None
        self.media_offset = 0
        self.log_offset = 0
        self.log_pending = b''
        self.clocks = {}
        self.jumps = deque(maxlen=32)
        self.compressed_audio = deque(maxlen=32)
        self.warnings = deque(maxlen=32)

    @staticmethod
    def _timestamp(data):
        if len(data) != 5 or not all(data[i] & 1 for i in (0, 2, 4)):
            return None
        return ((data[0] >> 1 & 7) << 30 | data[1] << 22 |
                (data[2] >> 1) << 15 | data[3] << 7 | data[4] >> 1)

    def _scan_ts(self, data, now):
        # Reads begin on a 188-byte boundary; incomplete trailing packets stay
        # unread until the next poll. Scrambled/corrupt packets are not evidence.
        for pos in range(0, len(data) - 187, 188):
            packet = data[pos:pos + 188]
            if packet[0] != 0x47 or packet[1] & 0x80 or packet[3] & 0xc0:
                continue
            if not packet[1] & 0x40 or not packet[3] & 0x10:
                continue
            offset = 4 + (1 + packet[4] if packet[3] & 0x20 else 0)
            pes = packet[offset:]
            if len(pes) < 14 or pes[:3] != b'\x00\x00\x01':
                continue
            stream = pes[3]
            flags = pes[7] >> 6
            audio = 0xc0 <= stream <= 0xdf
            video = 0xe0 <= stream <= 0xef
            if flags == 3 and len(pes) >= 19 and (audio or video):
                stamp = self._timestamp(pes[14:19])
            elif flags == 2 and audio:
                stamp = self._timestamp(pes[9:14])
            else:
                continue
            if stamp is None:
                continue
            pid = (packet[1] & 0x1f) << 8 | packet[2]
            previous = self.clocks.get(pid)
            self.clocks[pid] = stamp
            if previous is not None:
                delta = (stamp - previous + self.WRAP // 2) % self.WRAP - self.WRAP // 2
                if delta < -90000:  # >1s backwards; tolerate small jitter/wrap.
                    self.jumps.append(now)
                # Oct-31 source: muxer clamped backwards DTS into tiny positive
                # increments. AAC PES packets cannot legitimately represent
                # <1ms of audio (one AAC frame is normally ~21ms or longer).
                if audio and 0 <= delta < 90:
                    self.compressed_audio.append(now)

    def poll(self, output_pattern, log_path, now):
        try:
            files = output_files(output_pattern) if str(output_pattern).lower().endswith('.ts') else []
            if files:
                path = files[-1]
                size = path.stat().st_size
                if path != self.media_path or size < self.media_offset:
                    self.media_path, self.media_offset = path, 0
                    self.clocks.clear()
                    self.jumps.clear()  # Normal segment timestamp reset.
                    self.compressed_audio.clear()
                start = self.media_offset
                if size - start > self.MAX_MEDIA_BYTES:
                    start = ((size - self.MAX_MEDIA_BYTES + 187) // 188) * 188
                    self.clocks.clear()  # Never compare across skipped bytes.
                with path.open('rb') as handle:
                    handle.seek(start)
                    data = handle.read(min(size - start, self.MAX_MEDIA_BYTES) // 188 * 188)
                self.media_offset = start + len(data)
                self._scan_ts(data, now)
        except OSError:
            pass  # A temporarily locked file must not kill or stop capture.
        try:
            with Path(log_path).open('rb') as handle:
                handle.seek(0, 2)
                size = handle.tell()
                if size < self.log_offset:
                    self.log_offset, self.log_pending = 0, b''
                start = max(self.log_offset, size - self.MAX_LOG_BYTES)
                if start != self.log_offset:
                    self.log_pending = b''
                handle.seek(start)
                data = handle.read(self.MAX_LOG_BYTES)
                self.log_offset = start + len(data)
            lines = (self.log_pending + data).split(b'\n')
            self.log_pending = lines.pop()[-4096:]
            for line in lines:
                if self.WARNING.search(line.decode('utf-8', errors='replace')):
                    self.warnings.append(now)
        except OSError:
            pass
        for events in (self.jumps, self.compressed_audio, self.warnings):
            while events and now - events[0] > 30:
                events.popleft()
        if len(self.jumps) >= 3:
            return '30秒内至少3次媒体时间戳倒退超过1秒'
        if len(self.compressed_audio) >= 32:
            return '30秒内至少32次音频PES时间戳增量不足1毫秒'
        if len(self.warnings) >= 8:
            return '30秒内至少8条FFmpeg时间戳异常警告'
        return ''
