"""Startup probes must not allocate a console under pythonw on Windows."""
import ast
from pathlib import Path
import subprocess
import types
import unittest
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[1]


class StartupHiddenTests(unittest.TestCase):
    def test_all_version_probes_disable_console_on_windows(self):
        count = 0
        for filename in ('main.py', 'src/initializer.py'):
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
        self.assertEqual(count, 4)

    @unittest.skipUnless(hasattr(subprocess, 'CREATE_NO_WINDOW'), 'Windows only')
    def test_real_hidden_probes_still_return_versions(self):
        for command in (['node', '-v'], ['ffmpeg', '-version']):
            result = subprocess.run(command, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=15)
            self.assertEqual(result.returncode, 0)
            self.assertTrue(result.stdout.strip())


if __name__ == '__main__':
    unittest.main()
