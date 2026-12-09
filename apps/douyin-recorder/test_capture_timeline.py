import tempfile
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from src.capture_timeline import CaptureTimelineGuard


def packet(seconds, stream=0xc0, dts=None):
    def stamp(value, prefix):
        value = round(value * 90000) % (1 << 33)
        return bytes([prefix | ((value >> 30 & 7) << 1) | 1,
                      value >> 22 & 255, ((value >> 15 & 127) << 1) | 1,
                      value >> 7 & 255, ((value & 127) << 1) | 1])
    payload = (b'\x00\x00\x01' + bytes([stream]) + b'\x00\x00\x80' +
               bytes([0xc0 if dts is not None else 0x80, 10 if dts is not None else 5]) +
               stamp(seconds, 0x30 if dts is not None else 0x20))
    if dts is not None:
        payload += stamp(dts, 0x10)
    return (b'\x47\x41\x00\x10' + payload).ljust(188, b'\xff')


class TimelineTests(unittest.TestCase):
    def test_repeated_backwards_audio_triggers_but_jitter_does_not(self):
        guard = CaptureTimelineGuard()
        guard._scan_ts(b''.join(packet(t) for t in [10, 9.9, 11, 12]), 0)
        self.assertFalse(guard.jumps)
        guard._scan_ts(b''.join(packet(t) for t in [10, 12, 10, 12, 10]), 5)
        self.assertEqual(len(guard.jumps), 3)
        self.assertIn('倒退', guard.poll('missing.ts', 'missing.log', 5))
        self.assertFalse(guard.poll('missing.ts', 'missing.log', 36))

    def test_wrap_and_reordered_video_pts_are_not_failures(self):
        guard = CaptureTimelineGuard()
        wrap = (1 << 33) / 90000
        guard._scan_ts(packet(wrap - 1) + packet(1), 0)
        self.assertFalse(guard.jumps)
        guard = CaptureTimelineGuard()
        for t in [10, 8, 12, 9, 15, 11]:
            guard._scan_ts(packet(t, 0xe0), 1)
        self.assertFalse(guard.jumps)
        guard._scan_ts(b''.join(packet(20, 0xe0, t) for t in [10, 8, 10, 8, 10, 8]), 2)
        self.assertEqual(len(guard.jumps), 3)

    def test_incremental_reads_no_recount_and_segment_reset(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            first, second = root / 'cap_000.ts', root / 'cap_001.ts'
            pattern = root / 'cap_%03d.ts'
            first.write_bytes(packet(10) + packet(8))
            guard = CaptureTimelineGuard()
            self.assertFalse(guard.poll(pattern, root / 'absent.log', 0))
            self.assertFalse(guard.poll(pattern, root / 'absent.log', 5))
            self.assertEqual(len(guard.jumps), 1)
            second.write_bytes(packet(0) + packet(1))
            self.assertFalse(guard.poll(pattern, root / 'absent.log', 10))
            self.assertFalse(guard.jumps)

    def test_warning_threshold_does_not_recount_old_lines(self):
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / 'capture.log'
            warning = 'Non-monotonous DTS in output stream 0:1; previous: 10, current: 1\n'
            log.write_text(warning * 7)
            guard = CaptureTimelineGuard()
            self.assertFalse(guard.poll('none.m4a', log, 0))
            self.assertFalse(guard.poll('none.m4a', log, 5))
            with log.open('a') as handle:
                handle.write(warning)
            self.assertIn('FFmpeg', guard.poll('none.m4a', log, 10))
            self.assertFalse(guard.poll('none.m4a', log, 41))

    def test_partial_packet_and_large_skipped_region(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'cap.ts'
            guard = CaptureTimelineGuard()
            path.write_bytes(packet(100) + packet(101)[:30])
            guard.poll(path, 'missing', 0)
            self.assertEqual(guard.media_offset, 188)
            with path.open('ab') as handle:
                handle.write(packet(101)[30:])
            guard.poll(path, 'missing', 5)
            self.assertEqual(guard.media_offset, 376)
            with path.open('ab') as handle:
                handle.write(b''.join(packet(1 + n * .021333) for n in range(12000)))
            self.assertFalse(guard.poll(path, 'missing', 10))
            self.assertFalse(guard.jumps)

    def test_muxer_clamped_audio_clock_is_detected(self):
        guard = CaptureTimelineGuard()
        guard._scan_ts(b''.join(packet(10 + n * .021333) for n in range(100)), 0)
        self.assertFalse(guard.poll('missing', 'missing', 0))
        guard._scan_ts(b''.join(packet(20 + n / 90000) for n in range(40)), 5)
        self.assertIn('不足1毫秒', guard.poll('missing', 'missing', 5))


if __name__ == '__main__':
    unittest.main()
