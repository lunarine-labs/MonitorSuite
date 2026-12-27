"""Check the real writer and fallback with a local, never-public media source."""
import http.server
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

import bili_live_monitor as monitor


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
class HistoryPilotTests(unittest.TestCase):
    def test_expired_and_hanging_playlists_recover_via_the_normal_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'source.flv'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                            'testsrc2=size=160x90:rate=10', '-t', '3', '-c:v', 'libx264',
                            '-preset', 'ultrafast', str(source)], check=True, timeout=15)
            finish = threading.Event()

            class Handler(http.server.BaseHTTPRequestHandler):
                def log_message(self, *_):
                    pass

                def do_GET(self):
                    if self.path == '/gone.m3u8':
                        self.send_error(404)
                        return
                    if self.path == '/stall.m3u8':
                        self.send_response(200)
                        self.send_header('Content-Length', '32768')
                        self.end_headers()
                        finish.wait(25)
                        return
                    body = source.read_bytes()
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            url = f'http://127.0.0.1:{server.server_port}'
            try:
                recorder = monitor.FullRecorder(enabled=False, record_dir=str(root / 'plain'))
                recorder._enabled = True
                recorder._enqueue_package = lambda _: None
                try:
                    self.assertFalse(recorder.start(123, url + '/gone.m3u8'))
                    self.assertNotIn(123, recorder._recs)
                    part = recorder._sessions[123]['segments'][0]
                    self.assertTrue(part['ended_at'])
                    self.assertEqual(part['integrity']['byte_size'], 0)
                    self.assertEqual(part['ffmpeg_error_kind'], 'http_404')
                    self.assertTrue(recorder.start(123, url + '/source.flv'))
                    self.assertIn(123, recorder._recs)
                    recorder._recs[123]['proc'].wait(timeout=8)
                    self.assertFalse(recorder.is_healthy(123))
                    self.assertNotIn(123, recorder._recs)
                    self.assertGreater(recorder._sessions[123]['segments'][1]['media_us'], 0)
                finally:
                    recorder.stop(123)
                for endpoint, limit in (('/gone.m3u8', 8), ('/stall.m3u8', 22)):
                    with self.subTest(endpoint=endpoint):
                        recorder = monitor.FullRecorder(enabled=False, record_dir=str(root / endpoint[1:-5]))
                        recorder._enabled = True
                        recorder._enqueue_package = lambda _: None
                        try:
                            began = time.monotonic()
                            self.assertTrue(recorder.start(123, url + endpoint, history=6,
                                                           fallback_fetch_url_fn=lambda _: url + '/source.flv'))
                            self.assertLess(time.monotonic() - began, limit)
                            output = recorder._recs[123]
                            self.assertEqual(output['proc'].wait(timeout=8), 0)
                            result = recorder._probe_file(output['path'])
                            self.assertTrue(result['has_video'])
                            self.assertGreater(result['duration_sec'], 2)
                        finally:
                            recorder.stop(123)
            finally:
                finish.set()
                server.shutdown()
                server.server_close()
                worker.join(timeout=2)
