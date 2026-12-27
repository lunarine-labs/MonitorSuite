import time
from unittest.mock import patch

import bili_dynamic_watch as watch
from delivery_store import DeliveryStore
from tests.test_delivery_reliability import _cfg, _parsed
from tests.test_watchdog_health import _process
import watchdog


def test_partial_success_preserves_failed_target_streak():
    cycle = dict(watch_count=2, fetch_successes=1, fetch_failures=1,
                 targets={"123": dict(name="正常", ok=True), "456": dict(name="失败", ok=False, error_type="risk_control")})
    for _ in range(3):
        watch.write_health(cycle)
    health = watch._load_json(watch.HEALTH_PATH, {})
    assert health["consecutive_all_failed"] == 0
    assert health["targets"]["456"]["consecutive_failures"] == 3
    assert health["targets"]["123"]["last_success_ts"] > 0


def test_explicit_backfill_bypasses_age_filter_without_consuming_old_ids():
    item = dict(_parsed("old"), _pub_ts=int(time.time()) - 8 * 86400)
    seen = {"123": []}
    with patch.object(watch, "fetch_dynamics", return_value=[item]), \
            patch.object(watch, "parse_item", side_effect=lambda x: x), \
            patch.object(watch, "_ensure_buvid3"):
        assert watch.check_once(_cfg(), seen, None, push=False)[2] == 0
        assert "old" not in seen["123"]
        assert watch.check_once(_cfg(), seen, None, push=False, backfill=1)[2] == 1


def test_l3_ai_unavailable_is_queued_not_marked_skipped(tmp_path):
    cfg = _cfg()
    cfg["watch_list"][0]["level"] = "L3"
    notifier = watch.FeishuNotifier({"feishu": {"webhook": "https://example.invalid/hook"}})
    store = DeliveryStore(tmp_path / "delivery.db")
    seen = {"123": []}
    with patch.object(watch.requests, "post", side_effect=OSError("simulated delivery outage")) as post, \
            patch.object(watch, "fetch_dynamics", return_value=[_parsed("l3")]), \
            patch.object(watch, "parse_item", side_effect=lambda x: x), \
            patch.object(watch, "_ensure_buvid3"), patch.object(watch, "record_ai_feedback"):
        watch.check_once(cfg, seen, notifier, store=store, ai=None)
    post.assert_called_once()
    assert store.count_pending() == 1


def test_single_target_failure_or_delivery_backlog_alerts_without_restart():
    now = time.time()
    for extra in [dict(targets={"456": dict(name="坏目标", ok=False, consecutive_failures=3)}),
                  dict(delivery_pending_count=1, delivery_oldest_pending_age_sec=1000)]:
        health = dict(last_cycle_ts=now, last_success_fetch_ts=now, consecutive_all_failed=0, **extra)
        with patch.object(watchdog, "find_main_processes", return_value=[_process()]), \
                patch.object(watchdog, "read_heartbeat_age", return_value=1), \
                patch.object(watchdog, "load_health", return_value=health), \
                patch.object(watchdog, "send_watchdog_alert") as alert, \
                patch.object(watchdog, "kill_main") as kill:
            assert watchdog.check_once({}, "python")
            kill.assert_not_called()
            assert alert.call_args.kwargs["restarted"] is False
