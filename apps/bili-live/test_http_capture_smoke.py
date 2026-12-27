"""Real FFmpeg, only loopback synthetic inputs and a temporary recording folder."""
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import bili_live_monitor as bl
from test_bili_live_monitor import make_monitor


class HttpCaptureSmoke(unittest.TestCase):
    def setUp(self):
        media_dir = Path(sys.executable).parent / "media"
        self.enterContext(patch.dict(os.environ, {
            "PATH": str(media_dir) + os.pathsep + os.environ.get("PATH", ""),
            "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1",
        }))
        if not all(shutil.which(name) for name in ("ffmpeg", "ffprobe")):
            self.skipTest("FFmpeg and ffprobe required")
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.release = threading.Event()
        self.sent = threading.Event()
        self.calls = []
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                owner.calls.append((self.path, time.monotonic()))
                if self.path == "/fail.flv":
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "video/x-flv")
                self.end_headers()
                if self.path == "/stall.flv":
                    owner.release.wait(45)
                    return
                try:
                    for i in range(0, len(owner.media), 65536):
                        self.wfile.write(owner.media[i:i + 65536])
                        self.wfile.flush()
                        if owner.release.wait(.13):
                            return
                    owner.sent.set()
                    owner.release.wait(25)
                except OSError:
                    pass  # Capture closed its socket on stop.

        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        self.base = "http://127.0.0.1:%d" % server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.shutdown)
        self.rec = bl.FullRecorder(enabled=True, record_dir=str(self.directory))
        self.assertTrue(self.rec.available)
        self.enqueue = self.enterContext(patch.object(self.rec, "_enqueue_package"))
        self.addCleanup(self.rec.stop_all)
        self.addCleanup(self.release.set)

    def ffmpeg(self, *args):
        result = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", *args],
                                capture_output=True, timeout=60, check=True,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertFalse(result.stderr, result.stderr[:250])

    def make_media(self):
        sample = self.directory / "input.flv"
        self.ffmpeg("-f", "lavfi", "-i", "testsrc2=size=384x216:rate=25",
                    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "22", "-threads", "2",
                    "-c:v", "libx264", "-preset", "ultrafast", "-g", "25", "-c:a", "aac", str(sample))
        self.media = sample.read_bytes()

    def verify_package(self, status, expected_segments):
        # Synchronous finalizer for this test. Exercise the same MP4 muxer,
        # QA and atomic manifest update as the production package worker.
        self.enqueue.assert_called_once()
        session = self.enqueue.call_args.args[0]
        with patch("shared.recording_packager.shutil.disk_usage",
                   return_value=Mock(free=20 * 1024 ** 3)):
            self.rec._package_session(session)
        saved = json.loads(self.rec._manifest_path(session["session_id"]).read_text(encoding="utf-8"))
        package = saved["package"]
        self.assertEqual(package["status"], status, package)
        self.assertEqual(package["segment_count"], expected_segments)
        product = Path(package["output_path"])
        self.assertIn("完整" if status == "completed" else "部分录像", product.name)
        self.assertGreater(product.stat().st_size, 65536)
        self.ffmpeg("-xerror", "-err_detect", "explode", "-threads", "2", "-i", str(product),
                    "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-")
        return saved

    def test_stream_end_and_reconnect_produce_distinct_verified_packages(self):
        self.make_media()
        self.assertTrue(self.rec.start(123, stream_url=self.base + "/good.flv"))
        self.assertEqual(self.rec.capture_flags(123), (True, False))
        self.rec.stop(123)
        complete = self.verify_package("completed", 1)
        self.assertTrue(Path(complete["segments"][0]["path"]).is_file())
        self.enqueue.reset_mock()
        self.assertTrue(self.rec.start(123, stream_url=self.base + "/good.flv"))
        owner = self.rec._recs[123]["proc"]
        self.rec._stop_capture_proc(owner)
        self.assertIsNotNone(owner.poll())
        self.assertFalse(self.rec.is_healthy(123))
        self.assertTrue(self.rec.start(123, stream_url=self.base + "/good.flv"))
        self.rec.stop(123)
        interrupted = self.verify_package("partial", 2)
        self.assertIn("断流后已续录", interrupted["package"]["error"])
        self.assertTrue(all(Path(p["path"]).is_file() for p in interrupted["segments"]))
        self.assertNotEqual(complete["session_id"], interrupted["session_id"])

    def test_404_retries_before_next_poll_and_keeps_one_playable_writer(self):
        self.make_media()
        monitor, state, heartbeat = make_monitor(room_id=123)
        for name in (state, heartbeat):
            self.addCleanup(Path(name).unlink, missing_ok=True)
        monitor._full_recorder = self.rec
        monitor._running = True
        monitor._record_rooms = {123}
        monitor._confirmed_capture_rooms.add(123)
        monitor._checker = Mock()
        monitor._live_alerts = Mock()
        monitor._notifier = Mock()
        monitor._checker.resolve_streamer_name.return_value = "fixture"
        monitor._checker.extract_stream_url.side_effect = [self.base + "/fail.flv", self.base + "/good.flv"]
        monitor._capture_pool = self.enterContext(ThreadPoolExecutor(max_workers=2))
        monitor._service_captures()
        monitor._capture_starts[123].result(timeout=25)
        self.assertFalse(self.rec.is_running(123))
        segment = self.rec._sessions[123]["segments"][0]
        self.assertTrue(segment["ended_at"])
        self.assertEqual(segment.get("ffmpeg_error_kind"), "http_404")
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            monitor._service_captures()
            if self.rec.is_running(123) and not monitor._capture_pending(123):
                break
            time.sleep(.2)
        self.assertTrue(self.rec.is_running(123))
        self.assertFalse(monitor._capture_pending(123))
        writer = self.rec._recs[123]
        self.assertGreater(writer["progress"].get("media_us", 0), 0)
        for _ in range(10):
            monitor._service_captures()
            self.assertIs(self.rec._recs[123], writer)
        self.assertEqual(monitor._checker.extract_stream_url.call_count, 2)
        self.assertEqual([path for path, _ in self.calls], ["/fail.flv", "/good.flv"])
        monitor._stop_full_record(123)
        monitor._service_captures()
        self.assertFalse(self.rec._recs)
        files = list(self.directory.glob("123_*.flv"))
        self.assertEqual(len(files), 1)
        self.assertGreater(files[0].stat().st_size, 65536)
        self.ffmpeg("-xerror", "-err_detect", "explode", "-threads", "2", "-i", str(files[0]), "-f", "null", "-")

        saved = self.verify_package("partial", 1)
        self.assertEqual(len(saved["package"]["missing_segments"]), 1)
        self.assertEqual(saved["segments"][0]["ffmpeg_error_kind"], "http_404")
        self.assertGreater(saved["segments"][1]["last_media_ts"], 0)

    def test_stalled_http_tail_keeps_decodable_packets_after_forced_exit(self):
        self.make_media()
        self.assertTrue(self.rec.start(123, stream_url=self.base + "/hold.flv"))
        self.assertTrue(self.sent.wait(20))
        rec = self.rec._recs[123]
        # The server holds the connection open without sending any more media.
        # Wait for the writer to drain before simulating a forced process exit.
        path = Path(rec["path"])
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            size = path.stat().st_size
            time.sleep(.5)
            if size > 65536 and path.stat().st_size == size:
                break
        else:
            self.fail("FFmpeg did not reach the stalled tail")
        proc = rec["proc"]
        self.assertIsNone(proc.poll())
        self.rec._kill_proc(proc)
        self.assertNotIn(proc.poll(), (None, 0))
        self.rec.stop(123)
        self.ffmpeg("-xerror", "-err_detect", "explode", "-threads", "2", "-i", str(path),
                    "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-")
        saved = self.verify_package("partial", 1)
        self.assertIn("结尾可能缺失", saved["package"]["error"])
        self.assertTrue(path.is_file())

    def test_no_media_never_reports_recording_and_releases_the_slot(self):
        self.assertFalse(self.rec.start(123, stream_url=self.base + "/stall.flv"))
        self.assertFalse(self.rec.is_running(123))
        self.assertTrue(self.rec._sessions[123]["segments"][0]["ended_at"])
        self.assertTrue(self.calls)
        self.rec.stop(123)
        self.assertNotIn(123, self.rec._sessions)


if __name__ == "__main__":
    unittest.main()
