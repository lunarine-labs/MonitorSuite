from pathlib import Path

import pytest

import bili_dynamic_watch as watch
import watchdog


@pytest.fixture(autouse=True)
def isolate_runtime_files(tmp_path, monkeypatch):
    """No test may write into the scheduled monitor's production data directory."""
    monkeypatch.setattr(watch, "notify_robin_async", lambda *args, **kwargs: None)
    monkeypatch.setattr(watchdog, "notify_robin_async", lambda *args, **kwargs: None)
    monkeypatch.setattr(watch, '_anonymous_session', {})
    monkeypatch.setattr(watch, '_anonymous_reprobe_at', {})
    dynamic_root = tmp_path / "bili-dynamic"
    dynamic_root.mkdir()
    watch_paths = {
        "DATA_DIR": dynamic_root,
        "SEEN_PATH": dynamic_root / "seen.json",
        "CONTENT_FINGERPRINTS_PATH": dynamic_root / "content_fingerprints.json",
        "EDIT_HISTORY_PATH": dynamic_root / "edited_dynamics.jsonl",
        "UNKNOWN_SCHEMA_DIR": dynamic_root / "unknown_dynamic_schemas",
        "ALERT_PATH": dynamic_root / "alert_state.json",
        "PENDING_PATH": dynamic_root / "pending.json",
        "HEARTBEAT_PATH": dynamic_root / "heartbeat.txt",
        "LOCK_PATH": dynamic_root / "bili_watch.lock",
        "STATE_DB_PATH": dynamic_root / "delivery.db",
        "HEALTH_PATH": dynamic_root / "health.json",
        "SELF_CHECK_PATH": dynamic_root / "self_check.json",
        "BUVID_CACHE_PATH": dynamic_root / "buvid.json",
        "WBI_KEYS_CACHE_PATH": dynamic_root / "wbi_keys.json",
        "ANONYMOUS_CACHE_PATH": dynamic_root / "anonymous_session.json",
    }
    for name, path in watch_paths.items():
        monkeypatch.setattr(watch, name, path)

    watchdog_root = tmp_path / "bili-dynamic-watchdog"
    watchdog_root.mkdir()
    for name, filename in {
        "HEARTBEAT_PATH": "heartbeat.txt",
        "HEALTH_PATH": "health.json",
        "LOCK_PATH": "bili_watch.lock",
        "WATCHDOG_STATE": "watchdog_state.json",
        "WATCHDOG_LOCK_PATH": "watchdog.lock",
    }.items():
        monkeypatch.setattr(watchdog, name, Path(watchdog_root / filename))
