# -*- coding: utf-8 -*-
"""check_once 核心逻辑测试。"""

from unittest.mock import Mock, patch

import pytest

from bili_dynamic_watch import check_once


def _make_parsed(id_str, desc="", major_title="", type_label="投稿视频", origin=None):
    return {
        "id_str": id_str,
        "author_name": "UP",
        "desc_text": desc,
        "major_title": major_title,
        "type_label": type_label,
        "pub_time": "",
        "url": f"https://t.bilibili.com/{id_str}",
        "bvid": "",
        "duration": "",
        "play": "",
        "tname": "",
        "pictures": [],
        "origin": origin,
    }


def test_backfill_respects_keywords():
    """回溯模式也要应用关键词过滤。"""
    cfg = {
        "interval": 300,
        "keep_recent": 50,
        "user_agent": "UA",
        "request_timeout": 10,
        "retry": {},
        "keywords_mode": "any",
        "watch_default_level": "L2",
        "watch_list": [{"mid": "123", "name": "测试", "keywords": ["关键"], "keywords_mode": "any"}],
        "cookies": {"SESSDATA": "x"},
        "push": {"mode": "aggregate", "throttle_seconds": 0},
        "ai": {"enabled": False},
    }
    seen = {}
    notifier = Mock()

    items = [
        _make_parsed("1", desc="包含关键词"),
        _make_parsed("2", desc="不包含"),
        _make_parsed("3", desc="包含关键"),
    ]

    with patch("bili_dynamic_watch.fetch_dynamics", return_value=items):
        with patch("bili_dynamic_watch.parse_item", side_effect=lambda x: x):
            pushed, _, total_new = check_once(cfg, seen, notifier, push=True, backfill=3, ai=None)

    # 只有 2 条命中关键词
    assert total_new == 2
