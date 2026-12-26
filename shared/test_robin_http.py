import json
import importlib
import ssl
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from robin_http import _https_context, request_json
from robin_relay_outbox import RelayOutbox


class _Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        response = json.dumps({"received": body, "authorization": self.headers.get("Authorization")}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(response)))
        self.end_headers()
        self.wfile.write(response)

    def log_message(self, _format, *args):
        return


class RobinHttpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)

    def test_https_requires_modern_tls_and_checks_host_and_certificate(self):
        context = _https_context()
        self.assertGreaterEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertTrue(context.check_hostname)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)

    def test_json_post_stays_in_process(self):
        result = request_json(
            "POST",
            f"http://127.0.0.1:{self.server.server_port}/test",
            token="example",
            body={"message": "你好"},
        )
        self.assertEqual(result["received"], {"message": "你好"})
        self.assertEqual(result["authorization"], "Bearer example")

    @unittest.skipUnless(sys.platform == "win32", "requires Windows DPAPI")
    def test_live_delivery_decrypts_with_bilibili_secure_store_loaded(self):
        root = Path(__file__).resolve().parents[1]
        relay = importlib.import_module("shared.robin_relay")
        with mock.patch.object(sys, "path", [str(root / "apps" / "bili-live"), *sys.path]):
            secure_store = importlib.import_module("secure_store")

        token = "offline-dpapi-fixture"
        plaintext = token.encode("utf-16-le")
        encrypted = secure_store.protect(plaintext)

        with tempfile.TemporaryDirectory() as directory:
            secret = Path(directory) / "fixture.json"
            secret.write_text(json.dumps({"INGEST_TOKEN": encrypted.hex()}), encoding="utf-8")
            url = f"http://127.0.0.1:{self.server.server_port}/test"
            with mock.patch.object(relay, "SECRET_FILE", secret), \
                 mock.patch.object(relay, "RELAY_URL", url), \
                 mock.patch.object(relay, "_socks_available", return_value=False), \
                 mock.patch.object(relay, "request_json", wraps=request_json) as post:
                self.assertTrue(relay.deliver_live_event("Test", "Local only", "fixture",
                                                         "live_start", "2026-11-23T12:00:00+08:00"))
                self.assertEqual(post.call_args.kwargs["token"], token)

        self.assertEqual(secure_store.unprotect(encrypted), plaintext)

    def test_relay_imports_from_monitor_package(self):
        root = str(Path(__file__).resolve().parents[1])
        if root not in sys.path:
            sys.path.insert(0, root)
        relay = importlib.import_module("shared.robin_relay")
        self.assertTrue(callable(relay.notify_robin_async))

    def test_relay_outbox_is_idempotent_and_retriable(self):
        with tempfile.TemporaryDirectory() as directory:
            store = RelayOutbox(Path(directory) / "relay.sqlite3")
            payload = {"id": "event-1", "title": "开播", "body": "正文"}

            self.assertTrue(store.enqueue("event-1", payload))
            self.assertFalse(store.enqueue("event-1", payload))
            self.assertEqual(store.pending_count(), 1)

            store.mark_failed("event-1", "temporary", base_delay=0)
            self.assertEqual(store.due()[0]["event_id"], "event-1")
            store.mark_delivered("event-1")
            self.assertEqual(store.pending_count(), 0)

    def test_recording_error_classification_ignores_live_start_words_in_body(self):
        relay = importlib.import_module("shared.robin_relay")
        with tempfile.TemporaryDirectory() as directory:
            store = RelayOutbox(Path(directory) / "relay.sqlite3")
            with mock.patch.object(relay, "relay_enabled", return_value=True), \
                 mock.patch.object(relay, "_outbox", return_value=store), mock.patch.object(
                    relay, "start_relay_worker"), mock.patch.object(relay, "_log"):
                relay.notify_robin_async("录像收尾失败", "不会重新开播", "douyin-live",
                                         "failure", event_type="recording_error")
            self.assertEqual(store.due()[0]["payload"]["type"], "recording_error")

    def test_notify_persists_explicit_event_id_before_background_delivery(self):
        root = str(Path(__file__).resolve().parents[1])
        if root not in sys.path:
            sys.path.insert(0, root)
        relay = importlib.import_module("shared.robin_relay")
        with tempfile.TemporaryDirectory() as directory:
            store = RelayOutbox(Path(directory) / "relay.sqlite3")
            with mock.patch.object(relay, "relay_enabled", return_value=True), \
                 mock.patch.object(relay, "_outbox", return_value=store), \
                 mock.patch.object(relay, "start_relay_worker") as start, \
                 mock.patch.object(relay, "_log"):
                event_id = relay.notify_robin_async(
                    "主播开播", "直播开始", "bilibili-live", "session-1",
                )

            self.assertEqual(event_id, "session-1")
            self.assertEqual(store.get("session-1")["status"], "pending")
            start.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
