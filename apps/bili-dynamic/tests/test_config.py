# -*- coding: utf-8 -*-
"""配置模型测试。"""

import pytest

from config_model import Config


def test_minimal_config():
    cfg = Config.model_validate({})
    assert cfg.interval == 300
    assert cfg.keep_recent == 50
    assert cfg.watch_default_level == "L2"
    assert cfg.delivery.retry_interval == 60
    assert cfg.delivery.backlog_warn_seconds == 900
    assert cfg.self_check.enabled is True
    assert cfg.self_check.alert_cooldown == 86400


def test_watch_list_defaults():
    cfg = Config.model_validate({
        "watch_list": [{"mid": "12345"}]
    })
    assert len(cfg.watch_list) == 1
    entry = cfg.watch_list[0]
    assert entry.mid == "12345"
    assert entry.name == ""
    assert entry.level == "L2"
    assert entry.keywords == []
    assert entry.keywords_mode == "any"


def test_watch_list_accepts_dashboard_note():
    cfg = Config.model_validate({
        "watch_list": [{"mid": "12345", "note": "生日：8月24日"}]
    })
    assert cfg.watch_list[0].note == "生日：8月24日"


def test_watch_list_invalid_level():
    with pytest.raises(ValueError):
        Config.model_validate({
            "watch_list": [{"mid": "123", "level": "L4"}]
        })


def test_invalid_interval_type():
    with pytest.raises(ValueError):
        Config.model_validate({"interval": "not_a_number"})


def test_extra_fields_rejected():
    """拼错配置项必须显式失败，不能静默丢失。"""
    with pytest.raises(ValueError):
        Config.model_validate({"some_future_field": 123})


def test_duplicate_watch_mid_rejected():
    with pytest.raises(ValueError):
        Config.model_validate({"watch_list": [{"mid": "123"}, {"mid": "123"}]})


def test_invalid_regex_rejected():
    with pytest.raises(ValueError):
        Config.model_validate({
            "watch_list": [{"mid": "123", "keywords_mode": "regex", "keywords": ["["]}]
        })
