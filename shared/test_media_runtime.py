import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from shared.media_runtime import configure_media_tools


class PairTests(unittest.TestCase):
    def test_mismatched_local_pair_uses_whole_fallback_distribution(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, PATH="fixture"):
            local, other = Path(tmp)/'local', Path(tmp)/'complete'
            for folder in local, other:
                folder.mkdir()
                for exe in ('ffmpeg','ffprobe'):
                    (folder/(exe+('.exe' if os.name == 'nt' else ''))).touch()
            def run(args, **kw):
                program = Path(args[0])
                version = "bad" if program.parent == local and program.stem == "ffprobe" else "8.1"
                text = "file https http" if args[-1] == "-protocols" else f"{program.stem} version {version}"
                return SimpleNamespace(stdout=text.encode())
            with patch('shutil.which', return_value=str(other/'ffmpeg')):
                chosen = configure_media_tools(local, run=run)
            # Windows TEMP can use an 8.3 alias while the probe returns resolved paths.
            for name in ('ffmpeg', 'ffprobe'):
                expected = other / (name + ('.exe' if os.name == 'nt' else ''))
                self.assertTrue(Path(chosen[name]).samefile(expected))
            self.assertEqual(chosen['version'], '8.1')
            self.assertTrue(Path(os.environ['PATH'].split(os.pathsep)[0]).samefile(other))

    def test_timeout_retries_outside_heartbeat_and_waits_for_idle_to_switch(self):
        import subprocess
        from shared.media_runtime import MediaTools
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, PATH="original"):
            folder = Path(tmp).resolve()
            for base in ('ffmpeg', 'ffprobe'):
                (folder/(base+('.exe' if os.name == 'nt' else ''))).touch()
            calls = []
            def run(args, **kw):
                calls.append(kw['timeout'])
                if len(calls) == 1:
                    raise subprocess.TimeoutExpired(args, 5)
                text = "https file http" if args[-1] == '-protocols' else f"{Path(args[0]).stem} version 8.1.4"
                return SimpleNamespace(stdout=text.encode())
            media = MediaTools(folder, run=run)
            self.assertFalse(media.snapshot(busy=True)['paired'])
            self.assertEqual(calls, [5])
            self.assertEqual(media.snapshot(busy=False)['reason'], 'probe_timeout')
            media._probe.join(5)
            self.assertEqual(calls, [5, 15, 15, 15])
            self.assertFalse(media.snapshot(busy=True)['paired'])
            self.assertEqual(os.environ['PATH'], "original")
            self.assertEqual(media.snapshot(busy=False)['version'], "8.1.4")
            self.assertEqual(os.environ['PATH'].split(os.pathsep)[0], str(folder))
            self.assertTrue(media.snapshot(busy=False)['paired'])
            self.assertEqual(len(calls), 4)
