# -*- coding: utf-8 -*-
"""开播假动态跳过测试。"""

from unittest.mock import Mock, patch

from bili_dynamic_watch import check_once, LIVE_DYNAMIC_TYPES, _parse_single


def _make_raw(id_str, dyn_type="DYNAMIC_TYPE_AV", desc=""):
    return {
        "id_str": id_str,
        "type": dyn_type,
        "modules": {
            "module_author": {"name": "UP", "pub_ts": 0},
            "module_dynamic": {"desc": {"text": desc} if desc else None},
        },
    }


def test_parsed_has_raw_type():
    p = _parse_single(_make_raw("1", "DYNAMIC_TYPE_LIVE_RCMD"))
    assert p["type"] == "DYNAMIC_TYPE_LIVE_RCMD"
    assert p["type_label"] == "直播"


def test_skip_live_dynamics_default_true():
    """默认 skip_live_dynamics=true，直播动态应被过滤。"""
    cfg = {
        "interval": 300, "keep_recent": 50, "user_agent": "UA", "request_timeout": 10,
        "retry": {}, "keywords_mode": "any", "watch_default_level": "L1",
        "watch_list": [{"mid": "123", "name": "测试", "level": "L1"}],
        "cookies": {"SESSDATA": "x"},
        "push": {"mode": "aggregate", "throttle_seconds": 0},
        "ai": {"enabled": False},
        # 不写 skip_live_dynamics，默认 true
    }
    seen = {}
    notifier = Mock()
    items = [
        _make_raw("live-1", "DYNAMIC_TYPE_LIVE_RCMD", "开播啦"),
        _make_raw("av-1", "DYNAMIC_TYPE_AV", "新视频"),
    ]
    with patch("bili_dynamic_watch.fetch_dynamics", return_value=items):
        with patch("bili_dynamic_watch.parse_item", side_effect=lambda x: _parse_single(x)):
            pushed, _, total_new = check_once(cfg, seen, notifier, push=True, backfill=5, ai=None)
    # 只剩 1 条视频动态
    assert total_new == 1


def test_skip_live_dynamics_can_be_disabled_per_up():
    """单 UP 设 skip_live_dynamics=false 时，直播动态应保留。"""
    cfg = {
        "interval": 300, "keep_recent": 50, "user_agent": "UA", "request_timeout": 10,
        "retry": {}, "keywords_mode": "any", "watch_default_level": "L1",
        "watch_list": [{"mid": "123", "name": "测试", "level": "L1", "skip_live_dynamics": False}],
        "cookies": {"SESSDATA": "x"},
        "push": {"mode": "aggregate", "throttle_seconds": 0},
        "ai": {"enabled": False},
    }
    seen = {}
    notifier = Mock()
    items = [
        _make_raw("live-1", "DYNAMIC_TYPE_LIVE", "开播啦"),
    ]
    with patch("bili_dynamic_watch.fetch_dynamics", return_value=items):
        with patch("bili_dynamic_watch.parse_item", side_effect=lambda x: _parse_single(x)):
            pushed, _, total_new = check_once(cfg, seen, notifier, push=True, backfill=5, ai=None)
    assert total_new == 1