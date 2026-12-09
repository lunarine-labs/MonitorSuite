import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import requests
from shared import bili_auth as auth


OLD = {'SESSDATA': 'fixture-old', 'bili_jct': 'fixture-csrf'}
NEW = {'SESSDATA': 'fixture-new', 'bili_jct': 'fixture-csrf-new'}


class Reply:
    def __init__(self, body=None, text='', cookies=None):
        self.body, self.text = body, text
        self.cookies = requests.cookies.cookiejar_from_dict(cookies or {})
    def raise_for_status(self):
        pass
    def json(self):
        return self.body


class Session:
    def __init__(self, replies):
        self.replies, self.calls, self.headers = list(replies), [], {}
        self.cookies = requests.cookies.RequestsCookieJar()
    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def refresh_replies(confirm=None):
    return [Reply({'code': 0, 'data': {'refresh': True, 'timestamp': 12345}}),
            Reply(text='<div id="1-name">fixture-challenge</div>'),
            Reply({'code': 0, 'data': {'refresh_token': 'fixture-token-new'}}, cookies=NEW),
            confirm or Reply({'code': 0})]


class BiliAuthTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.path = self.root / 'secrets.dpapi.json'
        auth.save_store({'feishu': {'app_secret': 'unrelated-fixture'}}, self.path)
        auth.install_login(OLD, 'fixture-token-old', path=self.path)
    def tearDown(self):
        self.temp.cleanup()

    def test_no_refresh_needed_uses_one_request_and_is_daily(self):
        session = Session([Reply({'code': 0, 'data': {'refresh': False}})])
        result = auth.maintain_session(path=self.path, session=session, now=1000)
        self.assertEqual(result['status'], 'ready')
        auth.maintain_session(path=self.path, session=Session([]), now=1001)
        self.assertEqual(len(session.calls), 1)
        self.assertNotIn('refresh_token', result)
        self.assertNotIn('fixture-token', self.path.read_text())

    def test_native_and_shared_dpapi_helpers_do_not_conflict(self):
        import sys
        sys.path.insert(0, str(auth.ROOT / 'apps/bili-live'))
        import secure_store
        payload = b'fixture-dpapi-alias'
        self.assertEqual(auth._secure().unprotect(secure_store.protect(payload)), payload)
        self.assertEqual(secure_store.unprotect(auth._secure().protect(payload)), payload)

    def test_new_pair_is_durable_before_old_session_confirmation(self):
        session = Session(refresh_replies())
        request = session.request
        def inspect(method, url, **kwargs):
            if url.endswith('/confirm/refresh'):
                saved = auth.load_store(self.path)
                self.assertIn('fixture-new', saved['cookie'])
                self.assertEqual(saved['bili_auth_refresh']['pending_confirm_token'], 'fixture-token-old')
                self.assertEqual(kwargs['cookies']['SESSDATA'], 'fixture-new')
            return request(method, url, **kwargs)
        session.request = inspect
        result = auth.maintain_session(path=self.path, session=session, now=1000)
        saved = auth.load_store(self.path)
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(saved['feishu']['app_secret'], 'unrelated-fixture')
        self.assertNotIn('pending_confirm_token', saved['bili_auth_refresh'])

    def test_failed_confirmation_retries_only_confirmation_after_restart(self):
        first = Session(refresh_replies(requests.Timeout()))
        result = auth.maintain_session(path=self.path, session=first, now=1000)
        self.assertEqual(result['status'], 'confirm_pending')
        second = Session([Reply({'code': 0})])
        result = auth.maintain_session(path=self.path, session=second, now=1901)
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(len(second.calls), 1)
        self.assertTrue(second.calls[0][1].endswith('/confirm/refresh'))

    def test_write_failure_never_revokes_old_session(self):
        session = Session(refresh_replies())
        with mock.patch.object(auth, 'save_store', side_effect=OSError('fixture-disk-full')):
            with self.assertRaises(OSError):
                auth.maintain_session(path=self.path, session=session, now=1000)
        self.assertFalse(any(url.endswith('/confirm/refresh') for _, url, _ in session.calls))
        self.assertIn('fixture-old', auth.load_store(self.path)['cookie'])

    def test_network_error_retains_login_and_backs_off(self):
        result = auth.maintain_session(path=self.path, session=Session([requests.Timeout()]), now=1000)
        self.assertEqual(result['status'], 'error')
        self.assertFalse(result.get('needs_login'))
        self.assertEqual(result['next_check_at'], 1900)
        self.assertIn('fixture-old', auth.load_store(self.path)['cookie'])

    def test_invalid_refresh_token_requires_scan_without_replacing_cookie(self):
        replies = refresh_replies()
        replies[2] = Reply({'code': 86095})
        result = auth.maintain_session(path=self.path, session=Session(replies), now=1000)
        self.assertTrue(result['needs_login'])
        self.assertIn('fixture-old', auth.load_store(self.path)['cookie'])

    def test_cookie_provider_reloads_changes_but_keeps_last_good_value(self):
        provider = auth.CookieProvider('fallback', self.path)
        self.assertIn('fixture-old', provider.get())
        auth.install_login(NEW, 'fixture-token-new', path=self.path)
        self.assertIn('fixture-new', provider.get())
        self.path.write_text('{"broken":true}')
        self.assertIn('fixture-new', provider.get())

    def test_migration_removes_plaintext_and_preserves_other_settings(self):
        path = self.root / 'config.yaml'
        path.write_text('# keep comment\ninterval: 600\ncookies:\n  SESSDATA: "fixture-plain"\n'
                        '  bili_jct: "fixture-csrf"\n  buvid3: ""\nwatch_list: []\n', encoding='utf-8')
        auth.enable_encrypted_dynamic(config_path=path, path=self.path)
        text = path.read_text(encoding='utf-8')
        self.assertNotIn('fixture-plain', text)
        self.assertIn('# keep comment', text)
        self.assertIn('interval: 600', text)
        self.assertIn('cookies_from_secure_store: true', text)
        backup = next(self.root.glob('secrets-before-cookie-migration-*.json'))
        self.assertNotIn('fixture-plain', backup.read_text())
        self.assertIn('fixture-plain', auth.load_store(backup)['config'])
        auth.enable_encrypted_dynamic(config_path=path, path=self.path)
        self.assertEqual(text, path.read_text(encoding='utf-8'))
