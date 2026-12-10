"""User-confirmed Bilibili QR login; never prints credential values.

Refreshes the two existing MonitorSuite cookie stores after nav confirms login.
Does not restart monitors, send messages, or change polling/recording settings.
"""
import json
import os
from pathlib import Path
import sys
import time
from urllib.parse import parse_qs, urlsplit

import qrcode
import requests

ROOT = Path(__file__).resolve().parents[1]
LIVE = ROOT / 'apps/bili-live'
sys.path.insert(0, str(LIVE))
from secure_store import load_secure_config, save_secure_config
sys.path.insert(0, str(ROOT))
from shared.bili_auth import install_login, enable_encrypted_dynamic


def show_qr(image: Path) -> None:
    print(f'请用 B 站 App 扫码。二维码文件：{image}', flush=True)
    try:
        os.startfile(str(image))
    except (AttributeError, OSError):
        print('无法自动打开图片，请手动打开上面的 PNG 文件。', flush=True)


def main(*, interactive=False):
    output = ROOT / 'var/bili-login'
    output.mkdir(parents=True, exist_ok=True)
    session = requests.Session()
    session.trust_env = False
    session.headers.update({'User-Agent': 'Mozilla/5.0', 'Referer': 'https://www.bilibili.com/'})
    generated = session.get('https://passport.bilibili.com/x/passport-login/web/qrcode/generate', timeout=15)
    generated.raise_for_status()
    response = generated.json()
    if response.get('code') != 0:
        raise RuntimeError('QR generation rejected')
    data = response['data']
    link = urlsplit(data['url'])
    if link.scheme != 'https' or link.hostname not in ('passport.bilibili.com', 'account.bilibili.com'):
        raise RuntimeError('Unexpected QR login domain')
    image = output / time.strftime('bili-login-qr-%Y%m%d-%H%M%S.png')
    qrcode.make(data['url']).save(image)
    if interactive:
        show_qr(image)
    else:
        print(json.dumps({'stage': 'scan', 'image_path': str(image)}), flush=True)
    deadline = time.monotonic() + 180
    previous = None
    while time.monotonic() < deadline:
        time.sleep(2)
        poll = session.get('https://passport.bilibili.com/x/passport-login/web/qrcode/poll',
                           params={'qrcode_key': data['qrcode_key']}, timeout=15)
        poll.raise_for_status()
        body = poll.json()
        if body.get('code') != 0:
            raise RuntimeError('QR poll rejected')
        status = body.get('data') or {}
        code = status.get('code')
        if code == 86038:
            print('二维码已过期，请重新启动登录。' if interactive else json.dumps({'stage': 'expired'}), flush=True)
            return 2
        if code != 0:
            if code != previous:
                stage = 'confirm-on-phone' if code == 86090 else 'waiting'
                message = '已扫码，请在手机上确认。' if code == 86090 else '等待扫码。'
                print(message if interactive else json.dumps({'stage': stage}), flush=True)
                previous = code
            continue
        cookies = session.cookies.get_dict()
        # Bilibili may return cookies through the callback URL as well as Set-Cookie.
        for key, values in parse_qs(urlsplit(status.get('url', '')).query).items():
            if key in ('SESSDATA', 'bili_jct', 'DedeUserID', 'DedeUserID__ckMd5') and values:
                cookies.setdefault(key, values[0])
        if not cookies.get('SESSDATA'):
            raise RuntimeError('No SESSDATA after confirmation')
        nav = session.get('https://api.bilibili.com/x/web-interface/nav', cookies=cookies, timeout=15).json()
        if nav.get('code') != 0 or (nav.get('data') or {}).get('isLogin') is not True:
            raise RuntimeError('New login not verified')

        refresh_token = status.get('refresh_token')
        if not refresh_token:
            raise RuntimeError('Login did not return a renewal token')
        original = (ROOT / 'apps/bili-dynamic/config.yaml').read_text(encoding='utf-8')
        old_live = load_secure_config(LIVE / 'secrets.dpapi.json')
        backup = output / time.strftime('before-update-%Y%m%d-%H%M%S.dpapi.json')
        save_secure_config(backup, {'dynamic_config': original, 'live_store': old_live})
        install_login(cookies, refresh_token)
        enable_encrypted_dynamic()
        if interactive:
            print('登录已验证，凭据已存入本机加密存储。', flush=True)
            return 0
        print(json.dumps({'stage': 'updated', 'login_verified': True,
            'dynamic_updated': True, 'live_store_updated': True, 'auto_renewal_token_saved': True,
            'backup': str(backup)}, ensure_ascii=True), flush=True)
        return 0
    print('二维码已过期，请重新启动登录。' if interactive else json.dumps({'stage': 'expired'}), flush=True)
    return 2


if __name__ == '__main__':
    try:
        raise SystemExit(main(interactive='--interactive' in sys.argv[1:]))
    except Exception as error:
        if '--interactive' in sys.argv[1:]:
            print(f'登录未完成（{type(error).__name__}）。请检查网络，重新生成二维码并在手机确认。', flush=True)
        else:
            print(json.dumps({'stage': 'error', 'error_type': type(error).__name__}), flush=True)
        raise SystemExit(1)
