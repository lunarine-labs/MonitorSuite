# -*- coding: utf-8 -*-

from unittest.mock import patch

import ai_judge


def _judge(tmp_path, prompt_version):
    return ai_judge.AIJudge({
        "ai": {
            "enabled": True,
            "api_key": "fake",
            "cache_path": str(tmp_path / "cache.json"),
            "prompt_version": prompt_version,
        }
    })


def test_prompt_version_changes_cache_identity(tmp_path):
    first = _judge(tmp_path, "v1")
    with patch.object(first, "_call_api", return_value={
        "action": "urgent", "summary": "线下活动", "confidence": 0.9,
        "event": {"is_offline": True, "location": "上海"},
    }):
        assert first.judge("同一正文")["source"] == "ai"

    second = _judge(tmp_path, "v2")
    with patch.object(second, "_call_api", return_value={
        "action": "normal", "summary": "规则已更新", "confidence": 0.8,
        "event": {},
    }) as call:
        result = second.judge("同一正文")
    assert call.call_count == 1
    assert result["action"] == "normal"


def test_structured_result_is_bounded(tmp_path):
    judge = _judge(tmp_path, "v1")
    normalized = judge._normalize_result({
        "action": "urgent",
        "summary": "x" * 100,
        "confidence": 5,
        "event": {"is_offline": 1, "location": "上海"},
    })
    assert normalized["confidence"] == 1.0
    assert len(normalized["summary"]) == 50
    assert normalized["event"]["is_offline"] is True
