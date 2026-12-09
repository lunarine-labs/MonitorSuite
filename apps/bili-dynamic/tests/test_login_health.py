from unittest.mock import Mock
from types import SimpleNamespace

import pytest
import requests

import bili_dynamic_watch as watch


def response(payload):
    result = Mock(headers={"Content-Type": "application/json"})
    result.json.return_value = payload
    return result


@pytest.mark.parametrize("payload,ok,error", [
    ({"code": 0, "data": {"isLogin": True}}, True, ""),
    ({"code": -101, "data": {"isLogin": False, "wbi_img": {"img_url": "anonymous-keys"}}}, False, "auth"),
    ({"code": 0, "data": {"isLogin": False}}, False, "auth"),
    ({"code": -352}, None, "risk_control"),
])
def test_nav_distinguishes_login_from_public_wbi_keys(monkeypatch, payload, ok, error):
    get = Mock(return_value=response(payload))
    monkeypatch.setattr(watch, "http_get", get)
    state = watch.check_login_state({"cookies": {"SESSDATA": "fixture"}})
    assert state["ok"] is ok
    assert state["error_type"] == error
    assert get.call_count == 1
    assert get.call_args.args[-1] == {"max_attempts": 1}


def test_network_failure_is_unknown_not_expired(monkeypatch):
    monkeypatch.setattr(watch, "http_get", Mock(side_effect=requests.Timeout()))
    assert watch.check_login_state({"cookies": {"SESSDATA": "fixture"}})["ok"] is None


def test_352_is_risk_control_not_expired_cookie():
    with pytest.raises(watch.RiskControlError):
        watch._parse_feed_response(response({"code": -352, "message": "risk"}))


def test_confirmed_expiry_alerts_immediately_without_claiming_multiple_failures(monkeypatch):
    notifier = watch.FeishuNotifier({"feishu": {"mode": "app", "app_id": "fixture",
        "app_secret": "fixture", "chat_id": "fixture"}})
    send = Mock()
    monkeypatch.setattr(notifier, "send", send)
    cfg = {"cookie_alert": {"enabled": True, "threshold": 3, "cooldown": 21600}}
    watch.maybe_alert_cookie_expired(notifier, cfg, 1, confirmed=True)
    send.assert_called_once()
    assert "连续 3" not in str(send.call_args)
    watch.maybe_alert_cookie_expired(notifier, cfg, 2, confirmed=True)
    assert send.call_count == 1  # Existing cooldown still prevents spam.


def test_public_fetch_success_does_not_clear_expired_login_health():
    watch.write_health({"watch_count": 1, "fetch_successes": 1, "fetch_failures": 0,
        "auth_failed": True, "login_state": {"ok": False, "error_type": "auth"}})
    saved = watch._load_json(watch.HEALTH_PATH, {})
    assert saved["auth_failed"] is True
    assert saved["login_state"]["ok"] is False


def test_normal_loop_merges_nav_failure_after_successful_public_fetch(monkeypatch):
    reloader = Mock()
    reloader.reload_if_changed.return_value = None
    monkeypatch.setattr(watch, "_HotConfigReloader", Mock(return_value=reloader))
    monkeypatch.setattr(watch, "check_login_state", lambda cfg: {"ok": False, "error_type": "auth"})
    monkeypatch.setattr(watch, "flush_delivery_outbox", Mock())
    monkeypatch.setattr(watch, "maybe_run_daily_self_check", Mock())
    alert = Mock()
    monkeypatch.setattr(watch, "maybe_alert_cookie_expired", alert)
    monkeypatch.setattr(watch, "_wait_with_delivery_retries", Mock(side_effect=KeyboardInterrupt()))
    def public_fetch(*args, health, **kwargs):
        health.update(watch_count=1, fetch_successes=1, fetch_failures=0, auth_failed=False)
        return 0, False, 0
    monkeypatch.setattr(watch, "check_once", public_fetch)
    store = Mock()
    store.health_snapshot.return_value = {}
    with pytest.raises(KeyboardInterrupt):
        watch._run_loop({"interval": 600, "watch_list": [{}], 'cookies': {'SESSDATA': 'fixture'}}, {}, Mock(), Mock(),
                        SimpleNamespace(backfill=0), store)
    saved = watch._load_json(watch.HEALTH_PATH, {})
    assert saved["auth_failed"] is True
    assert saved["fetch_successes"] == 1
    alert.assert_called_once()
    assert alert.call_args.kwargs["confirmed"] is True
