# -*- coding: utf-8 -*-
r"""交互式更新 B站 cookie（一处输入，两处替换）。

用途：B站账号 cookie（SESSDATA 等）过期后，运行本脚本、粘贴一整串从浏览器复制的
cookie，即自动：
  1) 写入 bili-live 的加密存储 secrets.dpapi.json 的 `cookie`（录制取流用，存整串）；
  2) bili-dynamic 改读同一份加密登录态，config.yaml 不再保存Cookie明文。

安全：
  - cookie 通过隐藏输入（getpass）读取，不回显、不进命令历史；
  - 全程不打印 cookie 明文，只报长度/是否含关键字段；
  - 旧配置只做加密备份；手动Cookie缺少续期令牌，需扫码工具启用自动续期。

运行：用 apps/bili-dynamic/.runtime/Scripts/python.exe 运行本脚本，
或双击同目录的 update_bili_cookie（更新B站Cookie）.bat。

当前版本会在原检测边界/下次取流时加载，不自动重启或中断录制。
"""
import sys
import re
import getpass
import warnings
from datetime import datetime
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
SECRETS_FILE = SCRIPT_DIR / "secrets.dpapi.json"
DYN_CONFIG = SCRIPT_DIR.parent / "bili-dynamic" / "config.yaml"

# 需要从整串 cookie 里解析出来的关键字段（其余字段仅 bili-live 整串保留时带上）。
WANTED_KEYS = ("SESSDATA", "bili_jct", "buvid3", "DedeUserID")


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def parse_cookie(raw: str) -> dict:
    """把一整串 cookie 解析成 {key: value}。容忍 'Cookie:' 前缀与首尾空白/引号。"""
    raw = (raw or "").strip().strip('"').strip("'")
    if raw.lower().startswith("cookie:"):
        raw = raw[len("cookie:"):].strip()
    jar = {}
    for part in raw.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        k, v = part.split("=", 1)
        jar[k.strip()] = v.strip()
    return jar


def normalize_full_cookie(raw: str) -> str:
    """bili-live 存整串：去掉 Cookie: 前缀/引号；若只粘了裸值则当作 SESSDATA。"""
    cleaned = (raw or "").strip().strip('"').strip("'")
    if cleaned.lower().startswith("cookie:"):
        cleaned = cleaned[len("cookie:"):].strip()
    if "=" in cleaned:
        return cleaned
    return "SESSDATA=" + cleaned


def update_yaml_value(text: str, key: str, value: str):
    """正则替换 config.yaml 里 `key: xxx` 的值，保留缩进/键名，值统一加双引号。
    返回 (新文本, 是否命中)。"""
    pattern = re.compile(r'(^\s*' + re.escape(key) + r'\s*:\s*)(?:"[^"]*"|\'[^\']*\'|[^\s#]+)', re.MULTILINE)
    if not pattern.search(text):
        return text, False
    new_text = pattern.sub(lambda m: m.group(1) + '"' + value + '"', text, count=1)
    return new_text, True


def update_bili_live(full_cookie: str) -> bool:
    """手动Cookie没有刷新令牌，不得保留之前会话的旧令牌。"""
    try:
        sys.path.insert(0, str(SCRIPT_DIR.parents[1]))
        from shared.bili_auth import install_login, load_store, save_store
        backup = SCRIPT_DIR / ('secrets-before-manual-login-' + _timestamp() + '.json')
        save_store(load_store(), backup)
        install_login(parse_cookie(full_cookie))
        print("  ✅ 已更新共用加密登录态；手动Cookie不含刷新令牌，自动续期需用扫码工具启用。")
        return True
    except Exception as error:
        print("  ❌ 加密登录态更新失败：", type(error).__name__)
        return False


def update_bili_dynamic(jar: dict) -> bool:
    """动态配置只保留加密来源开关，不再写入Cookie明文。"""
    try:
        sys.path.insert(0, str(SCRIPT_DIR.parents[1]))
        from shared.bili_auth import dynamic_cookies, enable_encrypted_dynamic
        if dynamic_cookies().get('SESSDATA') != jar.get('SESSDATA'):
            raise RuntimeError('Update encrypted login first')
        enable_encrypted_dynamic()
        print("  ✅ 动态监控改为读取共用加密登录态，配置中不保留Cookie明文。")
        return True
    except Exception as error:
        print("  ❌ 动态登录态更新失败：", type(error).__name__)
        return False


def main() -> int:
    print("=" * 56)
    print(" 更新 B站 Cookie（bili-live 录制 + bili-dynamic 防风控）")
    print("=" * 56)
    print("从浏览器 DevTools 复制整段 cookie（形如 SESSDATA=xxx; bili_jct=yyy; ...）")
    print("粘贴后回车。为安全起见，输入不会显示在屏幕上（这是正常的）。")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('error', getpass.GetPassWarning)
            raw = getpass.getpass("粘贴 cookie（输入不可见）: ")
    except Exception:
        print("隐藏输入不可用，已中止。请使用 tools/login_bilibili_qr.py 扫码授权。")
        return 1

    jar = parse_cookie(raw)
    if not jar.get("SESSDATA"):
        print("\n❌ 未检测到 SESSDATA，已中止（未改动任何文件）。请确认粘贴的是完整 cookie。")
        return 1
    full_cookie = normalize_full_cookie(raw)

    print("\n解析到字段：", "、".join(k for k in WANTED_KEYS if jar.get(k)) or "(仅其它)")
    print("开始写入……\n")
    ok_live = update_bili_live(full_cookie)
    ok_dyn = update_bili_dynamic(jar)

    print("\n" + "=" * 56)
    print(" 结果")
    print("-" * 56)
    print(" bili-live  录制取流 cookie ：", "✅ 成功" if ok_live else "❌ 失败")
    print(" bili-dynamic 防风控 cookie ：", "✅ 成功" if ok_dyn else "❌ 失败")
    print("=" * 56)

    if ok_live and ok_dyn:
        print("🎉 全部更新成功！")
        print("动态在原定检测边界加载；直播在下次取流/起录时读取新Cookie，无需中断录像。")
        print("旧配置已加密备份；需要自动续期请使用 tools/login_bilibili_qr.py 扫码授权。")
        return 0

    print("⚠️ 有更新未成功，请看上面每一项的 ❌ 原因。已成功的部分对应文件已备份。")
    return 2


if __name__ == "__main__":
    sys.exit(main())
