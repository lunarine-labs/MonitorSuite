import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

_stdout, _stderr = sys.stdout, sys.stderr
import dlr_game_gate as gate
sys.stdout, sys.stderr = _stdout, _stderr


class GameGateFfmpegScopeTests(unittest.TestCase):
    def test_network_input_is_live_recording(self):
        self.assertTrue(gate._is_live_input_command([
            "ffmpeg", "-i", "https://pull.example/live.flv", "record_%03d.ts",
        ]))

    def test_local_input_is_packaging_and_must_survive(self):
        self.assertFalse(gate._is_live_input_command([
            "ffmpeg", "-i", "E:/录制/segment_000.ts", "E:/录制/segment_000.mp4",
        ]))


if __name__ == "__main__":
    unittest.main()
