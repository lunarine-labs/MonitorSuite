import sys
from pathlib import Path
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from src.recording_sessions import RecordingSessions, prepared_output
from test_recording_lifecycle import main_function


class SegmentPipelineTests(unittest.TestCase):
    def test_tail_salvage_only_applies_to_last_segment(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            sources = [root / 'cap_000.ts', root / 'cap_001.ts']
            for source in sources:
                source.write_bytes(b'media')
            convert = mock.Mock(return_value=None)
            finalize = main_function('finalize_segmented_recording', dict(
                Path=Path, segment_files=lambda _: sources, prepared_output=lambda *a: None,
                converts_mp4=convert, logger=mock.Mock(), clean_name=lambda name: name,
                resolve_cover=lambda _: None, merge_mp4_segments=mock.Mock()))
            self.assertFalse(finalize(str(root / 'cap_%03d.ts'), '主播', '', None,
                                      False, repair_tail=True))
            self.assertEqual([c.kwargs['repair_tail'] for c in convert.call_args_list], [False, True])

    def test_packaging_budget_reserves_capture_space_and_extra_copies(self):
        from src.recording_runtime import output_files
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for n in range(2):
                (root / f'cap_{n:03d}.ts').write_bytes(b'x' * 100)
            disk = mock.Mock()
            disk.disk_usage.return_value.free = 250
            check = main_function('can_finalize_recording_job', dict(
                Path=Path, shutil=disk, output_files=output_files, disk_space_limit=0))
            job = dict(output_pattern=str(root / 'cap_%03d.ts'), save_type='TS', package_requested=True)
            self.assertFalse(check(job))  # raw 200 + conversions 200
            job['status'] = 'recording'
            self.assertTrue(check(job))  # only one closed 100-byte remux

    def test_closed_only_cached_across_restart_and_changed_input_invalidates(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            a, b = root / 'cap_000.ts', root / 'cap_001.ts'
            a.write_bytes(b'closed')
            b.write_bytes(b'open')
            store = RecordingSessions(root / 'sessions')
            store.begin(str(root / 'cap_%03d.ts'), 'TS', package_requested=True)
            def convert(source):
                target = Path(source).with_suffix('.mp4')
                target.write_bytes(b'verified')
                return str(target)
            callback = mock.Mock(side_effect=convert)
            store.prepare_closed_segments(callback)
            callback.assert_called_once_with(str(a))
            entry = store.snapshot()[0]['prepared_segments'][str(a)]
            self.assertTrue(prepared_output(a, entry))
            restarted = RecordingSessions(root / 'sessions')
            restarted.prepare_closed_segments(callback)
            self.assertEqual(callback.call_count, 1)
            a.write_bytes(b'changed source')
            self.assertIsNone(prepared_output(a, entry))
            restarted.prepare_closed_segments(callback, lambda job: False)
            self.assertEqual(callback.call_count, 1)

    def test_bad_closed_segment_does_not_starve_next_or_touch_open(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for n in range(3):
                (root / f'cap_{n:03d}.ts').write_bytes(b'media')
            store = RecordingSessions(root / 'sessions')
            store.begin(str(root / 'cap_%03d.ts'), 'TS', package_requested=True)
            def convert(source):
                if source.endswith('000.ts'):
                    return None
                target = Path(source).with_suffix('.mp4')
                target.write_bytes(b'mp4')
                return str(target)
            callback = mock.Mock(side_effect=convert)
            store.prepare_closed_segments(callback)
            store.prepare_closed_segments(callback)
            self.assertEqual([Path(c.args[0]).name for c in callback.call_args_list],
                             ['cap_000.ts', 'cap_001.ts'])
            self.assertTrue((root / 'cap_000.ts').exists())
            self.assertFalse((root / 'cap_002.mp4').exists())


if __name__ == '__main__':
    unittest.main()
