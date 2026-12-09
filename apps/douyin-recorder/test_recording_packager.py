import pathlib
import sys
import tempfile
import unittest
import subprocess
from unittest import mock
import json


APP_ROOT = pathlib.Path(__file__).resolve().parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

MONITOR_SUITE_ROOT = APP_ROOT.parents[1]
if str(MONITOR_SUITE_ROOT) not in sys.path:
    sys.path.insert(0, str(MONITOR_SUITE_ROOT))

from shared.recording_packager import (  # noqa: E402
    merge_segments_to_mp4,
    resolve_cover,
    segment_files,
)


class BilibiliTailRecoveryTests(unittest.TestCase):
    def test_concat_truncation_can_be_repaired_only_as_partial_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = pathlib.Path(folder)
            sources = [root / 'first.flv', root / 'second.flv']
            for item in sources:
                item.write_bytes(b'original')
            complete, partial = root / 'complete.mp4', root / 'partial.mp4'

            def transcode(command, output):
                output.write_bytes(b'fixture output')
                return subprocess.CompletedProcess(command, 0)

            def duration(path):
                return 98.0 if path.name.endswith('-tail.mp4') else 100.0

            def validate(path):
                if path.name == '0.mp4':
                    return False, '0.mp4: 99.00s附近解码异常'
                return True, 'ok'

            metadata = json.dumps({'streams': [{
                'codec_name': 'h264', 'width': 720, 'height': 1280, 'pix_fmt': 'yuv420p',
            }]})
            with (mock.patch('shared.recording_packager.subprocess.run',
                             return_value=subprocess.CompletedProcess([], 0, stdout=metadata)),
                  mock.patch('shared.recording_packager._probe_duration', side_effect=duration),
                  mock.patch('shared.recording_packager.run_ffmpeg_with_progress', side_effect=transcode),
                  mock.patch('shared.recording_packager.validate_media_file', side_effect=validate),
                  mock.patch('shared.recording_packager._merge_compatible_segments',
                             side_effect=[(False, '合并时长异常: 100.0/200.0 秒'), (True, str(partial))]) as merge):
                self.assertEqual(merge_segments_to_mp4(sources, complete, partial_output_path=partial),
                                 (True, str(partial)))
            self.assertEqual(merge.call_args.args[1], partial)
            self.assertEqual([item.read_bytes() for item in sources], [b'original', b'original'])


class RecordingPackagerTests(unittest.TestCase):
    def test_segment_files_only_returns_numbered_session_parts(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = pathlib.Path(temp_dir)
            pattern = root / "主播_2026-08-16_00-00-00_%03d.ts"
            for name in (
                "主播_2026-08-16_00-00-00_000.ts",
                "主播_2026-08-16_00-00-00_001.ts",
                "主播_2026-08-16_00-00-00_封面.ts",
                "主播_2026-08-16_00-00-01_000.ts",
            ):
                (root / name).write_bytes(b"media")

            self.assertEqual(
                [path.name for path in segment_files(pattern)],
                [
                    "主播_2026-08-16_00-00-00_000.ts",
                    "主播_2026-08-16_00-00-00_001.ts",
                ],
            )

    def test_resolve_cover_finds_downloaded_image(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            base = pathlib.Path(temp_dir) / "主播_时间_封面"
            cover = base.with_suffix(".jpg")
            cover.write_bytes(b"image")
            self.assertEqual(resolve_cover(base), cover)

    def test_failed_merge_removes_partial_but_preserves_source(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = pathlib.Path(temp_dir)
            source = root / "source.mp4"
            source.write_bytes(b"source-media")
            output = root / "complete.mp4"
            partial = output.with_suffix(".partial.mp4")

            def failed_ffmpeg(*_args, **_kwargs):
                partial.write_bytes(b"truncated-media")
                return mock.Mock(returncode=9, stderr=b"")

            with mock.patch("shared.recording_packager.run_ffmpeg_with_progress", side_effect=failed_ffmpeg), \
                 mock.patch('shared.recording_packager._probe_duration', return_value=3), \
                 mock.patch('shared.recording_packager.subprocess.run', return_value=mock.Mock(
                     returncode=0, stdout='{"streams":[{"codec_name":"h264","width":160,"height":90}]}')):
                ok, detail = merge_segments_to_mp4([source], output)

            self.assertFalse(ok)
            self.assertIn("rc=9", detail)
            self.assertIn("外部终止", detail)
            self.assertTrue(source.exists())
            self.assertFalse(partial.exists())

    def test_stalled_merge_terminates_owned_child(self):
        from shared.recording_packager import run_ffmpeg_with_progress
        child = mock.Mock()
        child.poll.return_value = None
        with mock.patch('shared.recording_packager.subprocess.Popen', return_value=child) as spawn, \
                mock.patch('shared.recording_packager._merge_progress', return_value=(0, 0)), \
                mock.patch('shared.recording_packager.time.monotonic', side_effect=[0, 301]):
            with self.assertRaises(subprocess.TimeoutExpired):
                run_ffmpeg_with_progress(['ffmpeg'], pathlib.Path('unused'))
        child.terminate.assert_called_once()
        child.wait.assert_called_once_with(timeout=5)
        self.assertIn('creationflags', spawn.call_args.kwargs)

    def test_progress_allows_long_merge(self):
        from shared.recording_packager import run_ffmpeg_with_progress
        child = mock.Mock(returncode=0)
        child.poll.side_effect = [None, None, 0, 0]
        with mock.patch('shared.recording_packager.subprocess.Popen', return_value=child), \
                mock.patch('shared.recording_packager._merge_progress', side_effect=[(1,), (2,), (3,)]), \
                mock.patch('shared.recording_packager.time.monotonic', side_effect=[0, 400, 800]), \
                mock.patch('shared.recording_packager.time.sleep'):
            self.assertEqual(run_ffmpeg_with_progress(['ffmpeg'], pathlib.Path('unused')).returncode, 0)
        child.terminate.assert_not_called()

    def test_probe_error_is_not_discarded(self):
        from shared.recording_packager import _probe_duration
        with mock.patch('shared.recording_packager.subprocess.run', return_value=mock.Mock(returncode=1, stderr='moov atom not found')):
            with self.assertRaisesRegex(ValueError, 'moov atom not found'):
                _probe_duration(pathlib.Path('broken.mp4'))

    def test_flv_missing_duration_and_codec_switch_preserve_sources(self):
        import json
        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            sources = [root / 'intro.flv', root / 'main.flv']
            sources[0].write_bytes(b'short')
            sources[1].write_bytes(b'longer-main')
            commands = []

            def probe(command, **kwargs):
                codec = 'hevc' if command[-1] == str(sources[0]) else 'h264'
                return mock.Mock(returncode=0, stdout=json.dumps({'streams': [
                    {'codec_name': codec, 'width': 1920, 'height': 1080}]}))

            def duration(path):
                if path == sources[1]:
                    raise ValueError('duration=0')
                return 10

            def repair(command, target):
                commands.append(command)
                target.write_bytes(b'repaired')
                return mock.Mock(returncode=0)

            with mock.patch('shared.recording_packager.subprocess.run', side_effect=probe), \
                 mock.patch('shared.recording_packager._probe_duration', side_effect=duration), \
                 mock.patch('shared.recording_packager.run_ffmpeg_with_progress', side_effect=repair), \
                 mock.patch('shared.recording_packager._merge_compatible_segments', return_value=(True, 'done')):
                self.assertEqual(merge_segments_to_mp4(sources, root / 'result.mp4'), (True, 'done'))
            self.assertIn('libx264', commands[0])
            self.assertNotIn('libx264', commands[1])
            for command in commands:
                self.assertEqual(command[command.index('-video_track_timescale') + 1], '90000')
            self.assertTrue(all(path.exists() for path in sources))
            self.assertFalse(list(root.glob('.pack-repair-*')))


if __name__ == "__main__":
    unittest.main()
