# -*- coding: utf-8 -*-
"""配置热加载不会因坏文件中断当前监控。"""

from pathlib import Path

import bili_dynamic_watch as watch
from bili_dynamic_watch import _HotConfigReloader


def test_encrypted_login_change_triggers_hot_reload_without_yaml_change(tmp_path, monkeypatch):
    path = tmp_path / 'config.yaml'
    path.write_text('interval: 600')
    revision = {'value': (1, 1)}
    monkeypatch.setattr(watch.bili_auth, 'store_revision', lambda: revision['value'])
    cfg = {'cookies_from_secure_store': True, 'cookies': {'SESSDATA': 'fixture-old'}}
    candidate = {'cookies_from_secure_store': True, 'cookies': {'SESSDATA': 'fixture-new'}}
    loader = _HotConfigReloader(cfg, path=path, loader=lambda: candidate)
    revision['value'] = (2, 2)
    assert loader.reload_if_changed() == candidate
    assert loader.reload_if_changed() is None


def _touch_with_new_size(path: Path, text: str):
    path.write_text(text, encoding="utf-8")


def test_hot_reload_publishes_valid_change(tmp_path):
    path = tmp_path / "config.yaml"
    _touch_with_new_size(path, "one")
    current = {"watch_list": [{"mid": "1"}], "interval": 600}
    candidate = {"watch_list": [{"mid": "1"}, {"mid": "2"}], "interval": 600}
    reloader = _HotConfigReloader(current, path=path, loader=lambda: candidate)

    _touch_with_new_size(path, "two-two")

    assert reloader.reload_if_changed() == candidate
    assert reloader.current_cfg == candidate
    assert reloader.reload_if_changed() is None


def test_hot_reload_keeps_last_good_config_after_validation_error(tmp_path):
    path = tmp_path / "config.yaml"
    _touch_with_new_size(path, "valid")
    current = {"watch_list": [{"mid": "1"}], "interval": 600}
    calls = 0

    def invalid_loader():
        nonlocal calls
        calls += 1
        raise ValueError("broken config")

    reloader = _HotConfigReloader(current, path=path, loader=invalid_loader)
    _touch_with_new_size(path, "invalid-config")

    assert reloader.reload_if_changed() is None
    assert reloader.current_cfg == current
    # The unchanged broken revision is not parsed and logged repeatedly.
    assert reloader.reload_if_changed() is None
    assert calls == 1


def test_wait_applies_reload_only_at_original_poll_boundary(monkeypatch):
    clock = {"now": 0.0}
    candidate = {"watch_list": [{"mid": "2"}], "interval": 600}

    class Reloader:
        calls = 0

        def reload_if_changed(self):
            self.calls += 1
            return candidate if self.calls == 1 else None

    monkeypatch.setattr(watch.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(watch.time, "sleep", lambda seconds: clock.__setitem__("now", clock["now"] + seconds))

    result = watch._wait_with_delivery_retries(
        5, notifier=None, cfg={"delivery": {"retry_interval": 60}},
        store=None, reloader=Reloader(),
    )

    assert result == candidate
    assert clock["now"] == 5.0
