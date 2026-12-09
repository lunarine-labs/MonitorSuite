# -*- coding: utf-8 -*-
"""消息格式化测试。"""

from bili_dynamic_watch import _line_for_parsed, _detail_for_parsed


def _make_parsed(**kwargs):
    defaults = {
        "id_str": "1",
        "author_name": "UP",
        "desc_text": "",
        "major_title": "",
        "type_label": "投稿视频",
        "pub_time": "",
        "url": "https://t.bilibili.com/1",
        "bvid": "",
        "duration": "",
        "play": "",
        "tname": "",
        "pictures": [],
        "origin": None,
    }
    defaults.update(kwargs)
    return defaults


def test_line_without_origin():
    p = _make_parsed(major_title="测试标题", bvid="BV1xx")
    line = _line_for_parsed(p)
    assert "测试标题" in line
    assert "BV1xx" in line


def test_line_with_origin():
    origin = _make_parsed(
        author_name="原作者",
        type_label="图片动态",
        desc_text="这是一张很好看的图",
    )
    p = _make_parsed(desc_text="转发一下", origin=origin)
    line = _line_for_parsed(p)
    assert "转发一下" in line
    assert "原作者" in line
    assert "图片动态" in line


def test_detail_with_origin():
    origin = _make_parsed(
        author_name="原作者",
        type_label="专栏",
        major_title="原文标题",
        url="https://t.bilibili.com/2",
    )
    p = _make_parsed(desc_text="转发", origin=origin)
    lines = _detail_for_parsed(p, "备注名")
    text = "\n".join(lines)
    assert "转发原文" in text
    assert "原作者" in text
    assert "原文标题" in text
    assert "t.bilibili.com/2" in text
