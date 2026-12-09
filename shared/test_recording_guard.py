from __future__ import annotations

import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("check-recording-idle.ps1")


class RecordingGuardTests(unittest.TestCase):
    def run_guard(self, douyin: dict | None, bili: dict | None, scope: str = "all") -> tuple[int, dict]:
        with tempfile.TemporaryDirectory(prefix="recording-guard-") as directory:
            root = Path(directory)
            douyin_path = root / "douyin.json"
            bili_path = root / "bili.json"
            if douyin is not None:
                douyin_path.write_text(json.dumps({"last_heartbeat_ts": time.time(), **douyin}), encoding="utf-8")
            if bili is not None:
                bili_path.write_text(json.dumps({"last_check_ts": time.time(), **bili}), encoding="utf-8")
            result = subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(SCRIPT),
                    "-Scope",
                    scope,
                    "-DouyinHealthPath",
                    str(douyin_path),
                    "-BiliHeartbeatPath",
                    str(bili_path),
                    "-Json",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8-sig",
                timeout=10,
                check=False,
            )
            return result.returncode, json.loads(result.stdout)

    def test_idle_state_allows_normal_control(self) -> None:
        code, state = self.run_guard(
            {"recording_count": 0, "room_states": {}},
            {"room_states": {"123456": {"active": False}}},
        )
        self.assertEqual(code, 0)
        self.assertFalse(state["active"])

    def test_douyin_recording_blocks_normal_control(self) -> None:
        code, state = self.run_guard(
            {
                "recording_count": 1,
                "room_states": {
                    "room-key": {"recording": True, "anchor_name": "测试主播"},
                },
            },
            {"room_states": {}},
            "douyin_live",
        )
        self.assertEqual(code, 3)
        self.assertTrue(state["active"])
        self.assertEqual(state["recordings"][0]["service"], "douyin_live")

    def test_bili_rate_limit_does_not_release_running_or_starting_capture(self) -> None:
        for field in ('recording', 'capture_start_pending'):
            room = {'active': False, 'status': 'RATE_LIMITED', field: True}
            code, state = self.run_guard({}, {'room_states': {'123': room}}, 'bili_live')
            self.assertEqual(code, 3)
            self.assertTrue(state['active'])

    def test_bili_active_room_blocks_normal_control(self) -> None:
        code, state = self.run_guard(
            {"recording_count": 0, "room_states": {}},
            {"room_states": {"123456": {"active": True}}},
            "bili_live",
        )
        self.assertEqual(code, 3)
        self.assertTrue(state["active"])
        self.assertEqual(state["recordings"][0]["id"], "123456")

    def test_missing_and_stale_status_are_not_idle(self) -> None:
        for state in (None, {"last_heartbeat_ts": 1, "recording_count": 0, "room_states": {}}):
            code, result = self.run_guard(state, None, "douyin_live")
            self.assertEqual(code, 4)
            self.assertTrue(result['unknown'])


if __name__ == "__main__":
    unittest.main()
