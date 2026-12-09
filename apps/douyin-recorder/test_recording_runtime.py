import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from src.recording_runtime import (
    RoomEventStore,
    atomic_write_json,
    build_audio_ffmpeg_output_args,
    classify_recording_outcome,
    game_capture_paused,
    resolve_audio_only_save_type,
    should_terminate_room_worker,
    validate_media,
)


class AtomicJsonWriterTests(unittest.TestCase):
    def test_permission_retry_preserves_a_valid_update(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "health.json"
            replace = os.replace
            failures = iter((PermissionError(), None))

            def briefly_locked(source, destination):
                error = next(failures)
                if error:
                    raise error
                return replace(source, destination)

            with mock.patch("src.recording_runtime.os.replace", side_effect=briefly_locked):
                atomic_write_json(target, {"alive": True})
            self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"alive": True})

    def test_game_pause_expires_without_touching_manual_config(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "pause.json"
            atomic_write_json(marker, {"expires_at": 120})
            self.assertTrue(game_capture_paused(marker, now=119))
            self.assertFalse(game_capture_paused(marker, now=120))

    def test_concurrent_writes_leave_valid_json_and_no_temp_files(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "health.json"
            lock = threading.Lock()
            failures = []

            def writer(worker):
                try:
                    for sequence in range(30):
                        atomic_write_json(
                            target,
                            {"worker": worker, "sequence": sequence},
                            lock,
                        )
                except Exception as exc:  # pragma: no cover - assertion reports the exception
                    failures.append(exc)

            threads = [threading.Thread(target=writer, args=(worker,)) for worker in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

            self.assertEqual(failures, [])
            payload = json.loads(target.read_text(encoding="utf-8"))
            self.assertIn(payload["worker"], range(8))
            self.assertIn(payload["sequence"], range(30))
            self.assertEqual(list(Path(directory).glob("*.tmp")), [])


class RoomEventStoreTests(unittest.TestCase):
    def test_partial_journal_append_recovers_after_restart(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state, journal = root / "rooms.json", root / "events.jsonl"
            store = RoomEventStore(state, journal)
            with patch.object(store, "_finish_event", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    store.update("room", active=True)
            journal.write_bytes(b'{"title":"\xe6')
            restarted = RoomEventStore(state, journal)
            restarted.update("room", active=False)
            rows = journal.read_bytes().splitlines()
            self.assertEqual([json.loads(line)["type"] for line in rows[1:]], ["live_start", "live_end"])

    def test_quality_telemetry_contract_is_persisted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = RoomEventStore(root / "rooms.json", root / "events.jsonl")

            store.update(
                "https://live.douyin.com/123",
                "测试主播",
                active=True,
                recording=True,
                requested_quality="原画",
                selected_quality="uhd",
                available_qualities=["origin", "uhd", "hd"],
            )

            payload = json.loads((root / "rooms.json").read_text(encoding="utf-8"))
            room = next(iter(payload["rooms"].values()))
            self.assertTrue(room["recording"])
            self.assertEqual(room["requested_quality"], "原画")
            self.assertEqual(room["selected_quality"], "uhd")
            self.assertEqual(room["available_qualities"], ["origin", "uhd", "hd"])

    def test_quality_telemetry_survives_later_state_only_update(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = RoomEventStore(root / "rooms.json", root / "events.jsonl")
            url = "https://live.douyin.com/123"
            store.update(
                url,
                "测试主播",
                active=True,
                requested_quality="原画",
                selected_quality="origin",
                available_qualities=("origin", "hd"),
            )
            store.update(url, "测试主播", recording=True)

            room = next(iter(store.rooms.values()))
            self.assertEqual(room["requested_quality"], "原画")
            self.assertEqual(room["selected_quality"], "origin")
            self.assertEqual(room["available_qualities"], ["origin", "hd"])

    def test_active_recording_recovery_metadata_survives_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_path = root / "rooms.json"
            events_path = root / "events.jsonl"
            url = "https://live.douyin.com/123"
            store = RoomEventStore(state_path, events_path)
            store.update(
                url,
                "测试主播",
                active=True,
                recording=True,
                recording_output_pattern="E:/录制/测试_%03d.ts",
                recording_save_type="TS",
                recording_live_title="今晚直播",
                recording_cover_base="E:/录制/cover",
                recording_started_at="2026-08-25T12:00:00+08:00",
                recording_package_requested=True,
                recording_delete_origin=True,
            )

            restored = next(iter(RoomEventStore(state_path, events_path).snapshot().values()))
            self.assertTrue(restored["recording"])
            self.assertEqual(restored["recording_output_pattern"], "E:/录制/测试_%03d.ts")
            self.assertEqual(restored["recording_save_type"], "TS")
            self.assertTrue(restored["recording_package_requested"])
            self.assertTrue(restored["recording_delete_origin"])


class MediaValidationTests(unittest.TestCase):
    def test_valid_stalled_media_is_finalized_instead_of_discarded(self):
        self.assertEqual(classify_recording_outcome(True, True), "stalled_valid")
        self.assertEqual(classify_recording_outcome(True, False), "valid")
        self.assertEqual(classify_recording_outcome(False, True), "invalid")

    def test_disk_pause_keeps_room_worker_but_comment_ends_it(self):
        self.assertFalse(should_terminate_room_worker(commented=False, recording_paused=True))
        self.assertTrue(should_terminate_room_worker(commented=True, recording_paused=False))

    def test_audio_only_stream_falls_back_to_m4a_unless_already_audio(self):
        self.assertEqual(resolve_audio_only_save_type("TS"), "M4A音频")
        self.assertEqual(resolve_audio_only_save_type("MP4"), "M4A音频")
        self.assertEqual(resolve_audio_only_save_type("MP3音频"), "MP3音频")
        self.assertEqual(resolve_audio_only_save_type("M4A"), "M4A")

    def test_segmented_m4a_uses_real_mp4_container(self):
        args = build_audio_ffmpeg_output_args(
            "M4A音频",
            split_by_time=True,
            split_time="7200",
            output_path="E:/录制/语音_%03d.m4a",
        )

        self.assertEqual(args[args.index("-segment_format") + 1], "mp4")
        self.assertNotIn("mpegts", args)
        self.assertEqual(args[-1], "E:/录制/语音_%03d.m4a")

    def test_non_segmented_audio_keeps_existing_container_behaviour(self):
        m4a_args = build_audio_ffmpeg_output_args(
            "M4A音频",
            split_by_time=False,
            split_time="7200",
            output_path="voice.m4a",
        )
        mp3_args = build_audio_ffmpeg_output_args(
            "MP3音频",
            split_by_time=False,
            split_time="7200",
            output_path="voice.mp3",
        )

        self.assertIn("+empty_moov+default_base_moof", m4a_args)
        self.assertIn("-frag_duration", m4a_args)
        self.assertNotIn("-segment_format", m4a_args)
        self.assertEqual(mp3_args[mp3_args.index("-c:a") + 1], "libmp3lame")
        self.assertNotIn("+faststart", mp3_args)

    def test_segmented_recording_validates_every_segment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index in range(3):
                (root / f"live_{index:03d}.ts").write_bytes(b"media")

            with mock.patch("shared.media_validation.validate_media_file",
                            return_value=(True, 'ok')) as run:
                ok, detail = validate_media(root / "live_%03d.ts")

            self.assertTrue(ok)
            self.assertEqual(detail, "已验收 3 个分段")
            self.assertEqual(run.call_count, 3)

    def test_segmented_recording_rejects_corrupt_middle_segment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index in range(3):
                (root / f"live_{index:03d}.ts").write_bytes(b"media")

            with mock.patch("shared.media_validation.validate_media_file",
                            side_effect=[(True, 'ok'), (False, 'live_001.ts: 无法读取')]):
                ok, detail = validate_media(root / "live_%03d.ts")

            self.assertFalse(ok)
            self.assertIn("live_001.ts", detail)
            self.assertIn("无法读取", detail)


if __name__ == "__main__":
    unittest.main()
