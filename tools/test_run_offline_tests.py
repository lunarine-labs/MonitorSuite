import threading
import unittest

from run_offline_tests import LoopbackOnly


class NetworkGuardTests(unittest.TestCase):
    def test_loopback_fixtures_are_allowed_without_resolving_names(self):
        guard = LoopbackOnly()
        for host in ("localhost", "127.0.0.1", "::1", b"127.0.0.1"):
            guard("socket.connect", (None, (host, 8765)))
        guard("urllib.Request", ("http://127.0.0.1:8765",))
        self.assertEqual(guard.attempts, [])

    def test_background_failure_is_recorded_without_request_data(self):
        guard = LoopbackOnly()

        def worker():
            try:
                guard("urllib.Request", ("https://test.invalid/private-placeholder",))
            except OSError:
                pass

        t = threading.Thread(target=worker)
        t.start()
        t.join()
        self.assertEqual(len(guard.attempts), 1)
        self.assertNotIn("private-placeholder", repr(guard.attempts))
        with self.assertRaises(OSError):
            guard("socket.getaddrinfo", ("test.invalid", None))
        with self.assertRaises(OSError):
            guard("socket.connect", (None, ("192.0.2.1", 443)))
        self.assertEqual(len(guard.attempts), 3)


if __name__ == '__main__':
    unittest.main()
