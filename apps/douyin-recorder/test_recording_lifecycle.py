"""Regressions for production branch transitions, not just argument helpers."""
import ast
import datetime
import os
from pathlib import Path
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

import psutil

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parents[2])]
from src.recording_runtime import build_audio_ffmpeg_output_args, classify_recording_outcome, output_files, capture_transport_failed
from src.recording_sessions import RecordingSessions, writer_alive, prepared_output
from src.recording_runtime import atomic_write_json
from src.capture_timeline import CaptureTimelineGuard
from src.utils import is_platform_url, remove_emojis
from shared.recording_packager import run_ffmpeg_with_progress
from shared.live_capture import with_hls_history

MAIN = ast.parse(Path(__file__).with_name('main.py').read_text(encoding='utf-8-sig'))


def main_function(name, namespace):
    namespace.setdefault('CaptureTimelineGuard', CaptureTimelineGuard)
    namespace.setdefault('is_platform_url', is_platform_url)
    namespace.setdefault('prepared_output', prepared_output)
    namespace.setdefault('atomic_write_json', atomic_write_json)
    namespace.setdefault('run_ffmpeg_with_progress', run_ffmpeg_with_progress)
    namespace.setdefault('with_hls_history', with_hls_history)
    node = next(node for node in MAIN.body if isinstance(node, ast.FunctionDef) and node.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), 'main.py', 'exec'), namespace)
    return namespace[name]


class LifecycleTests(unittest.TestCase):
    def test_recording_name_preserves_text_and_collapses_emoji_runs(self):
        self.assertEqual(remove_emojis("房间①🚀🎮😊A🇨🇳_直播", "_"), "房间①_A__直播")
        self.assertEqual(remove_emojis("\U0001F64F\U0001F650\U0001F67F\U0001F680"), "\U0001F650\U0001F67F")

    def test_platform_routing_compares_the_hostname(self):
        for domain in ('douyin.com', 'xhslink.com', 'sooplive.com'):
            cases = [
                (f'https://{domain}/room', True),
                (f'https://LIVE.{domain.upper()}.:443/room', True),
                (f'https://{domain}.example/room', False),
                (f'https://example.invalid/room?platform={domain}', False),
                ('https://[host', False),
            ]
            for url, expected in cases:
                with self.subTest(url=url):
                    self.assertEqual(is_platform_url(url, domain), expected)

    def test_mp4_stall_keeps_source_and_cleans_partial_output(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / "source.ts"
            source.write_bytes(b"original")

            def stalled(command, output):
                output.write_bytes(b"incomplete")
                raise subprocess.TimeoutExpired(command[0], 300)

            convert = main_function("converts_mp4", {
                "os": os, "Path": Path, "subprocess": subprocess, "converts_to_h264": False,
                "color_obj": mock.Mock(), "logger": mock.Mock(), "run_ffmpeg_with_progress": stalled,
            })
            self.assertIsNone(convert(str(source), True))
            self.assertEqual(source.read_bytes(), b"original")
            self.assertEqual(list(source.parent.iterdir()), [source])

    def test_post_recording_script_times_out_and_stops_its_children(self):
        self._check_script_timeout()

    @unittest.skipUnless(os.name == 'nt', 'Windows process tree cleanup')
    def test_post_recording_script_taskkill_failure_stops_its_children(self):
        with mock.patch.object(subprocess, 'run', side_effect=subprocess.CalledProcessError(1, 'taskkill')) as kill:
            logger = self._check_script_timeout()
        self.assertEqual(kill.call_args.args[0][0], 'taskkill.exe')
        self.assertTrue(kill.call_args.kwargs['check'])
        logger.warning.assert_called()

    def _check_script_timeout(self):
        logger = mock.Mock()
        run_script = main_function("run_script", {
            "os": os, "subprocess": subprocess, "tempfile": tempfile, "signal": signal, "psutil": psutil,
            "os_type": os.name, "get_startup_info": lambda _: None,
            "get_hidden_creationflags": lambda _: 0, "logger": logger,
        })
        with tempfile.TemporaryDirectory() as temp:
            marker = Path(temp) / "finished.txt"
            args = [sys.executable, "-c", "import sys,time; from pathlib import Path; "
                    "time.sleep(2); Path(sys.argv[1]).touch()", str(marker)]
            command = subprocess.list2cmdline(args) if os.name == "nt" else shlex.join(args)
            started = time.monotonic()
            run_script(command, timeout_seconds=0.5)
            self.assertLess(time.monotonic() - started, 2)
            logger.error.assert_called_once()
            time.sleep(2)
            self.assertFalse(marker.exists())
        return logger

    def test_timestamp_error_preserves_source_and_returns_for_fresh_url(self):
        # Exercise the same durable-stop/failover flow, but trigger it while the
        # output is growing (not through the existing no-growth stall detector).
        guard = mock.Mock()
        guard.poll.return_value = '持续时间戳异常'
        with mock.patch(__name__ + '.CaptureTimelineGuard', return_value=guard):
            self._run_capture_failover(timestamp_error=True)

    def test_broken_connection_stops_early_and_switches_even_with_valid_media(self):
        self._run_capture_failover(timestamp_error=False)

    def test_failed_history_attempt_returns_to_normal_input_without_history(self):
        self._run_capture_failover(timestamp_error=False, history=True)

    def _run_capture_failover(self, timestamp_error, history=False):
        import uuid
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            store = RecordingSessions(root / 'sessions')
            first = mock.Mock(pid=321, returncode=1)
            first.poll.return_value = None
            first.wait.side_effect = lambda **kw: setattr(first.poll, 'return_value', 1)
            second = mock.Mock(pid=322, returncode=0)
            second.poll.return_value = 0
            clock = mock.Mock(monotonic=mock.Mock(side_effect=[0, 16, 20]),
                              time=time.time, time_ns=time.time_ns, strftime=time.strftime)
            failure = mock.Mock()
            env = dict(Any=object, Path=Path, time=clock, re=re, runtime_dir=root, uuid=uuid,
                       recording_sessions=store, subprocess=mock.Mock(Popen=mock.Mock(side_effect=[first, second])),
                       get_startup_info=lambda _: None, os_type='nt', os=os,
                       psutil=mock.Mock(), logger=mock.Mock(), datetime=datetime,
                       video_record_quality='原画', converts_to_mp4=True, delete_origin_file=True,
                       recording_time_list={}, recording=set(), update_room_runtime=mock.Mock(),
                       create_time_file=False, split_video_by_time=True, capture_stop_requested=lambda *a: False,
                       url_comments=[], exit_recording=False, color_obj=mock.Mock(),
                       validate_media=mock.Mock(return_value=(True, 'ok')),
                       total_output_size=mock.Mock(return_value=0),
                       classify_recording_outcome=classify_recording_outcome, recently_finished=set(),
                       clear_record_info=mock.Mock(),
                       capture_transport_failed=mock.Mock(return_value=False) if timestamp_error else
                       mock.Mock(side_effect=[True, True, False]))
            env['psutil'].Process.return_value.create_time.return_value = 100.0
            if history:
                env['validate_media'].side_effect = [(False, 'no media'), (True, 'ok')]
            main_function('get_hidden_creationflags', env)
            run = main_function('check_subprocess', env)
            primary = 'https://dead.example/live.flv'
            alternate = 'https://backup.example/live.m3u8'
            run('1 test', 'https://live.douyin.com/test', ['ffmpeg', '-i', primary, str(root / 'record.ts')],
                'TS', alternate_source_url=alternate, on_failure=failure,
                runtime_metadata={'hls_history': (6, alternate)} if history else None)
            self.assertEqual(env['subprocess'].Popen.call_count, 1 if timestamp_error else 2)
            commands = [call.args[0] for call in env['subprocess'].Popen.call_args_list]
            if history:
                self.assertIn(alternate, commands[0])
                self.assertIn('-live_start_index', commands[0])
                self.assertIn(primary, commands[1])
                self.assertNotIn('-live_start_index', commands[1])
                self.assertNotEqual(commands[0][-1], commands[1][-1])
            elif not timestamp_error:
                self.assertIn(alternate, commands[1])
                self.assertNotEqual(commands[0][-1], commands[1][-1])
            first.stdin.write.assert_called_once_with(b'q')
            if history:
                failure.assert_not_called()
                self.assertEqual(store.snapshot()[0]['stop_reason'], 'media_invalid')
                return
            failure.assert_called_once()
            jobs = store.snapshot()
            self.assertEqual(jobs[0]['stop_reason'], 'timestamp_error' if timestamp_error else 'stalled')
            self.assertTrue(jobs[0]['retain_source'])
            if not timestamp_error:
                self.assertFalse(jobs[1]['retain_source'])

    def test_abnormal_source_is_not_cleaned_after_successful_package(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'record_000.ts'
            source.write_bytes(b'media')
            cleanup = main_function('cleanup_recording_job', {'output_files': output_files})
            job = dict(output_pattern=str(Path(temp) / 'record_%03d.ts'), save_type='TS',
                       delete_origin=True, package_requested=True, retain_source=True)
            cleanup(job)
            self.assertTrue(source.exists())
            job['retain_source'] = False
            cleanup(job)
            self.assertTrue(source.exists())  # No durable package receipt, never remove it.

    def test_cleanup_needs_the_same_sources_and_the_same_verified_output(self):
        for change in ('none', 'replaced_source', 'new_source', 'missing_output', 'replaced_output', 'missing_before_save'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                source = root / 'record_000.ts'
                source.write_bytes(b'first')
                extra = root / 'record_001.ts'
                media = root / 'record_本段已打包_尾部恢复_最多裁去5秒.mp4'
                store = RecordingSessions(root / 'jobs')
                key = store.begin(str(root / 'record_%03d.ts'), 'TS',
                                  package_requested=True, delete_origin=True)
                store.finish(key)
                def finalize(job):
                    if change != 'missing_before_save':
                        media.write_bytes(b'verified')
                    return str(media)
                cleanup = main_function('cleanup_recording_job', {})
                def after_save(job):
                    self.assertTrue(RecordingSessions(root / 'jobs').jobs[key]['tail_recovered'])
                    if change == 'new_source':
                        extra.write_bytes(b'new')
                    elif change == 'replaced_source':
                        source.write_bytes(b'replaced after acceptance')
                    elif change == 'missing_output':
                        media.unlink()
                    elif change == 'replaced_output':
                        media.write_bytes(b'other')
                    cleanup(job)
                store.run_pending(finalize, cleanup=after_save)
                self.assertEqual(source.exists(), change != 'none')
                self.assertEqual(extra.exists(), change == 'new_source')
                self.assertEqual(store.jobs[key]['status'],
                                 'pending' if change == 'missing_before_save' else 'completed')

    def test_capture_error_detector_reads_only_transport_failure(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'capture.log'
            path.write_text('Failed to resolve hostname test.invalid', encoding='utf-8')
            self.assertTrue(capture_transport_failed(path))
            path.write_text('normal eof', encoding='utf-8')
            self.assertFalse(capture_transport_failed(path))

    def test_audio_dispatch_starts_exactly_one_output(self):
        branch = next(node for node in ast.walk(MAIN) if isinstance(node, ast.If)
                      and ast.unparse(node.test).startswith('only_audio_record or'))
        wrapper = ast.parse('def run():\n    pass').body[0]
        wrapper.body = [branch]
        runner = mock.Mock(return_value=False)
        env = dict(only_audio_record=True, record_save_type='M4A音频',
                   recording_timestamp=lambda: 'time', split_video_by_time=True,
                   full_path='temp', anchor_name='test', title_in_name='', split_time='7200',
                   ffmpeg_command=['ffmpeg', '-y', '-i', 'fake'],
                   build_audio_ffmpeg_output_args=build_audio_ffmpeg_output_args,
                   check_subprocess=runner, record_name='1 test', record_url='room',
                   custom_script=None, vr_audio_fallback_command=None, alternate_source_url=None,
                   runtime_metadata={}, notify_recording_started=None, notify_recording_failure=None,
                   subprocess=subprocess, port_info={}, current_cover_base=None)
        exec(compile(ast.fix_missing_locations(ast.Module(body=[wrapper], type_ignores=[])), 'dispatch', 'exec'), env)
        env['run']()
        self.assertEqual(runner.call_count, 1)
        self.assertTrue(runner.call_args.args[2][-1].endswith('.m4a'))
        # The next format must be part of this SAME mutually exclusive chain.
        self.assertTrue(branch.orelse)
        self.assertEqual(ast.unparse(branch.orelse[0].test), 'only_flv_record')

    def test_requested_stop_keeps_a_durable_finalize_job(self):
        for commented in (False, True):
            with self.subTest(commented=commented), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                store = RecordingSessions(root / 'sessions')
                proc = mock.Mock(pid=321, returncode=0)
                proc.poll.return_value = None
                env = dict(Any=object, Path=Path, time=time, re=re, runtime_dir=root,
                           recording_sessions=store, subprocess=mock.Mock(Popen=mock.Mock(return_value=proc)),
                           get_startup_info=lambda _: None, os_type='nt', os=os,
                           psutil=mock.Mock(), logger=mock.Mock(), datetime=datetime,
                           video_record_quality='原画', converts_to_mp4=True, delete_origin_file=False,
                           recording_time_list={}, recording=set(), update_room_runtime=mock.Mock(),
                           create_time_file=False, split_video_by_time=True, capture_stop_requested=lambda *a: False,
                           url_comments=['room'] if commented else [], exit_recording=not commented,
                           color_obj=mock.Mock(), validate_media=mock.Mock(return_value=(True, 'ok')),
                           classify_recording_outcome=classify_recording_outcome, recently_finished=set(),
                           clear_record_info=mock.Mock(), capture_transport_failed=capture_transport_failed)
                env['psutil'].Process.return_value.create_time.return_value = 100.0
                main_function('get_hidden_creationflags', env)
                run = main_function('check_subprocess', env)
                stopped = run('1 test', 'room', ['ffmpeg', '-i', 'fake', str(root / 'record_%03d.ts')], 'TS')
                self.assertEqual(stopped, commented)
                self.assertEqual(env['validate_media'].call_count, 1)
                self.assertFalse(env['recording'])
                saved = RecordingSessions(root / 'sessions').snapshot()
                self.assertEqual(saved[0]['status'], 'pending')
                self.assertTrue(saved[0]['package_requested'])
                proc.stdin.write.assert_called_once_with(b'q')


class SessionRecoveryTests(unittest.TestCase):
    def test_pre_spawn_manifest_is_not_mistaken_for_system_pid_zero(self):
        self.assertFalse(writer_alive({'writer_pid': 0, 'output_pattern': 'test.ts'}))

    def test_reboot_during_package_requeues_and_only_cleans_after_commit(self):
        with tempfile.TemporaryDirectory() as temp:
            store = RecordingSessions(temp)
            key = store.begin('video_%03d.ts', 'TS')
            store.finish(key)
            store.update(key, status='processing')
            restored = RecordingSessions(temp)
            self.assertEqual(restored.recover(lambda job: False), 1)
            cleanup = mock.Mock(side_effect=lambda job: self.assertEqual(
                RecordingSessions(temp).snapshot()[0]['status'], 'completed'))
            restored.run_pending(lambda job: True, cleanup=cleanup)
            cleanup.assert_called_once()
            self.assertEqual(RecordingSessions(temp).recover(lambda job: False), 0)

    def test_failure_and_low_disk_keep_sources_and_retry_state(self):
        with tempfile.TemporaryDirectory() as temp:
            store = RecordingSessions(temp)
            key = store.begin('video.ts', 'TS')
            store.finish(key)
            finalize, cleanup = mock.Mock(return_value=False), mock.Mock()
            store.run_pending(finalize, can_finalize=lambda job: False, cleanup=cleanup)
            finalize.assert_not_called()
            store.run_pending(finalize, cleanup=cleanup)
            job = RecordingSessions(temp).snapshot()[0]
            self.assertEqual(job['status'], 'pending')
            self.assertGreater(job['next_attempt'], time.time())
            cleanup.assert_not_called()
            store.update(key, next_attempt=0)
            store.run_pending(lambda job: True, cleanup=cleanup)
            self.assertEqual(store.snapshot()[0]['status'], 'completed')

    def test_live_writer_is_not_recovered_and_legacy_is_imported_once(self):
        with tempfile.TemporaryDirectory() as temp:
            store = RecordingSessions(temp)
            store.begin('active.ts', 'TS')
            self.assertEqual(store.recover(lambda job: True), 0)
            rooms = [{'recording': True, 'recording_output_pattern': 'old.ts',
                      'recording_save_type': 'TS', 'recording_package_requested': True}]
            self.assertEqual(store.import_legacy(rooms), 1)
            self.assertEqual(store.import_legacy(rooms), 0)

    def test_inherited_writer_exit_is_finalized_on_later_tick(self):
        with tempfile.TemporaryDirectory() as directory:
            old = RecordingSessions(directory)
            key = old.begin('old.ts', 'TS')
            restored = RecordingSessions(directory)
            restored.recover(lambda job: True)
            current = restored.begin('new.ts', 'TS')
            finish = mock.Mock(return_value=True)
            with mock.patch('src.recording_sessions.writer_alive', side_effect=[True, False]):
                restored.run_pending(finish)
                finish.assert_not_called()
                restored.run_pending(finish)
                restored.run_pending(finish)
            finish.assert_called_once()
            self.assertTrue(restored.jobs[key]['retain_source'])
            self.assertEqual(restored.jobs[current]['status'], 'recording')

    def test_only_numbered_segments_match(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ('audio_000.m4a', 'audio_001.m4a', 'audio_000.finalizing.m4a', 'audio_cover.m4a'):
                (root / name).touch()
            self.assertEqual([p.name for p in output_files(root / 'audio_%03d.m4a')],
                             ['audio_000.m4a', 'audio_001.m4a'])

    def test_finish_write_failure_retries_in_current_process_without_touching_active_writer(self):
        with tempfile.TemporaryDirectory() as folder:
            store = RecordingSessions(folder)
            finished = store.begin('closed.ts', 'TS')
            active = store.begin('still-live.ts', 'TS')
            finalize = mock.Mock(return_value=True)
            with mock.patch('src.recording_sessions.atomic_write_json', side_effect=PermissionError):
                store.finish(finished, 'stream_ended', defer_on_error=True, exit_code=0)
                store.run_pending(finalize)
                finalize.assert_not_called()
                self.assertEqual(store.jobs[finished]['status'], 'recording')
            store.run_pending(finalize)
            finalize.assert_called_once()
            self.assertTrue(finalize.call_args.args[0]['retain_source'])
            self.assertEqual(store.jobs[finished]['status'], 'completed')
            self.assertEqual(store.jobs[active]['status'], 'recording')

    def test_failed_capture_survives_a_temporary_manifest_write_error(self):
        with tempfile.TemporaryDirectory() as folder:
            store = RecordingSessions(folder)
            failed = store.begin('invalid.ts', 'TS')
            finalize = mock.Mock()
            with mock.patch('src.recording_sessions.atomic_write_json', side_effect=PermissionError):
                store.fail_capture(failed, '没有可用轨道')
                self.assertEqual(store.jobs[failed]['status'], 'recording')
            store.run_pending(finalize)
            self.assertEqual(store.jobs[failed]['status'], 'failed')
            self.assertTrue(store.jobs[failed]['retain_source'])
            finalize.assert_not_called()


class FinalizationAlertTests(unittest.TestCase):
    def test_ts_packaging_validates_indexed_output_not_ts_random_seek(self):
        validate, package = mock.Mock(return_value=(True, 'ok')), mock.Mock(return_value=True)
        run = main_function('finalize_recording_job', dict(
            validate_media=validate, finalize_segmented_recording=package))
        self.assertTrue(run({'output_pattern': 'capture_%03d.ts', 'save_type': 'TS',
                             'package_requested': True, 'retain_source': True}))
        # Each segment is now accepted/rejected individually by the converter;
        # a bad TS cannot abort the entire pattern before good parts are saved.
        validate.assert_not_called()
        self.assertTrue(package.call_args.kwargs['repair_tail'])
        validate.reset_mock()
        run({'output_pattern': 'capture_%03d.ts', 'save_type': 'TS',
             'package_requested': True})
        self.assertFalse(package.call_args.kwargs['repair_tail'])

    def test_terminal_failure_alert_retry_and_restart_dedup(self):
        from retry_recording import request_retry
        with tempfile.TemporaryDirectory() as temp:
            alert, cleanup = mock.Mock(), mock.Mock()
            store = RecordingSessions(temp, on_failed=alert)
            key = store.begin('video.ts', 'TS')
            store.finish(key)
            store.update(key, attempts=5)
            store.run_pending(lambda job: False, cleanup=cleanup)
            self.assertEqual(store.snapshot()[0]['status'], 'failed')
            alert.assert_called_once()
            cleanup.assert_not_called()
            store = RecordingSessions(temp, on_failed=alert)
            store.run_pending(lambda job: True)
            alert.assert_called_once()
            request_retry(temp, key)
            store.run_pending(lambda job: True, cleanup=cleanup)
            self.assertEqual(store.snapshot()[0]['status'], 'completed')
            cleanup.assert_called_once()
            with self.assertRaises(ValueError):
                request_retry(temp, key)

    def test_failed_alert_enqueue_retries_without_repackaging(self):
        with tempfile.TemporaryDirectory() as temp:
            alert = mock.Mock(side_effect=[OSError('locked'), None])
            store = RecordingSessions(temp, on_failed=alert)
            key = store.begin('video.ts', 'TS')
            store.finish(key)
            store.update(key, attempts=5)
            finalize = mock.Mock(return_value=False)
            store.run_pending(finalize)
            store.run_pending(finalize)
            self.assertEqual(alert.call_count, 2)
            finalize.assert_called_once()
            self.assertTrue(store.snapshot()[0]['failure_notified'])

    def test_notification_uses_outbox_and_does_not_expose_error_urls(self):
        outbox = mock.Mock()
        notify = main_function('notify_finalization_failure', {'feishu_outbox': outbox, 'Path': Path, 'output_files': lambda _: []})
        notify({'anchor_name': '测试主播', 'id': 'a' * 32, 'attempts': 6,
                'output_pattern': 'video.ts', 'last_error': 'https://secret.example/token'})
        self.assertEqual(outbox.enqueue.call_args.kwargs['event_type'], 'recording_error')
        title, content = outbox.enqueue.call_args.args
        self.assertIn('测试主播', title)
        self.assertIn('retry_recording.py', content)
        self.assertNotIn('secret.example', content)
        self.assertIn('未找到非空源文件', content)


if __name__ == '__main__':
    unittest.main()
