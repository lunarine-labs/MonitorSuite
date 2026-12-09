# -*- coding: utf-8 -*-
"""未知动态结构留样与已见动态编辑检测。"""

import json

from bili_dynamic_watch import (
    content_fingerprint,
    snapshot_unknown_dynamic_schema,
    track_dynamic_edits,
)


def _parsed(dynamic_id="100", text="原文"):
    return {
        "id_str": dynamic_id,
        "author_name": "测试UP",
        "desc_text": text,
        "major_title": "",
        "type": "DYNAMIC_TYPE_WORD",
        "url": f"https://t.bilibili.com/{dynamic_id}",
        "bvid": "",
        "duration": "",
        "play": "10",
        "tname": "",
        "pictures": [],
        "origin": None,
    }


def test_unknown_schema_snapshot_is_sanitized_and_idempotent(tmp_path):
    raw = {
        "id_str": "secret-id",
        "type": "DYNAMIC_TYPE_NEW_FEATURE",
        "modules": {"module_author": {"name": "不应落盘的昵称"}},
    }
    first = snapshot_unknown_dynamic_schema(raw, directory=tmp_path)
    second = snapshot_unknown_dynamic_schema(raw, directory=tmp_path)
    assert first == second
    assert len(list(tmp_path.glob("*.json"))) == 1
    text = first.read_text(encoding="utf-8")
    assert "不应落盘的昵称" not in text
    assert "secret-id" not in text
    assert json.loads(text)["dynamic_type"] == "DYNAMIC_TYPE_NEW_FEATURE"


def test_fingerprint_ignores_play_count_but_detects_content_edit():
    before = _parsed(text="原文")
    after_play = dict(before, play="99999")
    after_text = dict(before, desc_text="修改后的正文")
    assert content_fingerprint(before) == content_fingerprint(after_play)
    assert content_fingerprint(before) != content_fingerprint(after_text)


def test_edit_tracker_baselines_then_appends_real_change(tmp_path):
    fingerprints = {}
    history = tmp_path / "edited.jsonl"
    assert track_dynamic_edits("42", "测试", [_parsed()], fingerprints,
                               history_path=history) == []
    assert not history.exists()
    changes = track_dynamic_edits("42", "测试", [_parsed(text="已编辑")], fingerprints,
                                  history_path=history)
    assert len(changes) == 1
    saved = json.loads(history.read_text(encoding="utf-8").strip())
    assert saved["dynamic_id"] == "100"
    assert saved["current_content"]["desc_text"] == "已编辑"
