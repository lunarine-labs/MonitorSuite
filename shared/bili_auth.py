"""One DPAPI-backed Bilibili session, conditional daily renewal, no secret logs.

The existing bili-live secret file remains authoritative; unrelated secrets are
preserved. New credentials are persisted before confirming/revoking the old
session. Only the dynamic monitor runs renewal; the live monitor only reads it.
Protocol reference: bilibili-API-collect/docs/login/cookie_refresh.md.
"""
from contextlib import contextmanager
import importlib.util
import json
from pathlib import Path
import re
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
STORE_PATH = ROOT / 'apps/bili-live/secrets.dpapi.json'
DYNAMIC_CONFIG = ROOT / 'apps/bili-dynamic/config.yaml'
COOKIE_FIELDS = ('SESSDATA', 'bili_jct', 'buvid3')
CHECK_SECONDS = 24 * 3600
RETRY_SECONDS = 900
PUBLIC_KEY = '''-----BEGIN PUBLIC KEY-----
MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQDLgd2OAkcGVtoE3ThUREbio0Eg
Uc/prcajMKXvkCKFCWhJYJcLkcM2DKKcSeFpD/j6Boy538YXnR6VhcuUJOhH2x71
nzPjfdTcqMz7djHum0qSZA0AyCBDABUqCrfNgCiJ00Ra7GmRj+YCK1NJEuewlb40
JNrRuoEUXpabUzGB8QIDAQAB
-----END PUBLIC KEY-----'''


def _secure():
    name = '_monitorsuite_bili_secure_store'
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, ROOT / 'apps/bili-live/secure_store.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sys.modules[name] = module
    return sys.modules[name]


def load_store(path=None):
    return _secure().load_secure_config(path or STORE_PATH)


def save_store(data, path=None):
    target = Path(path or STORE_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)
    _secure().save_secure_config(target, data)


@contextmanager
def store_lock(path=None):
    import msvcrt
    target = Path(path or STORE_PATH).with_suffix('.refresh.lock')
    target.parent.mkdir(parents=True, exist_ok=True)
    handle = target.open('a+b')
    try:
        if handle.tell() == 0:
            handle.write(b'\0')
            handle.flush()
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        handle.close()
        raise RuntimeError('Bilibili credentials are being updated') from None
    try:
        yield
    finally:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        handle.close()


def parse_cookie(text):
    return dict(part.strip().split('=', 1) for part in str(text or '').split(';') if '=' in part)


def dynamic_cookies(path=None):
    cookies = parse_cookie(load_store(path).get('cookie'))
    if not cookies.get('SESSDATA'):
        raise RuntimeError('Encrypted Bilibili login is missing; scan the login QR again')
    return {key: cookies.get(key, '') for key in COOKIE_FIELDS}


def store_revision(path=None):
    try:
        stat = Path(path or STORE_PATH).stat()
        return stat.st_mtime_ns, stat.st_size
    except OSError:
        return None


def sanitized_status(data):
    meta = data.get('bili_auth_refresh') or {}
    return {key: meta.get(key) for key in ('status', 'last_check_at', 'next_check_at',
        'last_refresh_at', 'needs_login', 'last_error')} | {'has_refresh_token': bool(meta.get('refresh_token'))}


def install_login(cookies, refresh_token='', *, path=None):
    """Called only after user-authorized login has been verified by nav."""
    if not cookies.get('SESSDATA') or (refresh_token and not cookies.get('bili_jct')):
        raise ValueError('Incomplete Bilibili login')
    if any('\r' in str(v) or '\n' in str(v) or ';' in str(v) for v in cookies.values()):
        raise ValueError('Invalid cookie value')
    with store_lock(path):
        current = load_store(path)
        current['cookie'] = '; '.join(f'{key}={value}' for key, value in cookies.items() if value)
        current['bili_auth_refresh'] = {'enabled': True, 'refresh_token': refresh_token,
            'status': 'ready' if refresh_token else 'manual', 'needs_login': False,
            'next_check_at': 0, 'last_refresh_at': time.time()}
        save_store(current, path)


def enable_encrypted_dynamic(*, config_path=None, path=None):
    """Remove cookie plaintext only after an encrypted copy has been verified.

    Preserve YAML comments/other settings; keep an encrypted rollback snapshot.
    This normal maintenance action never copies credentials into a .bak file.
    """
    import os
    import yaml
    config_path = Path(config_path or DYNAMIC_CONFIG)
    original = config_path.read_text(encoding='utf-8')
    dynamic_cookies(path)  # decrypt/read-back verification before removing plaintext
    section = False
    changed = []
    for line in original.splitlines(keepends=True):
        if re.match(r'^cookies\s*:', line):
            section = True
        elif line.strip() and not line[0].isspace() and not line.lstrip().startswith('#'):
            section = False
        if section and re.match(r'^\s+(SESSDATA|bili_jct|buvid3)\s*:', line):
            line = re.sub(r'^(\s+(?:SESSDATA|bili_jct|buvid3)\s*:).*', r'\1 ""', line.rstrip('\r\n')) + '\n'
        changed.append(line)
    text = ''.join(changed)
    if re.search(r'^cookies_from_secure_store\s*:', text, re.M):
        text = re.sub(r'^cookies_from_secure_store\s*:.*$', 'cookies_from_secure_store: true', text, flags=re.M)
    else:
        text = 'cookies_from_secure_store: true\n' + text
    parsed = yaml.safe_load(text)
    if any((parsed.get('cookies') or {}).get(key) for key in COOKIE_FIELDS):
        raise ValueError('Cookie plaintext was not removed; config left unchanged')
    sys.path.insert(0, str(ROOT / 'apps/bili-dynamic'))
    from config_model import Config
    Config.model_validate(parsed)
    if text == original:
        return
    backup = config_path.with_name('secrets-before-cookie-migration-' + time.strftime('%Y%m%d-%H%M%S') + '.json')
    save_store({'config': original}, backup)
    if config_path.read_text(encoding='utf-8') != original:
        raise RuntimeError('Config changed concurrently; no config overwritten')
    temporary = config_path.with_name(config_path.name + f'.{os.getpid()}.tmp')
    with temporary.open('w', encoding='utf-8', newline='') as handle:
        handle.write(text)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temporary, config_path)


class CookieProvider:
    """No network calls. Decrypt on change; preserve last good value on failure."""
    def __init__(self, fallback='', path=None):
        self.path, self.value, self.revision = path, fallback, None

    def get(self):
        revision = store_revision(self.path)
        if revision != self.revision:
            try:
                data = load_store(self.path)
                if (data.get('bili_auth_refresh') or {}).get('enabled') and data.get('cookie'):
                    self.value = data['cookie']
                self.revision = revision
            except (OSError, ValueError):
                pass
        return self.value


def _request(session, method, url, cookies, **kwargs):
    # Avoid duplicate domainless old cookies plus Set-Cookie's new domain cookies.
    session.cookies.clear()
    response = session.request(method, url, cookies=cookies, timeout=12, allow_redirects=False, **kwargs)
    response.raise_for_status()
    return response


def _confirm(session, cookies, token):
    result = _request(session, 'POST',
        'https://passport.bilibili.com/x/passport-login/web/confirm/refresh', cookies,
        data={'csrf': cookies['bili_jct'], 'refresh_token': token}).json()
    if result.get('code') != 0:
        raise RuntimeError('Refresh confirmation not accepted')


def _renew(session, cookies, token, timestamp):
    from Crypto.Cipher import PKCS1_OAEP
    from Crypto.Hash import SHA256
    from Crypto.PublicKey import RSA
    encrypted = PKCS1_OAEP.new(RSA.import_key(PUBLIC_KEY), SHA256).encrypt(f'refresh_{int(timestamp)}'.encode()).hex()
    html = _request(session, 'GET', 'https://www.bilibili.com/correspond/1/' + encrypted, cookies).text
    match = re.search(r'<div\s+id=[\"\']1-name[\"\']\s*>\s*([^<\s]+)\s*</div>', html)
    if not match:
        raise RuntimeError('Refresh challenge unavailable')
    response = _request(session, 'POST', 'https://passport.bilibili.com/x/passport-login/web/cookie/refresh',
        cookies, data={'csrf': cookies['bili_jct'], 'refresh_csrf': match[1],
                       'source': 'main_web', 'refresh_token': token})
    result = response.json()
    if result.get('code') in (-101, -111, 86095):
        raise LoginRequired('Refresh credentials no longer accepted')
    if result.get('code') != 0:
        raise RuntimeError('Refresh rejected')
    updated = dict(cookies)
    updated.update(response.cookies.get_dict())
    new_token = (result.get('data') or {}).get('refresh_token')
    if not response.cookies.get_dict().get('SESSDATA') or not updated.get('bili_jct') or not new_token:
        raise RuntimeError('Incomplete refreshed session')
    return updated, new_token


class LoginRequired(RuntimeError):
    pass


def maintain_session(*, path=None, session=None, now=None):
    """Normal daily check; retry errors no faster than 15 minutes. Never loops.

    After a refresh is accepted, persist the NEW pair and pending old confirmation
    before revoking anything. A failed confirmation retries only confirmation.
    """
    now = time.time() if now is None else now
    with store_lock(path):
        data = load_store(path)
        meta = data.setdefault('bili_auth_refresh', {})
        if not meta.get('enabled') or now < meta.get('next_check_at', 0):
            return sanitized_status(data)
        own = session is None
        if own:
            import requests
            session = requests.Session()
            session.trust_env = False
        session.headers.update({'User-Agent': 'Mozilla/5.0', 'Referer': 'https://www.bilibili.com/'})
        cookies = parse_cookie(data.get('cookie'))
        try:
            if meta.get('pending_confirm_token'):
                _confirm(session, cookies, meta['pending_confirm_token'])
                meta.pop('pending_confirm_token')
            else:
                info = _request(session, 'GET', 'https://passport.bilibili.com/x/passport-login/web/cookie/info',
                    cookies, params={'csrf': cookies.get('bili_jct', '')}).json()
                if info.get('code') == -101:
                    raise LoginRequired('Login expired')
                detail = info.get('data') or {}
                if info.get('code') != 0 or not isinstance(detail.get('refresh'), bool):
                    raise RuntimeError('Refresh check unavailable')
                if detail['refresh']:
                    if not meta.get('refresh_token') or not cookies.get('bili_jct'):
                        raise LoginRequired('Refresh token missing')
                    updated, token = _renew(session, cookies, meta['refresh_token'], detail['timestamp'])
                    old_token = meta['refresh_token']
                    data['cookie'] = '; '.join(f'{key}={value}' for key, value in updated.items())
                    meta.update(refresh_token=token, pending_confirm_token=old_token,
                                last_refresh_at=now, status='confirm_pending', needs_login=False)
                    save_store(data, path)  # If this fails, NEVER confirm/revoke the old login.
                    cookies = updated
                    _confirm(session, cookies, old_token)
                    meta.pop('pending_confirm_token')
            meta.update(status='ready', needs_login=False, last_error='',
                        last_check_at=now, next_check_at=now + CHECK_SECONDS)
        except LoginRequired:
            meta.update(status='needs_login', needs_login=True, last_error='需要重新扫码授权',
                        last_check_at=now, next_check_at=now + CHECK_SECONDS)
        except Exception as error:
            # No server response text, URLs, Cookie or token values in health/logs.
            meta.update(status='confirm_pending' if meta.get('pending_confirm_token') else 'error',
                        last_error=type(error).__name__, last_check_at=now,
                        next_check_at=now + RETRY_SECONDS)
        finally:
            if own:
                session.close()
        save_store(data, path)
        return sanitized_status(data)
