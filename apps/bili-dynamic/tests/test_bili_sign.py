# -*- coding: utf-8 -*-
"""B 站 WBI 签名测试。"""

import re
from unittest.mock import Mock

import pytest
import requests

from bili_sign import get_wrid_wts, fetch_nav_keys


def test_get_wrid_wts_format():
    params = {"host_mid": "12345", "offset": ""}
    # 真实 img_key / sub_key 长度约为 32，测试用等长字符串
    img_key = "a" * 32
    sub_key = "b" * 32
    signed = get_wrid_wts(params, img_key, sub_key)
    assert "wts" in signed
    assert "w_rid" in signed
    assert re.fullmatch(r"[0-9a-f]{32}", signed["w_rid"])
    assert signed["wts"].isdigit()


def _mock_response(json_data, status_code=200):
    resp = Mock()
    resp.status_code = status_code
    resp.json.return_value = json_data
    resp.raise_for_status = Mock()
    return resp


def test_fetch_nav_keys_success(mocker):
    session = requests.Session()
    mocker.patch.object(
        session,
        "get",
        return_value=_mock_response({
            "data": {
                "wbi_img": {
                    "img_url": "https://i0.hdslb.com/bfs/wbi/abc.png",
                    "sub_url": "https://i0.hdslb.com/bfs/wbi/def.png",
                }
            }
        }),
    )
    img_key, sub_key = fetch_nav_keys(session)
    assert img_key == "abc"
    assert sub_key == "def"


def test_fetch_nav_keys_missing(mocker):
    session = requests.Session()
    mocker.patch.object(
        session,
        "get",
        return_value=_mock_response({"data": {}}),
    )
    with pytest.raises(RuntimeError):
        fetch_nav_keys(session)
