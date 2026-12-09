"""Explicit local FFmpeg smoke: synthetic media only, no live rooms or messages."""
import os
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[2])]
from test_recording_lifecycle import main_function
from src.recording_runtime import build_audio_ffmpeg_output_args, output_files, validate_media
from src.recording_sessions import RecordingSessions
from shared.recording_packager import merge_mp4_segments, resolve_cover, segment_files


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
class MediaSmokeTests(unittest.TestCase):
    def test_background_prepares_closed_parts_and_bad_middle_publishes_good_runs(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            pattern = str(root / 'capture_%03d.ts')
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                            'testsrc2=size=160x96:rate=10', '-t', '5', '-c:v', 'libx264',
                            '-threads', '1', '-g', '10', '-f', 'segment', '-segment_time', '1',
                            '-reset_timestamps', '1', pattern], check=True, capture_output=True, timeout=30)
            raw = output_files(pattern)
            self.assertEqual(len(raw), 5)
            raw[1].write_bytes(b'intentionally broken middle segment')
            env = self.namespace()
            convert = main_function('converts_mp4', env)
            main_function('finalize_segmented_recording', env)
            finalize = main_function('finalize_recording_job', env)
            store = RecordingSessions(root / 'sessions')
            key = store.begin(pattern, 'TS', package_requested=True, delete_origin=True,
                              anchor_name='test', title='test')
            for _ in range(4):
                store.prepare_closed_segments(lambda source: convert(source, False))
            job = store.snapshot()[0]
            self.assertEqual(job['prepared_segments'][str(raw[0])]['status'], 'ready')
            self.assertEqual(job['prepared_segments'][str(raw[1])]['status'], 'failed')
            self.assertNotIn(str(raw[-1]), job['prepared_segments'])
            # Finalization must reuse the accepted first part, even after restart.
            real_convert = env['converts_mp4']
            def checked_convert(source, *args, **kwargs):
                self.assertNotEqual(source, str(raw[0]))
                return real_convert(source, *args, **kwargs)
            env['converts_mp4'] = checked_convert
            store.finish(key)
            store.run_pending(finalize)
            self.assertEqual(store.snapshot()[0]['status'], 'pending')
            self.assertTrue(all(path.exists() for path in raw))
            parts = list(root.glob('*缺段_可用片段*.mp4'))
            self.assertEqual(len(parts), 2)
            for path in parts:
                self.assertTrue(validate_media(path)[0], path)
            report = json.loads(next(root.glob('*缺段说明.json')).read_text(encoding='utf-8'))
            self.assertFalse(report['complete'])
            self.assertEqual(report['failed_segments'], [raw[1].name])
            self.assertFalse(list(root.glob('*本段已打包.mp4')))

    def test_real_ffmpeg_timestamp_fault_stops_capture_and_keeps_source(self):
        import datetime
        import psutil
        from src.recording_runtime import capture_transport_failed, classify_recording_outcome, total_output_size
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'clock_fault.ts'
            store = RecordingSessions(root / 'sessions')
            env = self.namespace()
            env.update(Any=object, runtime_dir=root / 'runtime', psutil=psutil,
                       datetime=datetime, recording_sessions=store, video_record_quality='原画',
                       converts_to_mp4=True, delete_origin_file=True, recording_time_list={}, recording=set(),
                       update_room_runtime=mock.Mock(), create_time_file=False, split_video_by_time=True,
                       capture_stop_requested=lambda *a: False, url_comments=[], exit_recording=False,
                       classify_recording_outcome=classify_recording_outcome, recently_finished=set(),
                       capture_transport_failed=capture_transport_failed, total_output_size=total_output_size,
                       mark_monitor_probe=mock.Mock())
            command = ['ffmpeg', '-y', '-loglevel', 'error', '-re', '-f', 'lavfi', '-i',
                       'testsrc2=size=160x96:rate=10', '-re', '-f', 'lavfi', '-i',
                       'sine=frequency=440:sample_rate=48000', '-t', '12',
                       '-af', 'asetpts=PTS-3/TB*gte(T\\,3)',
                       '-c:v', 'libx264', '-threads', '1', '-bf', '0', '-c:a', 'aac', str(source)]
            failure = mock.Mock()
            run = main_function('check_subprocess', env)
            run('1 clock-test', 'https://live.douyin.com/local-test', command, 'TS', on_failure=failure)
            job = store.snapshot()[0]
            self.assertEqual(job['stop_reason'], 'timestamp_error', job)
            self.assertEqual(job['status'], 'pending')
            self.assertTrue(job['retain_source'])
            self.assertGreater(source.stat().st_size, 0)
            self.assertTrue(validate_media(source, thorough=False)[0])
            self.assertIn('时间戳', failure.call_args.args[0])

    def test_variable_frame_timestamps_do_not_fail_null_muxer_qa(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / 'variable.mp4'
            subprocess.run([
                'ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                'testsrc2=size=160x96:rate=15:duration=5', '-vf',
                'settb=1/90000,setpts=PTS+3000*sin(N)', '-fps_mode', 'passthrough',
                '-enc_time_base:v', '1/90000', '-c:v', 'libx264', '-threads', '1',
                str(target),
            ], check=True, capture_output=True, timeout=30)
            ok, detail = validate_media(target)
            self.assertTrue(ok, detail)

    def test_mixed_codec_mp4_is_normalized_and_tail_decodes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            sources = []
            for codec in ('libx264', 'libx265'):
                target = root / (codec + '.mp4')
                args = ['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                        'testsrc2=size=160x96:rate=10:duration=2', '-c:v', codec, '-threads', '1']
                if codec == 'libx265':
                    args += ['-x265-params', 'pools=1:frame-threads=1:log-level=error']
                subprocess.run([*args, str(target)], check=True, capture_output=True, timeout=30)
                sources.append(target)
            output = root / 'mixed.mp4'
            ok, detail = merge_mp4_segments(sources, output)
            self.assertTrue(ok, detail)
            self.assertTrue(validate_media(output)[0])
            decoded = subprocess.run(['ffmpeg', '-v', 'error', '-xerror', '-i', str(output),
                                      '-f', 'null', '-'], capture_output=True, timeout=30)
            self.assertEqual(decoded.returncode, 0, decoded.stderr)
            self.assertFalse(decoded.stderr, decoded.stderr)
            self.assertTrue(all(path.exists() for path in sources))

    def test_missing_video_tail_is_rejected_but_explicit_audio_is_allowed(self):
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / 'partial.mp4'
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                            'testsrc2=size=160x96:rate=10:duration=1', '-f', 'lavfi', '-i',
                            'sine=frequency=440:duration=4', '-c:v', 'libx264', '-threads', '1',
                            '-c:a', 'aac', str(target)], check=True, capture_output=True, timeout=30)
            ok, detail = validate_media(target)
            self.assertFalse(ok)
            self.assertIn('结束时间异常', detail)
            self.assertTrue(validate_media(target, require_video=False)[0])

    def test_cut_http_capture_preserves_media_and_switches_to_hls(self):
        import datetime
        import functools
        import http.server
        import threading
        import uuid
        import urllib.parse
        import psutil
        from src.recording_runtime import capture_transport_failed, classify_recording_outcome, total_output_size
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / 'source.flv'
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                            'testsrc2=size=160x90:rate=10', '-t', '2', '-c:v', 'libx264',
                            '-threads', '1', '-g', '10', '-f', 'flv', str(source)], check=True, capture_output=True)
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(source), '-c', 'copy',
                            '-hls_time', '1', '-hls_list_size', '0', str(root / 'good.m3u8')], check=True, capture_output=True)
            payload = source.read_bytes()
            class Handler(http.server.SimpleHTTPRequestHandler):
                def do_GET(self):
                    if self.path == '/broken.flv':
                        self.send_response(200)
                        self.send_header('Content-Length', str(len(payload) + 8192))
                        self.end_headers()
                        self.wfile.write(payload)
                        self.close_connection = True
                    else:
                        super().do_GET()
                def log_message(self, *args):
                    pass
            server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Handler, directory=temp))
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            store = RecordingSessions(root / 'sessions')
            env = self.namespace()
            env.update(Any=object, runtime_dir=root / 'runtime', uuid=uuid, psutil=psutil, urllib=urllib,
                       datetime=datetime, recording_sessions=store, video_record_quality='原画',
                       converts_to_mp4=True, delete_origin_file=True, recording_time_list={}, recording=set(),
                       update_room_runtime=mock.Mock(), create_time_file=False, split_video_by_time=True,
                       capture_stop_requested=lambda *a: False, url_comments=[], exit_recording=False,
                       classify_recording_outcome=classify_recording_outcome, recently_finished=set(),
                       capture_transport_failed=capture_transport_failed, total_output_size=total_output_size)
            failure = mock.Mock()
            base = f'http://127.0.0.1:{server.server_port}'
            pattern = str(root / 'capture_%03d.ts')
            try:
                run = main_function('check_subprocess', env)
                run('1 test', 'https://live.douyin.com/local-test',
                    ['ffmpeg', '-y', '-v', 'error', '-rw_timeout', '1000000', '-i', base + '/broken.flv',
                     '-c', 'copy', '-f', 'segment', '-segment_time', '7200', pattern],
                    'TS', alternate_source_url=base + '/good.m3u8', on_failure=failure)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
            jobs = store.snapshot()
            self.assertEqual(len(jobs), 2, jobs)
            self.assertTrue(jobs[0]['retain_source'], jobs)
            self.assertFalse(jobs[1]['retain_source'], jobs)
            self.assertTrue(output_files(jobs[0]['output_pattern']))
            self.assertTrue(validate_media(jobs[1]['output_pattern'])[0])
            # A corrupt tail may now reject the truncated first capture before
            # failover; either way its only source must survive.
            self.assertLessEqual(failure.call_count, 1)

    def namespace(self):
        return dict(Path=Path, os=os, re=re, time=time, json=json, subprocess=subprocess, output_files=output_files,
                    validate_media=validate_media, get_startup_info=lambda _: None, os_type='nt',
                    get_hidden_creationflags=lambda _: getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                    logger=mock.Mock(), color_obj=mock.Mock(), converts_to_h264=False,
                    segment_files=segment_files, merge_mp4_segments=merge_mp4_segments,
                    resolve_cover=resolve_cover, clean_name=lambda value: value)

    def test_tail_recovery_is_bounded_and_never_deletes_source(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'source.ts'
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                            'testsrc2=size=160x96:rate=10:duration=8', '-c:v', 'libx264',
                            '-threads', '1', '-bf', '0', str(source)], check=True, capture_output=True)
            env = self.namespace()
            # Inject only the observed tail diagnosis; actual recovery remux and
            # post-repair validation are real FFmpeg work.
            def check(path, **kwargs):
                if '_尾部恢复' in str(path):
                    return validate_media(path, **kwargs)
                return False, f'{Path(path).name}: 7.00s附近解码异常'
            env['validate_media'] = check
            convert = main_function('converts_mp4', env)
            self.assertIsNone(convert(str(source), False))
            restored = convert(str(source), False, repair_tail=True)
            self.assertIsNotNone(restored)
            self.assertIn('尾部恢复', restored)
            self.assertTrue(source.exists())
            self.assertTrue(validate_media(restored)[0])
            self.assertFalse(list(Path(temp).glob('*.partial.mp4')))
            env['validate_media'] = lambda *a, **k: (False, 'source: 3.00s附近解码异常')
            self.assertIsNone(convert(str(source), False, repair_tail=True))

    def test_tail_recovery_tries_three_seconds_when_two_still_fails(self):
        # Nov-12: FFmpeg's 2s stream-copy cut retained a broken tail timestamp;
        # do not accept it or keep retrying the exact same cut six times.
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'source.ts'
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                            'testsrc2=size=160x96:rate=10:duration=9', '-c:v', 'libx264',
                            '-threads', '1', '-bf', '0', str(source)], check=True,
                           capture_output=True, timeout=30)
            env = self.namespace()
            repairs = []
            def check(path, **kwargs):
                if '_尾部恢复' not in str(path):
                    return False, 'source: 8.00s附近解码异常'
                repairs.append(path)
                if len(repairs) == 1:
                    return False, 'source: 6.50s附近无可解码媒体'
                return validate_media(path, **kwargs)
            env['validate_media'] = check
            restored = main_function('converts_mp4', env)(str(source), False, repair_tail=True)
            self.assertIsNotNone(restored)
            self.assertEqual(len(repairs), 2)
            self.assertTrue(validate_media(restored)[0])
            self.assertTrue(source.exists())
            self.assertFalse(list(Path(temp).glob('*.partial.mp4')))

    def test_killed_audio_survives_then_becomes_regular_m4a(self):
        for segmented in (True, False):
            with self.subTest(segmented=segmented), tempfile.TemporaryDirectory() as temp:
                pattern = str(Path(temp) / ('voice_%03d.m4a' if segmented else 'voice.m4a'))
                cmd = ['ffmpeg', '-v', 'error', '-y', '-re', '-f', 'lavfi', '-i', 'sine=frequency=440']
                cmd += build_audio_ffmpeg_output_args('M4A', split_by_time=segmented,
                                                      split_time='7200', output_path=pattern)
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                try:
                    time.sleep(3.5)
                    self.assertIsNone(proc.poll(), proc.stderr.read() if proc.poll() is not None else '')
                finally:
                    if proc.poll() is None:
                        proc.kill()
                    proc.communicate(timeout=10)
                ok, detail = validate_media(pattern, require_video=False)
                self.assertTrue(ok, detail)
                env = self.namespace()
                finalize = main_function('finalize_recording_job', env)
                self.assertTrue(finalize({'output_pattern': pattern, 'save_type': 'M4A'}))
                for path in output_files(pattern):
                    self.assertNotIn(b'moof', path.read_bytes())
                    self.assertGreater(path.stat().st_size, 1000)
                self.assertTrue(validate_media(pattern, require_video=False)[0])

    def test_empty_or_missing_middle_preserves_separate_runs_and_sources(self):
        for remove in (False, True):
            with self.subTest(remove=remove), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                pattern = str(root / '[test]_%03d.ts')
                subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                                'testsrc2=size=96x64:rate=10', '-t', '6', '-c:v', 'libx264',
                                '-threads', '1', '-g', '10', '-f', 'segment', '-segment_time', '2',
                                '-reset_timestamps', '1', pattern], check=True, capture_output=True, timeout=30)
                raw = output_files(pattern)
                self.assertEqual(len(raw), 3)
                if remove:
                    raw[1].unlink()
                else:
                    raw[1].write_bytes(b'')
                env = self.namespace()
                for name in ('converts_mp4', 'finalize_segmented_recording', 'finalize_recording_job',
                             'cleanup_recording_job'):
                    main_function(name, env)
                store = RecordingSessions(root / 'sessions')
                key = store.begin(pattern, 'TS', package_requested=True, delete_origin=True)
                store.finish(key)
                store.run_pending(env['finalize_recording_job'], cleanup=env['cleanup_recording_job'])
                self.assertEqual(store.jobs[key]['status'], 'pending')
                self.assertTrue(raw[0].exists() and raw[2].exists())
                report = json.loads(next(root.glob('*缺段说明.json')).read_text(encoding='utf-8'))
                self.assertFalse(report['complete'])
                self.assertEqual(len(report['playable_parts']), 2)
                for name in report['playable_parts']:
                    self.assertTrue(validate_media(root / name)[0])

    def test_video_session_reboot_packages_before_deleting_raw(self):
        with tempfile.TemporaryDirectory() as temp:
            pattern = str(Path(temp) / 'video_%03d.ts')
            subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                            'testsrc2=size=160x90:rate=10', '-t', '3', '-c:v', 'libx264',
                            '-threads', '1', '-g', '10', '-f', 'segment', '-segment_time', '1',
                            '-reset_timestamps', '1', pattern], check=True, capture_output=True, timeout=30)
            env = self.namespace()
            main_function('converts_mp4', env)
            main_function('finalize_segmented_recording', env)
            finalize = main_function('finalize_recording_job', env)
            cleanup = main_function('cleanup_recording_job', env)
            store = RecordingSessions(Path(temp) / 'sessions')
            key = store.begin(pattern, 'TS', package_requested=True, delete_origin=True,
                              anchor_name='test', title='test')
            store.finish(key)
            store.update(key, status='processing')
            recovered = RecordingSessions(Path(temp) / 'sessions')
            recovered.recover(lambda job: False)
            recovered.run_pending(finalize, cleanup=cleanup)
            self.assertEqual(recovered.snapshot()[0]['status'], 'completed', recovered.snapshot())
            self.assertTrue(output_files(pattern))
            self.assertTrue(recovered.snapshot()[0]['retain_source'])
            complete = list(Path(temp).glob('*本段已打包.mp4'))
            self.assertEqual(len(complete), 1)
            self.assertTrue(validate_media(complete[0])[0])


if __name__ == '__main__':
    unittest.main()
