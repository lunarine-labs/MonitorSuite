# -*- coding: utf-8 -*-

import time
from datetime import datetime
from unittest.mock import Mock, patch

import pytest

import bili_dynamic_watch as watch
from delivery_store import DeliveryStore


def _parsed(dynamic_id, author="UP"):
    return {
        "id_str": dynamic_id,
        "author_name": author,
        "desc_text": "正文",
        "major_title": "",
        "type": "DYNAMIC_TYPE_WORD",
        "type_label": "纯文字",
        "pub_time": "",
        "url": f"https://t.bilibili.com/{dynamic_id}",
        "bvid": "",
        "duration": "",
        "play": "",
        "tname": "",
        "pictures": [],
        "origin": None,
    }


def _cfg():
    return {
        "keep_recent": 50,
        "request_timeout": 10,
        "retry": {},
        "keywords_mode": "any",
        "watch_default_level": "L1",
        "watch_list": [{"mid": "123", "name": "测试", "level": "L1"}],
        "cookies": {"SESSDATA": "x"},
        "push": {"mode": "aggregate", "throttle_seconds": 0},
    }


def test_outbox_failure_is_retried_and_not_delivered(tmp_path):
    store = DeliveryStore(tmp_path / "delivery.db")
    item = _parsed("1")
    store.enqueue("测试", "UP", "normal", [item])
    notifier = watch.FeishuNotifier({
        "request_timeout": 1,
        "feishu": {"webhook": "https://example.invalid/hook"},
        "push": {"throttle_seconds": 0},
    })
    with patch.object(notifier, "send", side_effect=RuntimeError("network")):
        assert watch.flush_delivery_outbox(notifier, _cfg(), store) == 0
    assert store.count_pending() == 1
    assert store.pending() == []  # backoff prevents a hot retry loop


def test_aggregate_only_acknowledges_items_visible_in_successful_cards(tmp_path):
    store = DeliveryStore(tmp_path / "delivery.db")
    items = [_parsed(str(1000 + n)) for n in range(40)]
    for item in items:
        item["major_title"] = "long summary " * 50
    store.enqueue("测试", "UP", "normal", items)
    notifier = watch.FeishuNotifier({"feishu": {"webhook": "https://example.invalid"},
                                    "push": {"throttle_seconds": 0}})
    delivered = []
    failed = []

    def send(payload):
        content = payload["card"]["elements"][0]["content"]
        visible = [item["id_str"] for item in items if item["url"] in content]
        if delivered and not failed:
            failed.extend(visible)
            raise RuntimeError("injected failure")
        delivered.extend(visible)

    with patch.object(notifier, "send_payload", side_effect=send):
        acknowledged = watch.flush_delivery_outbox(notifier, _cfg(), store)
    assert failed and acknowledged == len(delivered)
    assert sorted(delivered + failed) == sorted(item["id_str"] for item in items)
    assert store.count_pending() == len(failed)


def test_outbox_health_snapshot_reports_backlog(tmp_path):
    store = DeliveryStore(tmp_path / "delivery.db")
    store.enqueue("测试", "主播", "normal", [_parsed("health-1")])
    store.mark_failed(["health-1"], "temporary error", base_delay=30)

    snapshot = store.health_snapshot(now=time.time() + 10)

    assert snapshot["delivery_pending_count"] == 1
    assert snapshot["delivery_due_count"] == 0
    assert snapshot["delivery_max_attempts"] == 1
    assert snapshot["delivery_oldest_pending_age_sec"] >= 10
    assert snapshot["last_delivery_success_ts"] == 0


def test_outbox_persists_end_to_end_timestamps(tmp_path):
    store = DeliveryStore(tmp_path / "delivery.db")
    parsed = _parsed("trace-1")
    parsed["_pub_ts"] = 1000
    parsed["_detected_at_ts"] = 1120.5

    store.enqueue("测试", "主播", "normal", [parsed])
    row = store.pending()[0]

    assert row["published_at"] == 1000
    assert row["detected_at"] == 1120.5
    assert row["created_at"] >= row["detected_at"]


def test_enqueue_delivery_uses_dynamic_id_for_robin_dedup(tmp_path):
    store = DeliveryStore(tmp_path / "delivery.db")
    relay = Mock()

    stored = watch.enqueue_delivery(
        store, "测试", "UP", "normal", [_parsed("dynamic-1")], relay_notify=relay,
    )

    assert stored == ["dynamic-1"]
    assert relay.call_args.args[2:] == (
        "bilibili-dynamic", "bilibili-dynamic:dynamic-1",
    )


def test_wait_retries_delivery_without_polling_bilibili(tmp_path):
    store = DeliveryStore(tmp_path / "delivery.db")
    clock = {"now": 0.0}

    def fake_sleep(seconds):
        clock["now"] += seconds

    cfg = {"delivery": {"retry_interval": 60}}
    with patch.object(watch.time, "monotonic", side_effect=lambda: clock["now"]), \
         patch.object(watch.time, "sleep", side_effect=fake_sleep), \
         patch.object(watch, "flush_delivery_outbox", return_value=0) as flush, \
         patch.object(watch, "refresh_delivery_health") as refresh, \
         patch.object(watch, "write_heartbeat") as heartbeat:
        watch._wait_with_delivery_retries(130, Mock(), cfg, store)

    assert flush.call_count == 2
    assert refresh.call_count == 2
    assert heartbeat.call_count == 2


def test_daily_self_check_is_silent_and_runs_once_per_day(tmp_path):
    store = DeliveryStore(tmp_path / "delivery.db")
    cfg = {
        "self_check": {"enabled": True, "alert_cooldown": 86400},
        "push": {"throttle_seconds": 0},
        "request_timeout": 5,
        "feishu": {
            "mode": "webhook",
            "webhook": "https://open.feishu.cn/open-apis/bot/v2/hook/test",
        },
    }
    notifier = watch.FeishuNotifier(cfg)
    cycle_health = {"watch_count": 1, "fetch_successes": 1, "fetch_failures": 0}

    with patch.object(watch, "SELF_CHECK_PATH", tmp_path / "self_check.json"), \
         patch.object(notifier, "send") as send:
        first = watch.maybe_run_daily_self_check(
            cfg, cycle_health, notifier, store, now=datetime(2026, 8, 9, 12, 0),
        )
        second = watch.maybe_run_daily_self_check(
            cfg, {"watch_count": 1, "fetch_successes": 0, "fetch_failures": 1},
            notifier, store, now=datetime(2026, 8, 9, 18, 0),
        )

    assert first["ok"] is True
    assert first["checks"]["feishu"]["remote_verified"] is False
    assert second == first
    send.assert_not_called()


def test_outbox_marks_only_confirmed_group(tmp_path):
    store = DeliveryStore(tmp_path / "delivery.db")
    store.enqueue("A", "A", "normal", [_parsed("1", "A")])
    store.enqueue("B", "B", "normal", [_parsed("2", "B")])
    notifier = watch.FeishuNotifier({
        "request_timeout": 1,
        "feishu": {"webhook": "https://example.invalid/hook"},
        "push": {"throttle_seconds": 0},
    })
    with patch.object(notifier, "send", side_effect=[True, RuntimeError("fail")]):
        assert watch.flush_delivery_outbox(notifier, _cfg(), store) == 1
    assert store.count_pending() == 1


def test_check_once_queues_before_marking_seen(tmp_path):
    store = DeliveryStore(tmp_path / "delivery.db")
    notifier = watch.FeishuNotifier({
        "request_timeout": 1,
        "feishu": {"webhook": "https://example.invalid/hook"},
        "push": {"throttle_seconds": 0},
    })
    seen = {"123": []}
    with patch("bili_dynamic_watch.fetch_dynamics", return_value=[_parsed("1")]), \
         patch("bili_dynamic_watch.parse_item", side_effect=lambda item: item), \
         patch.object(notifier, "send", side_effect=RuntimeError("fail")):
        watch.check_once(_cfg(), seen, notifier, store=store)
    assert "1" in seen["123"]  # durable outbox makes this safe
    assert store.count_pending() == 1


def test_check_once_does_not_mark_seen_when_outbox_write_fails(tmp_path):
    store = DeliveryStore(tmp_path / "delivery.db")
    notifier = watch.FeishuNotifier({
        "request_timeout": 1,
        "feishu": {"webhook": "https://example.invalid/hook"},
        "push": {"throttle_seconds": 0},
    })
    seen = {"123": []}
    with patch("bili_dynamic_watch.fetch_dynamics", return_value=[_parsed("1")]), \
         patch("bili_dynamic_watch.parse_item", side_effect=lambda item: item), \
         patch.object(store, "enqueue", side_effect=OSError("disk full")):
        watch.check_once(_cfg(), seen, notifier, store=store)
    assert seen == {"123": []}
    assert store.count_pending() == 0


def test_dry_run_does_not_mutate_seen_or_outbox(tmp_path):
    store = DeliveryStore(tmp_path / "delivery.db")
    seen = {"123": []}
    notifier = Mock()
    with patch("bili_dynamic_watch.fetch_dynamics", return_value=[_parsed("1")]), \
         patch("bili_dynamic_watch.parse_item", side_effect=lambda item: item):
        watch.check_once(
            _cfg(), seen, notifier, push=False, store=store, record_seen=False,
        )
    assert seen == {"123": []}
    assert store.count_pending() == 0


def test_webhook_single_nonzero_code_is_failure():
    notifier = watch.FeishuNotifier({
        "request_timeout": 1,
        "feishu": {"webhook": "https://example.invalid/hook"},
        "push": {"throttle_seconds": 0},
    })
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"code": 19001, "msg": "bad request"}
    with patch("bili_dynamic_watch.requests.post", return_value=response):
        with pytest.raises(RuntimeError):
            notifier.send("title", ["body"])


def test_http_412_is_risk_control_not_cookie_expired():
    response = Mock(status_code=412)
    session = Mock()
    session.get.return_value = response
    with pytest.raises(watch.RiskControlError):
        watch.http_get("https://example.invalid", {}, {}, {}, 1, {}, session=session)

def test_receipt_precedes_throttle_for_next_send(monkeypatch):
    notifier = watch.FeishuNotifier({"feishu": {"webhook": "https://example.invalid"},
                                     "push": {"throttle_seconds": 12}})
    actions = []
    monkeypatch.setattr(notifier, "send_payload", lambda payload: actions.append("sent"))
    monkeypatch.setattr(watch.time, "monotonic", lambda: 10.)
    monkeypatch.setattr(watch.time, "sleep", lambda delay: actions.append(delay))
    assert notifier.send("first", ["one"])
    actions.append("receipt")
    assert notifier.send("next", ["two"])
    assert actions == ["sent", "receipt", 12., "sent"]
