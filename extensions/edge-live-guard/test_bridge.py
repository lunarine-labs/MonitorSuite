import importlib.util
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "apps" / "bili-live"))
import bili_live_monitor as blm


class BridgeTests(unittest.TestCase):
    def test_native_protocol_and_detector(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, APPDATA=tmp)
            # Exercise the same Windows launcher used by Edge.
            process = subprocess.Popen(
                [os.environ["COMSPEC"], "/d", "/c", str(HERE / "native-host.cmd")],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                env=env, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            detector = blm.LiveRoomOpenDetector()
            root = Path(tmp) / "monitorsuite_community_bili_live"
            def send(rooms):
                payload = json.dumps({"instance": "11111111-1111-1111-1111-111111111111", "rooms": rooms}).encode()
                process.stdin.write(struct.pack("<I", len(payload)) + payload)
                process.stdin.flush()
                size = struct.unpack("<I", process.stdout.read(4))[0]
                self.assertEqual(json.loads(process.stdout.read(size)), {"ok": True})
            try:
                with patch.object(blm, "DATA_DIR", str(root)), patch.object(detector, "_is_open_in_chromium_sessions", return_value=False), patch.object(detector, "_is_open_by_window_title", return_value=False):
                    send(["123456"])
                    self.assertTrue(detector.is_live_room_open(123456, None))
                    self.assertFalse(detector.is_live_room_open(999, None))
                    send([])
                    self.assertFalse(detector.is_live_room_open(123456, None))
                    send(["123456"])
                    snapshot = next((root / "edge_tabs").glob("*.json"))
                    snapshot.write_text(json.dumps({"updated_at": time.time() - 60, "rooms": ["123456"]}))
                    self.assertFalse(detector.is_live_room_open(123456, None))
                process.stdin.close()
                self.assertEqual(process.wait(timeout=5), 0)
                self.assertFalse(list((root / "edge_tabs").glob("*.json")))
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
                process.stdout.close()
                process.stderr.close()

    def test_rejects_non_room_payload(self):
        spec = importlib.util.spec_from_file_location("bridge", HERE / "native_host.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with self.assertRaises(ValueError):
            module.snapshot({"instance": "11111111-1111-1111-1111-111111111111", "rooms": ["https://example.com"]})


if __name__ == "__main__":
    unittest.main()
