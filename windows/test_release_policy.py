import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

from build_release import regular_files, verify_archive
from release_policy import checked_path, check_paths, check_source_path, check_windows_path, scan


class ReleasePolicyTests(unittest.TestCase):
    def test_rejects_unsafe_windows_names(self):
        for path in ("../outside", "/root", "one//two", "a/NUL.txt", "a/extra.", "a/ads:name", "a/.."):
            with self.subTest(path=path), self.assertRaises(ValueError):
                checked_path(path)
        with self.assertRaises(ValueError):
            check_paths(["Dir/File", "dir/file"])

    def test_source_excludes_private_and_runtime_data(self):
        for path in ("apps/bili-dynamic/grab.js", "apps/codex-reset-watch/watch.py",
                     "apps/bili-dynamic/annual_report/a.py", "dashboard/.env.local", "apps/foo/var/test.txt"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                check_source_path(path)
        check_source_path("dashboard/.env.example")
        check_source_path("dashboard/runtime/annual-report-store.mjs")

    def test_windows_package_excludes_development_files(self):
        for path in ("tools/run_offline_tests.py", "windows/test-community-tasks.ps1",
                     "shared/test_media_runtime.py", "dashboard/tests/api.mjs",
                     "dashboard/foo.test.mjs", ".github/scripts/test-python.ps1",
                     "apps/douyin-recorder/demo.py", "apps/douyin-recorder/index.html",
                     "dashboard/examples/hub-demo/page.tsx", "dashboard/Tests/one.mjs",
                     "apps/douyin-recorder/Demo.py", "services/robin-relay/src/index.ts"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                check_windows_path(path)
        check_windows_path("shared/community-tasks.ps1")

    def test_privacy_check(self):
        scan("demo.py", b"https://example.com/api/users/123 help@example.com")
        for value in (b"C:" + b"/Users/qa-private/path", b"ghp_" + b"X" * 36, b"qa@" + b"private.local"):
            with self.assertRaises(ValueError):
                scan("demo.py", value)

    def test_unreadable_build_files_are_not_silently_omitted(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with self.assertRaises(FileNotFoundError):
                list(regular_files(root / "absent"))
            chunk = root / "chunk.js"
            chunk.write_text("export default 1", encoding="utf-8")
            self.assertEqual(list(regular_files(root)), [chunk])
            with mock.patch.object(Path, "stat", side_effect=OSError("path too long")):
                with self.assertRaisesRegex(OSError, "path too long"):
                    list(regular_files(root))

    def test_zip_rejects_missing_extra_and_changed_members(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test.zip"
            with zipfile.ZipFile(path, "w") as archive:
                archive.writestr("MonitorSuite/test.txt", b"sample")
            digest = hashlib.sha256(b"sample").hexdigest()
            verify_archive(path, {"MonitorSuite/test.txt": digest})
            for expected in ({}, {"MonitorSuite/test.txt": "bad"}, {"MonitorSuite/extra.txt": digest}):
                with self.assertRaises(ValueError):
                    verify_archive(path, expected)


if __name__ == "__main__":
    unittest.main()
