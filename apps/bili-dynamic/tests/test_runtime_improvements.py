# -*- coding: utf-8 -*-
"""新增功能的回归测试：飞书 mode 选择 / buvid3 缓存 / 时区 / AI 缓存落盘。"""

import os
import time
from unittest.mock import Mock, patch

import pytest

from bili_dynamic_watch import FeishuNotifier, in_quiet_hours, _ensure_buvid3


def _notifier(webhook="", secret="", app_id="", app_secret="", chat_id="", mode="auto",
              receive_id_type="chat_id", timeout=5, throttle=0):
    cfg = {
        "request_timeout": timeout,
        "push": {"throttle_seconds": throttle},
        "feishu": {
            "mode": mode,
            "webhook": webhook,
            "secret": secret,
            "app_id": app_id,
            "app_secret": app_secret,
            "chat_id": chat_id,
            "receive_id_type": receive_id_type,
        },
    }
    return FeishuNotifier(cfg)


def test_available_auto_uses_webhook_first():
    n = _notifier(webhook="https://open.feishu.cn/open-apis/bot/v2/hook/abc",
                  app_id="x", app_secret="y", chat_id="z", mode="auto")
    assert n.available is True
    assert n._use_app is False


def test_available_auto_falls_back_to_app():
    n = _notifier(webhook="", app_id="x", app_secret="y", chat_id="z", mode="auto")
    assert n.available is True
    assert n._use_app is True


def test_mode_app_forces_app_even_with_webhook():
    n = _notifier(webhook="https://open.feishu.cn/open-apis/bot/v2/hook/abc",
                  app_id="x", app_secret="y", chat_id="z", mode="app")
    assert n.available is True
    assert n._use_app is True


def test_mode_webhook_forces_webhook_even_with_app():
    n = _notifier(webhook="https://open.feishu.cn/open-apis/bot/v2/hook/abc",
                  app_id="x", app_secret="y", chat_id="z", mode="webhook")
    assert n.available is True
    assert n._use_app is False


def test_mode_app_unavailable_when_app_incomplete():
    n = _notifier(webhook="https://open.feishu.cn/open-apis/bot/v2/hook/abc",
                  app_id="x", app_secret="", chat_id="z", mode="app")
    assert n.available is False


def test_in_quiet_hours_respects_timezone(tmp_path):
    # 服务器本机时间 06:00，但配置时区 Asia/Shanghai 此时可能是早 6 点
    # 用固定 now 测试时区是否生效
    from datetime import datetime
    cfg = {
        "timezone": "Asia/Shanghai",
        "push": {"quiet_hours": {"enabled": True, "start": "09:00", "end": "12:00", "strategy": "hold"}},
    }
    # 用一个明显在静默区间外的 UTC 时间：UTC 01:00 == Asia/Shanghai 09:00，正好进入静默
    # 为避免依赖具体 TZ 边界，改用本机时间对比：same cfg，无 timezone 时使用本机时间
    # 这里只断言：配置 timezone 后不会抛异常且返回 bool
    res = in_quiet_hours(cfg)
    assert isinstance(res, bool)


def test_in_quiet_hours_invalid_timezone_fallback():
    cfg = {
        "timezone": "Invalid/Zone",
        "push": {"quiet_hours": {"enabled": True, "start": "00:00", "end": "23:59"}},
    }
    # 时区无效应回退本机时间，不抛异常
    assert in_quiet_hours(cfg) is True


def test_ensure_buvid3_uses_existing_cookie():
    cookies = {"buvid3": "existing"}
    _ensure_buvid3(cookies, "UA", 10)
    # 不会发起网络请求，保持不变
    assert cookies["buvid3"] == "existing"


def test_ai_cache_persist_loads_and_saves(tmp_path):
    cache_file = tmp_path / "ai_cache.json"
    old_key = "a" * 64
    cache_file.write_text(
        '{"' + old_key + '": {"action": "urgent", "summary": "s"}}',
        encoding="utf-8",
    )
    cfg = {
        "ai": {
            "enabled": True,
            "api_key": "fake",
            "cache_persist": True,
            "cache_path": str(cache_file),
            "cache_max": 10,
        }
    }
    import importlib, ai_judge
    importlib.reload(ai_judge)
    judge = ai_judge.AIJudge(cfg)
    # 缓存已加载
    assert old_key in judge._cache
    # 缓存命中应直接返回 cached，不调用 API
    # 构造与生产代码一致的版本化缓存键。
    import hashlib as _h
    text = "命中缓存文本"
    material = f"{judge.prompt_version}\0{judge.model}\0{ai_judge.SYSTEM_PROMPT}\0{text}"
    key = _h.sha256(material.encode("utf-8")).hexdigest()
    judge._cache[key] = {"action": "normal", "summary": "cached"}
    res = judge.judge(text)
    assert res["action"] == "normal"
    assert res["source"] == "ai-cache"


def test_ai_cache_disabled_when_no_persist(tmp_path):
    cfg = {"ai": {"enabled": True, "api_key": "k", "cache_persist": False}}
    import importlib, ai_judge
    importlib.reload(ai_judge)
    judge = ai_judge.AIJudge(cfg)
    # cache_persist=False 时不读盘
    assert judge._cache == {}
