import http.server
import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from shared.live_capture import LiveTrace, history_segments, watch_muxed_media, with_hls_history


class HistoryTests(unittest.TestCase):
    def test_configuration_and_input_scope(self):
        for value in (None, True, -6, 3, 13, 'invalid'):
            self.assertEqual(history_segments(value), 0)
        command = ['ffmpeg', '-headers', 'example', '-i', 'https://cdn.invalid/live.flv', 'file.flv']
        self.assertEqual(with_hls_history(command, 6), command)
        command[4] = 'https://cdn.invalid/live.m3u8?signature=fixture'
        extended = with_hls_history(command, 6)
        self.assertEqual(extended[3:5], ['-live_start_index', '-6'])
        self.assertNotIn('-live_start_index', command)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
    def test_follow_live_edge_once_after_backfill(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10',
                            '-t', '12', '-c:v', 'libx264', '-preset', 'ultrafast', '-g', '10',
                            '-sc_threshold', '0', '-f', 'hls', '-hls_time', '1', '-hls_list_size', '0',
                            str(root / 'p.m3u8')], check=True, timeout=15)
            segments = {f'/{item.name}': item.read_bytes() for item in root.glob('p*.ts')}
            requested = []
            manifest_reads = 0

            class Handler(http.server.BaseHTTPRequestHandler):
                def log_message(self, *_):
                    pass

                def do_GET(self):
                    nonlocal manifest_reads
                    if self.path == '/p.m3u8':
                        manifest_reads += 1
                        end = manifest_reads > 1
                        body = '#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:1\n#EXT-X-MEDIA-SEQUENCE:3\n'
                        body += ''.join(f'#EXTINF:1.0,\np{i}.ts\n' for i in range(3, 12 if end else 9))
                        if end:
                            body += '#EXT-X-ENDLIST\n'
                        payload = body.encode()
                    elif self.path in segments:
                        requested.append(self.path)
                        payload = segments[self.path]
                    else:
                        self.send_error(404)
                        return
                    self.send_response(200)
                    self.send_header('Content-Length', str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)

            server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                for history, first, duration in ((0, 6, '6.000000'), (6, 3, '9.000000')):
                    with self.subTest(history=history):
                        manifest_reads = 0
                        requested.clear()
                        target = root / f'out{history}.flv'
                        command = ['ffmpeg', '-v', 'error', '-progress', 'pipe:1',
                                   '-i', f'http://127.0.0.1:{server.server_port}/p.m3u8',
                                   '-c', 'copy', str(target)]
                        trace_file = root / f'trace{history}.jsonl'
                        trace = LiveTrace(trace_file, 'fixture')
                        with subprocess.Popen(with_hls_history(command, history), stdout=subprocess.PIPE) as proc:
                            progress = watch_muxed_media(proc.stdout, trace, 'test', 'one')
                            self.assertEqual(proc.wait(timeout=12), 0)
                            progress.join(timeout=2)
                        result = subprocess.check_output(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                                          '-of', 'csv=p=0', str(target)], text=True, timeout=10)
                        self.assertEqual(result.strip(), duration)
                        self.assertEqual(requested, [f'/p{i}.ts' for i in range(first, 12)])
                        subprocess.run(['ffmpeg', '-v', 'error', '-xerror', '-i', str(target), '-f', 'null', '-'],
                                       check=True, timeout=10)
                        rows = [json.loads(line) for line in trace_file.read_text(encoding='utf-8').splitlines()]
                        self.assertEqual([row['stage'] for row in rows], ['first_media_muxed'])
                        for handler in trace.logger.handlers:
                            handler.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=2)
