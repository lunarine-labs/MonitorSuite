# -*- coding: utf-8 -*-
"""AI 输入上下文测试。"""

from bili_dynamic_watch import _build_ai_text


def _make_parsed(**kwargs):
    defaults = {
        "id_str": "1",
        "author_name": "UP主",
        "desc_text": "",
        "major_title": "",
        "type_label": "投稿视频",
        "pub_time": "",
        "url": "",
        "bvid": "",
        "duration": "",
        "play": "",
        "tname": "",
        "pictures": [],
        "origin": None,
    }
    defaults.update(kwargs)
    return defaults


def test_build_ai_text_with_title_and_desc():
    p = _make_parsed(
        author_name="测试UP",
        type_label="投稿视频",
        major_title="视频标题",
        desc_text="视频简介",
    )
    text = _build_ai_text(p)
    assert "测试UP" in text
    assert "视频标题" in text
    assert "视频简介" in text


def test_build_ai_text_forward():
    origin = _make_parsed(
        author_name="原作者",
        type_label="图片动态",
        desc_text="原文内容",
    )
    p = _make_parsed(desc_text="转发一下", origin=origin)
    text = _build_ai_text(p)
    assert "转发原文" in text
    assert "原作者" in text
    assert "原文内容" in text


def test_build_ai_text_empty():
    p = _make_parsed(author_name="", type_label="")
    assert _build_ai_text(p) == ""
