import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import requests

import twitch_monitor as monitor


class ConfigTests(unittest.TestCase):
    def test_disabled_config_is_safe_without_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps({"enabled": False, "channels": []}), encoding="utf-8")
            with mock.patch.object(monitor, "HEALTH_PATH", Path(directory) / "health.json"):
                self.assertEqual(monitor.run(path, once=True), 0)
                health = json.loads((Path(directory) / "health.json").read_text(encoding="utf-8"))
                self.assertEqual(health["status"], "DISABLED")

    def test_channel_normalization(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps({"channels": ["Shroud", {"login": "Foo_Bar", "record": False}]}), encoding="utf-8")
            with mock.patch.object(monitor, "BASE_DIR", Path(directory)):
                config = monitor.load_config(path)
            self.assertEqual([item["login"] for item in config["channels"]], ["shroud", "foo_bar"])
            self.assertFalse(config["channels"][1]["record"])


class ReliabilityTests(unittest.TestCase):
    def test_feishu_http_success_without_business_success_is_retried(self):
        config = {'feishu': {'webhook_url': 'https://example.test'}}
        pending = {'test': {'title': 'notice', 'detail': 'body'}}
        with mock.patch.object(monitor.requests, 'post') as send:
            send.return_value.json.side_effect = [{'code': 1}, {'StatusCode': 0}]
            save = mock.Mock()
            monitor.flush_feishu_jobs(config, pending, save, 100)
            self.assertEqual(pending['test']['attempts'], 1)
            monitor.flush_feishu_jobs(config, pending, save, 110)
            self.assertEqual(send.call_count, 1)
            monitor.flush_feishu_jobs(config, pending, save, 131)
            self.assertFalse(pending)
            self.assertEqual(save.call_count, 2)

    def test_single_instance_uses_real_file_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            lock_path = Path(directory) / "monitor.lock"
            with mock.patch.object(monitor, "LOCK_PATH", lock_path):
                with monitor.SingleInstance():
                    with self.assertRaises(RuntimeError):
                        with monitor.SingleInstance():
                            pass
                with monitor.SingleInstance():
                    pass

    def test_401_retry_is_bounded_to_one_refresh(self):
        api = monitor.TwitchApi({"client_id": "id", "client_secret": "secret"})
        first = mock.Mock(status_code=401)
        second = mock.Mock(status_code=401)
        second.raise_for_status.side_effect = requests.HTTPError(response=mock.Mock(status_code=401))
        api.session.get = mock.Mock(side_effect=[first, second])
        with mock.patch.object(api, "app_token", side_effect=["token-1", "token-2"]):
            with self.assertRaises(requests.HTTPError):
                api.get("users", [("login", "example")])
        self.assertEqual(api.session.get.call_count, 2)

    def test_error_health_keeps_last_success_and_failure_count(self):
        with tempfile.TemporaryDirectory() as directory:
            health_path = Path(directory) / "health.json"
            with (
                mock.patch.object(monitor, "HEALTH_PATH", health_path),
                mock.patch.object(monitor.time, "time", side_effect=[100.0, 200.0]),
            ):
                monitor.write_health(True, "OK", {})
                monitor.write_health(
                    True,
                    "ERROR",
                    {},
                    "failed",
                    consecutive_failures=3,
                )
            health = json.loads(health_path.read_text(encoding="utf-8"))
            self.assertEqual(health["last_success_ts"], 100.0)
            self.assertEqual(health["consecutive_failures"], 3)


if __name__ == "__main__":
    unittest.main()
