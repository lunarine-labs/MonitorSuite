from __future__ import annotations

import configparser
import importlib.util
import tempfile
import time
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "src" / "config_snapshot.py"
SPEC = importlib.util.spec_from_file_location("dlr_config_snapshot", MODULE_PATH)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)
ConfigSnapshotCache = MODULE.ConfigSnapshotCache


class ConfigSnapshotCacheTests(unittest.TestCase):
    def test_invalid_numeric_values_keep_last_valid_value_without_rewriting_ini(self):
        errors = []
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.ini"
            path.write_text("[record]\nreserve=10.0\n", encoding="utf-8-sig")
            cache = ConfigSnapshotCache(path, check_interval_seconds=0, on_error=errors.append)
            self.assertEqual(cache.get_number("record", "reserve", 1.0), 10.0)
            path.write_text("[record]\nreserve=nan\n", encoding="utf-8-sig")
            self.assertEqual(cache.get_number("record", "reserve", 1.0), 10.0)
            self.assertEqual(cache.get_number("record", "reserve", 1.0), 10.0)
            self.assertEqual(len(errors), 1)
            self.assertIn("reserve=nan", path.read_text(encoding="utf-8-sig"))

    def test_many_lookups_share_one_parse_and_reload_after_edit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.ini"
            config_path.write_text("[录制设置]\n间隔=60\n", encoding="utf-8-sig")
            cache = ConfigSnapshotCache(config_path, check_interval_seconds=0)

            for _ in range(126):
                self.assertEqual(cache.get("录制设置", "间隔", "30"), "60")
            self.assertEqual(cache.reload_count, 1)

            time.sleep(0.002)
            config_path.write_text("[录制设置]\n间隔=45\n", encoding="utf-8-sig")
            self.assertEqual(cache.get("录制设置", "间隔", "30"), "45")
            self.assertEqual(cache.reload_count, 2)

    def test_bad_edit_keeps_last_good_snapshot(self) -> None:
        errors: list[str] = []
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.ini"
            config_path.write_text("[录制设置]\n间隔=60\n", encoding="utf-8-sig")
            cache = ConfigSnapshotCache(config_path, check_interval_seconds=0, on_error=errors.append)
            self.assertEqual(cache.get("录制设置", "间隔", "30"), "60")

            time.sleep(0.002)
            config_path.write_text("[录制设置\n间隔=broken\n", encoding="utf-8-sig")
            self.assertEqual(cache.get("录制设置", "间隔", "30"), "60")
            self.assertEqual(len(errors), 1)

    def test_missing_default_is_persisted_atomically(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.ini"
            cache = ConfigSnapshotCache(
                config_path,
                check_interval_seconds=0,
                default_sections=("录制设置", "推送配置"),
            )
            self.assertEqual(cache.get("录制设置", "间隔", 60), 60)
            parsed = configparser.RawConfigParser()
            parsed.read(config_path, encoding="utf-8-sig")
            self.assertEqual(parsed.get("录制设置", "间隔"), "60")
            self.assertTrue(parsed.has_section("推送配置"))


if __name__ == "__main__":
    unittest.main()
