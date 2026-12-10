"""Startup probes must not allocate a console under pythonw on Windows."""
import ast
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]


class StartupHiddenTests(unittest.TestCase):
    def test_all_version_probes_disable_console_on_windows(self):
        count = 0
        for filename in ('main.py',):
            tree = ast.parse((ROOT / filename).read_text(encoding='utf-8-sig'))
            for call in ast.walk(tree):
                if not isinstance(call, ast.Call) or not call.args:
                    continue
                if not isinstance(call.func, ast.Attribute) or call.func.attr != 'run':
                    continue
                try:
                    command = ast.literal_eval(call.args[0])
                except (ValueError, TypeError):
                    continue
                if command not in (['node', '-v'], ['ffmpeg', '-version']):
                    continue
                for platform, expected in [('nt', 0x08000000), ('posix', 0)]:
                    runner = Mock()
                    scope = {'subprocess': types.SimpleNamespace(run=runner, CREATE_NO_WINDOW=0x08000000),
                             'os': types.SimpleNamespace(name=platform), 'os_type': platform,
                             'get_hidden_creationflags': lambda value: 0x08000000 if value == 'nt' else 0}
                    eval(compile(ast.Expression(call), filename, 'eval'), scope)
                    self.assertEqual(runner.call_args.kwargs['creationflags'], expected, filename)
                count += 1
        self.assertGreater(count, 0)

    def test_headless_empty_configuration_completes_a_monitor_cycle(self):
        with tempfile.TemporaryDirectory(prefix="dlr-empty-") as directory:
            fixture = Path(directory)
            app = fixture / "apps" / ROOT.name
            shutil.copytree(ROOT, app, ignore=shutil.ignore_patterns(
                ".runtime", "config", "logs", "var", "__pycache__", "backup", "downloads"))
            shutil.copytree(ROOT.parents[1] / "shared", fixture / "shared",
                            ignore=shutil.ignore_patterns("__pycache__"))
            config = app / "config"
            config.mkdir()
            (config / "URL_config.ini").write_text("", encoding="utf-8")
            (config / "config.ini").write_text(
                "[录制设置]\n是否跳过代理检测(是/否) = 是\n", encoding="utf-8-sig")
            child = subprocess.Popen(
                [sys.executable, str(app / "start_headless.py")], cwd=app,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                health = app / "logs" / "dlr_health.json"
                deadline = time.monotonic() + 38
                while time.monotonic() < deadline:
                    self.assertIsNone(child.poll())
                    if health.exists():
                        try:
                            state = json.loads(health.read_text(encoding="utf-8"))
                            if state["last_success_cycle_ts"] > 0:
                                self.assertEqual(state["room_states"], {})
                                self.assertEqual(state["recording_count"], 0)
                                return
                        except (OSError, json.JSONDecodeError):
                            pass
                    time.sleep(0.25)
                self.fail("empty headless configuration did not complete an idle cycle")
            finally:
                child.terminate()
                child.wait(timeout=10)

    @unittest.skipUnless(hasattr(subprocess, 'CREATE_NO_WINDOW'), 'Windows only')
    def test_real_hidden_probes_still_return_versions(self):
        for command in (['node', '-v'], ['ffmpeg', '-version']):
            result = subprocess.run(command, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=15)
            self.assertEqual(result.returncode, 0)
            self.assertTrue(result.stdout.strip())


if __name__ == '__main__':
    unittest.main()
