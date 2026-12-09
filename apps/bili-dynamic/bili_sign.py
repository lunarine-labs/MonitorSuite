# -*- coding: utf-8 -*-
"""B 站 Web API 签名（WBI）工具。

参考 B 站 web 端实现：
1. 从 /x/web-interface/nav 获取 wbi_img.img_url / sub_url
2. 提取文件名中的 img_key 与 sub_key
3. 按固定混淆表生成 mixin_key
4. 给请求参数附加 wts 时间戳后，按 key 排序、URL 编码、拼接 mixin_key，MD5 得到 w_rid
"""

import hashlib
import time
import urllib.parse
from pathlib import Path
from typing import Optional

import requests

NAV_API = "https://api.bilibili.com/x/web-interface/nav"

# B 站 web 端固定混淆表（官方 64 项，与 bili-live 的 BiliWBI.MIXIN_TAB 保持一致）
MIXIN_KEY_ENC_TAB = [
    46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
    33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
    61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
    36, 20, 34, 44, 52,
]


def _extract_key_from_url(url: str) -> str:
    """从 https://i0.hdslb.com/bfs/wbi/xxx.png 中提取 xxx。"""
    name = Path(urllib.parse.urlparse(url).path).stem
    return name


def _mixin_key_encrypt(img_key: str, sub_key: str) -> str:
    raw = img_key + sub_key
    return "".join(raw[i] for i in MIXIN_KEY_ENC_TAB)[:32]


def get_wrid_wts(params: dict, img_key: str, sub_key: str) -> dict:
    """对参数做 WBI 签名，返回包含 wts/w_rid 的新参数字典。"""
    signed = dict(params)
    signed["wts"] = str(int(time.time()))
    # B 站要求过滤 !'()* 这些字符不进行 quote，requests 默认会 quote，这里手动处理
    query = urllib.parse.urlencode(sorted(signed.items()), safe="!'()*")
    mixin_key = _mixin_key_encrypt(img_key, sub_key)
    w_rid = hashlib.md5((query + mixin_key).encode("utf-8")).hexdigest()
    signed["w_rid"] = w_rid
    return signed


def fetch_nav_keys(
    session: requests.Session,
    cookies: Optional[dict] = None,
    headers: Optional[dict] = None,
    timeout: int = 10,
) -> tuple:
    """获取 img_key 与 sub_key。需要登录态 Cookie。"""
    resp = session.get(NAV_API, headers=headers or {}, cookies=cookies or {}, timeout=timeout)
    resp.raise_for_status()
    data = resp.json().get("data") or {}
    wbi_img = data.get("wbi_img") or {}
    img_url = wbi_img.get("img_url") or ""
    sub_url = wbi_img.get("sub_url") or ""
    if not img_url or not sub_url:
        raise RuntimeError("无法从 /x/web-interface/nav 获取 wbi keys")
    return _extract_key_from_url(img_url), _extract_key_from_url(sub_url)
