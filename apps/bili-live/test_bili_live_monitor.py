#!/usr/bin/env python3
"""bili_live_monitor 单元测试（纯标准库 unittest，零第三方依赖）。

覆盖重点：
  • LiveChecker.check() —— 各种接口响应组合下的判定（开播/未播/轮播/风控/网络断/降级）
  • 配置解析 config_from_file() —— 类型转换、feishu 段、mention_open_ids
  • FeishuNotifier._send_card 的卡片构造（@提醒/按钮的条件生成）

运行: python -m unittest test_bili_live_monitor -v
"""

import json
import os
import logging
import sys
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bili_live_monitor as blm

# 测试期间静音被测模块的日志（check() 会打 WARNING 到 stdout，干扰测试输出）
logging.disable(logging.CRITICAL)

# LiveMonitor creates its SessionRecorder from module-level paths. Redirect all
# mutable runtime files before any test constructs a monitor so unit tests can
# never append room 123 or other fixtures to the real APPDATA history.
_TEST_RUNTIME = tempfile.TemporaryDirectory(
    prefix="bili-live-tests-",
    ignore_cleanup_errors=True,
)
_TEST_RUNTIME_ROOT = Path(_TEST_RUNTIME.name)
for _name, _filename in {
    "LOCK_PATH": "monitor.lock",
    "COOLDOWN_FILE": "cooldown.json",
    "RATE_LIMIT_COUNTER_FILE": "rate_limit_counter.json",
    "STATE_FILE": "state.json",
    "HEARTBEAT_FILE": "heartbeat.json",
    "LOG_FILE": "monitor.log",
    "EVENTS_LOG_FILE": "events.log",
    "AUTO_OPEN_STATE_FILE": "auto_open_state.json",
    "SESSIONS_FILE": "sessions.jsonl",
    "NOTIFICATION_OUTBOX_FILE": "notification_outbox.json",
    "NOTIFICATION_FALLBACK_FILE": "notification_outbox_fallback.jsonl",
    "CRASH_HISTORY_FILE": "crash_history.json",
    "CRASH_CIRCUIT_FILE": "crash_circuit.json",
    "DANMAKU_LOG_FILE": "danmaku.log",
}.items():
    setattr(blm, _name, str(_TEST_RUNTIME_ROOT / _filename))


def tearDownModule():
    _TEST_RUNTIME.cleanup()


# ─── 测试替身 ───────────────────────────────────────

class TestRenewedStreamCookie(unittest.TestCase):
    def test_future_ffmpeg_headers_use_provider_without_restarting_capture(self):
        for cls in (blm.ReplayRecorder, blm.FullRecorder):
            recorder = cls.__new__(cls)
            recorder._cookie = 'fixture-old'
            recorder._cookie_provider = lambda: 'fixture-new'
            headers = recorder._stream_headers(123)
            self.assertIn('Cookie: fixture-new', headers)
            self.assertNotIn('fixture-old', headers)

    def test_extract_stream_uses_current_cookie(self):
        checker = blm.LiveChecker.__new__(blm.LiveChecker)
        checker._cooldown = mock.Mock()
        checker._cooldown.is_cooling_down.return_value = (False, 0)
        checker._client = mock.Mock(_timeout=1)
        checker._client.get_json.return_value = {'code': 0, 'data': {}}
        checker._first_stream_url = lambda data: 'fixture-stream'
        checker._cookie_provider = lambda: 'fixture-new'
        checker._stream_cookie = 'fixture-old'
        self.assertEqual(checker.extract_stream_url(123), 'fixture-stream')
        self.assertEqual(checker._client.get_json.call_args.kwargs['cookie'], 'fixture-new')

class StubCooldown:
    def allow_probe(self, interval=60):
        return False
    """不触发真实冷却的占位 CooldownManager。"""
    def __init__(self):
        self.triggered = []

    def is_cooling_down(self):
        return (False, 0.0)

    def trigger_cooldown(self, seconds, reason=""):
        self.triggered.append((seconds, reason))


class FakeHTTPClient:
    """按 URL 子串返回预设响应或抛异常的假 HTTP 客户端。

    responses: {url 子串: dict 响应} —— 命中则返回该 dict
    errors:    {url 子串: Exception} —— 命中则抛该异常
    """
    def __init__(self, responses=None, errors=None):
        self._responses = responses or {}
        self._errors = errors or {}
        self._timeout = 10  # LiveChecker 会读取 _timeout

    def get_json(self, url, params=None, retries=2, timeout=None, cookie=None):
        for key, exc in self._errors.items():
            if key in url:
                raise exc
        for key, resp in self._responses.items():
            if key in url:
                return resp
        raise AssertionError(f"FakeHTTPClient 未配置该 URL 的响应: {url}")


def make_checker(responses=None, errors=None, counter_file=None):
    client = FakeHTTPClient(responses=responses, errors=errors)
    cooldown = StubCooldown()
    checker = blm.LiveChecker(client, cooldown, counter_file=counter_file)
    return checker, cooldown


# URL 子串常量（与 LiveChecker.API_ENDPOINTS 对应）
URL_INFO = "Room/get_info"      # room_info_v2（权威）
URL_INIT = "Room/room_init"     # room_init（权威）
URL_PLAY = "getRoomPlayInfo"    # room_play_info（非权威）


def ok(live_status, title="标题", area="分区", online=100, room_id=123):
    """构造一个权威接口的成功响应（带 live_status）。"""
    return {"code": 0, "data": {
        "live_status": live_status, "title": title,
        "area_name": area, "online": online, "room_id": room_id,
    }}


class TestLiveCheckerCheck(unittest.TestCase):
    def setUp(self):
        # 每个测试用独立临时计数器文件，避免互相污染
        self._tmp = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
        self._tmp.close()
        self.counter_file = self._tmp.name

    def tearDown(self):
        try:
            Path(self.counter_file).unlink()
        except OSError:
            pass

    def test_live(self):
        checker, _ = make_checker(responses={
            URL_INFO: ok(1), URL_INIT: ok(1), URL_PLAY: {"code": 0, "data": {}},
        }, counter_file=self.counter_file)
        res, status = checker.check(123)
        self.assertEqual(res, blm.CheckResult.LIVE)
        self.assertTrue(status.is_live)
        self.assertEqual(status.title, "标题")

    def test_not_live(self):
        checker, _ = make_checker(responses={
            URL_INFO: ok(0), URL_INIT: ok(0), URL_PLAY: {"code": 0, "data": {}},
        }, counter_file=self.counter_file)
        res, status = checker.check(123)
        self.assertEqual(res, blm.CheckResult.NOT_LIVE)
        self.assertFalse(status.is_live)

    def test_round(self):
        checker, _ = make_checker(responses={
            URL_INFO: ok(2), URL_INIT: ok(2), URL_PLAY: {"code": 0, "data": {}},
        }, counter_file=self.counter_file)
        res, status = checker.check(123)
        self.assertEqual(res, blm.CheckResult.ROUND)

    def test_all_rate_limited_triggers_cooldown_on_threshold(self):
        # 所有接口业务层风控(-412)：连续 3 次应触发冷却
        checker, cooldown = make_checker(responses={
            URL_INFO: {"code": -412}, URL_INIT: {"code": -412}, URL_PLAY: {"code": -412},
        }, counter_file=self.counter_file)
        for _ in range(blm.LiveChecker.ALL_RL_TRIGGER_THRESHOLD):
            res, _ = checker.check(123)
            self.assertEqual(res, blm.CheckResult.RATE_LIMITED)
        self.assertEqual(len(cooldown.triggered), 1)

    def test_network_down_when_all_endpoints_unreachable(self):
        # 所有接口都网络层异常 → NETWORK_DOWN
        err = urllib.error.URLError("connection refused")
        checker, _ = make_checker(errors={
            URL_INFO: err, URL_INIT: err, URL_PLAY: err,
        }, counter_file=self.counter_file)
        res, status = checker.check(123)
        self.assertEqual(res, blm.CheckResult.NETWORK_DOWN)
        self.assertIsNone(status)

    def test_falls_back_to_room_init_when_primary_bad_code(self):
        # room_info_v2 返回异常 code，但 room_init 权威成功 → 用 room_init 结果
        checker, _ = make_checker(responses={
            URL_INFO: {"code": 19002000, "data": None},
            URL_INIT: ok(1), URL_PLAY: {"code": 0, "data": {}},
        }, counter_file=self.counter_file)
        res, status = checker.check(123)
        self.assertEqual(res, blm.CheckResult.LIVE)

    def test_no_data_when_only_empty(self):
        # 唯一非风控结果是 EMPTY_DATA → NO_DATA
        checker, _ = make_checker(responses={
            URL_INFO: {"code": 0, "data": None},
            URL_INIT: {"code": 0, "data": None},
            URL_PLAY: {"code": 0, "data": None},
        }, counter_file=self.counter_file)
        res, status = checker.check(123)
        self.assertEqual(res, blm.CheckResult.NO_DATA)

    def test_cooling_down_short_circuits(self):
        # 已处于冷却中 → 直接返回 RATE_LIMITED，不发请求
        client = FakeHTTPClient(responses={})  # 无任何响应；若被调用会 AssertionError
        cooldown = StubCooldown()
        cooldown.is_cooling_down = lambda: (True, 120.0)
        checker = blm.LiveChecker(client, cooldown, counter_file=self.counter_file)
        res, status = checker.check(123)
        self.assertEqual(res, blm.CheckResult.RATE_LIMITED)

    def test_cooling_recovery_probe_can_clear_cooldown(self):
        checker, cooldown = make_checker(responses={URL_INFO: ok(1), URL_INIT: ok(1)}, counter_file=self.counter_file)
        cooldown.is_cooling_down = lambda: (True, 120)
        cooldown.allow_probe = lambda interval: True
        cooldown.clear_cooldown = mock.Mock()
        with mock.patch.object(checker, "_call_single_api", wraps=checker._call_single_api) as calls:
            self.assertEqual(checker.check(123)[0], blm.CheckResult.LIVE)
            self.assertEqual([c.args[0]["name"] for c in calls.call_args_list], ["room_info_v2", "room_init"])
        cooldown.clear_cooldown.assert_called_once()

    def test_uncertain_responses_preserve_last_state(self):
        for data in ({}, {"live_status": 3}, {"live_time": 1796220000}, {"live_status": None}, []):
            with self.subTest(data=data):
                reply = {"code": 0, "data": data}
                checker, _ = make_checker({URL_INFO: reply, URL_INIT: reply}, counter_file=self.counter_file)
                self.assertEqual(checker.check(123)[0], blm.CheckResult.NO_DATA)

    def test_round_conflict_requires_explicit_state(self):
        for play, expected in [(ok(2), blm.CheckResult.ROUND), (ok(0), blm.CheckResult.NOT_LIVE),
                               ({"code": 0, "data": {}}, blm.CheckResult.NO_DATA)]:
            with self.subTest(play=play):
                checker, _ = make_checker({URL_INFO: ok(0), URL_INIT: ok(2), URL_PLAY: play},
                                          counter_file=self.counter_file)
                self.assertEqual(checker.check(123)[0], expected)

    def test_live_start_timestamp_can_be_observed_from_second_authority(self):
        import time
        secondary = ok(1)
        secondary["data"]["live_time"] = int(time.time()) - 10
        checker, _ = make_checker({URL_INFO: ok(1), URL_INIT: secondary}, counter_file=self.counter_file)
        _, status = checker.check(123)
        self.assertEqual(status.observed_platform_started_at, secondary["data"]["live_time"])
        self.assertIsNone(status.platform_started_at)

    def test_history_uses_only_matching_avc_quality(self):
        flv = "https://example.invalid/live.flv"
        hls = "https://example.invalid/live.m3u8"
        def variant(protocol, url, qn):
            return {"format_name": protocol, "codec": [
                {"codec_name": "avc", "current_qn": qn, "url_list": [url]}]}
        flv_format, hls_format = variant("flv", flv, 10000), variant("fmp4", hls, 10000)
        source = {"playurl_info": {"playurl": {"stream": [{"format": [hls_format, flv_format]}]}}}
        self.assertEqual(blm.LiveChecker._first_stream_url(source), flv)
        self.assertEqual(blm.LiveChecker._first_stream_url(source, prefer_history=True), hls)
        hls_format["codec"][0]["current_qn"] = 400
        self.assertEqual(blm.LiveChecker._first_stream_url(source, prefer_history=True), flv)

    def test_conflicting_sources_do_not_silently_pick_first_if_confirmation_fails(self):
        checker, _ = make_checker(responses={URL_INFO: ok(1), URL_INIT: ok(0), URL_PLAY: {"code": -412}},
                                  counter_file=self.counter_file)
        self.assertEqual(checker.check(123)[0], blm.CheckResult.NO_DATA)

    def test_three_rooms_once_is_not_three_failed_rounds(self):
        checker, cooldown = make_checker(responses={URL_INFO: {"code": -412}, URL_INIT: {"code": -412}},
                                         counter_file=self.counter_file)
        for room in (123, 456, 789):
            checker.check(room)
        self.assertEqual(cooldown.triggered, [])


class TestHasPlayurl(unittest.TestCase):
    def test_true_when_url_present(self):
        data = {"playurl_info": {"playurl": {"stream": [
            {"format": [{"codec": [{"url_list": ["https://x.flv"]}]}]}
        ]}}}
        self.assertTrue(blm.LiveChecker._has_playurl(data))

    def test_false_when_empty(self):
        self.assertFalse(blm.LiveChecker._has_playurl({"playurl_info": None}))
        self.assertFalse(blm.LiveChecker._has_playurl({}))
        self.assertFalse(blm.LiveChecker._has_playurl(
            {"playurl_info": {"playurl": {"stream": []}}}))

    def test_true_for_current_base_url_and_url_info_schema(self):
        data = {"playurl_info": {"playurl": {"stream": [{"format": [{"codec": [{
            "base_url": "/live/test.flv?stream=1",
            "url_info": [{"host": "https://cn-live.example.com", "extra": "&token=x"}],
        }]}]}]}}}
        self.assertTrue(blm.LiveChecker._has_playurl(data))


class TestConfigParsing(unittest.TestCase):
    def _write_config(self, data: dict) -> str:
        tmp = tempfile.NamedTemporaryFile(suffix=".json", delete=False, mode="w", encoding="utf-8")
        json.dump(data, tmp)
        tmp.close()
        self.addCleanup(lambda: Path(tmp.name).unlink(missing_ok=True))
        return tmp.name

    def test_rooms_as_list(self):
        path = self._write_config({"rooms": [111, 222], "interval": 90})
        cfg = blm.config_from_file(path)
        self.assertEqual(cfg.room_ids, [111, 222])
        self.assertEqual(cfg.interval, 90)

    def test_rooms_as_csv_string(self):
        path = self._write_config({"rooms": "111, 222, abc"})
        cfg = blm.config_from_file(path)
        # 非数字 abc 被过滤
        self.assertEqual(cfg.room_ids, [111, 222])

    def test_bool_fields(self):
        path = self._write_config({
            "rooms": [1], "notify_on_start": False,
            "auto_open": "yes", "local_notify": 0,
        })
        cfg = blm.config_from_file(path)
        self.assertFalse(cfg.notify_on_start)
        self.assertTrue(cfg.auto_open)       # "yes" → True
        self.assertFalse(cfg.local_notify)   # 0 → False

    def test_feishu_block_and_mentions(self):
        path = self._write_config({
            "rooms": [1],
            "feishu": {
                "app_id": "cli_x", "app_secret": "sec", "chat_id": "oc_x",
                "mention_open_ids": ["ou_a", "ou_b"],
            },
        })
        cfg = blm.config_from_file(path)
        self.assertEqual(cfg.app_id, "cli_x")
        self.assertEqual(cfg.chat_id, "oc_x")
        self.assertEqual(cfg.mention_open_ids, ["ou_a", "ou_b"])

    def test_mention_open_ids_csv(self):
        path = self._write_config({
            "rooms": [1], "feishu": {"mention_open_ids": "ou_a, ou_b"},
        })
        cfg = blm.config_from_file(path)
        self.assertEqual(cfg.mention_open_ids, ["ou_a", "ou_b"])

    def test_missing_file_returns_defaults(self):
        cfg = blm.config_from_file("C:/nonexistent/nope.json")
        self.assertEqual(cfg.room_ids, [])
        self.assertEqual(cfg.interval, 60)


class TestFeishuCard(unittest.TestCase):
    """验证 _send_card 构造的卡片：@提醒/按钮按条件生成。
    通过 mock urlopen 截获请求体，不发真实网络请求。"""

    def _capture_card(self, content, mention_open_ids):
        notifier = blm.FeishuNotifier(
            app_id="cli_x", app_secret="sec", chat_id="oc_x",
            mention_open_ids=mention_open_ids,
        )
        notifier._get_token = lambda: "fake_token"
        captured = {}

        class FakeResp:
            def __init__(self, payload):
                self._payload = payload
            def read(self):
                return json.dumps(self._payload).encode("utf-8")
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        def fake_urlopen(req, timeout=None):
            body = json.loads(req.data.decode("utf-8"))
            # 第一个请求是发消息；记录其 card content
            if "urgent_app" not in req.full_url:
                captured["card"] = json.loads(body["content"])
                return FakeResp({"code": 0, "data": {"message_id": "om_1"}})
            captured["urgent_body"] = body
            return FakeResp({"code": 0, "data": {}})

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            notifier._send_card("标题", content)
        return captured

    def test_button_present_when_url_in_content(self):
        cap = self._capture_card(
            "**房间号**: 123\n**链接**: [打开直播间](https://live.bilibili.com/123)",
            ["ou_a"],
        )
        elements = cap["card"]["elements"]
        # 有 div + action 两个元素
        tags = [e["tag"] for e in elements]
        self.assertIn("action", tags)
        # @提醒前缀存在
        div = next(e for e in elements if e["tag"] == "div")
        self.assertIn("<at id=ou_a></at>", div["text"]["content"])

    def test_button_absent_when_no_url(self):
        cap = self._capture_card("**状态**: 网络已恢复，无房间链接", ["ou_a"])
        tags = [e["tag"] for e in cap["card"]["elements"]]
        self.assertNotIn("action", tags)  # 没链接 → 不加按钮

    def test_no_mention_when_open_ids_empty(self):
        cap = self._capture_card(
            "**链接**: [打开直播间](https://live.bilibili.com/123)", [],
        )
        div = next(e for e in cap["card"]["elements"] if e["tag"] == "div")
        self.assertNotIn("<at", div["text"]["content"])  # 无 open_id → 不 @
        # 无 open_id → 不发加急
        self.assertNotIn("urgent_body", cap)


class FakeNotifier:
    """记录 send_alert 调用的假飞书通知器，用于断言状态机发了哪些通知。"""
    def __init__(self):
        self.alerts = []  # [(title, dedup_key)]
        self.contents = []
        self.is_configured = True

    def send_alert(self, title, content, dedup_key=""):
        self.alerts.append((title, dedup_key))
        self.contents.append(content)
        return True

    def reset_dedup(self, key):
        pass

    def titles(self):
        return [t for t, _ in self.alerts]


def make_monitor(room_id=123, **kwargs):
    """构造一个使用临时 state 文件、假通知器、关掉自动打开/本地通知的 LiveMonitor。"""
    tmp_state = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
    tmp_state.close()
    tmp_hb = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
    tmp_hb.close()
    monitor = blm.LiveMonitor(
        room_ids=[room_id], interval=60,
        auto_open=False, local_notify=False,
        state_file=tmp_state.name, heartbeat_file=tmp_hb.name,
        **kwargs,
    )
    monitor._notifier = FakeNotifier()
    return monitor, tmp_state.name, tmp_hb.name


class TestHandleResultStateMachine(unittest.TestCase):
    """覆盖 _handle_result 状态机：开播/下播/轮播/重开/时长。"""

    def setUp(self):
        self.monitor, self._sf, self._hb = make_monitor()
        self.rs = self.monitor._rooms[123]
        self.notifier = self.monitor._notifier

    def tearDown(self):
        for p in (self._sf, self._hb):
            Path(p).unlink(missing_ok=True)

    def _feed(self, result, is_live=None, title="标题", area="分区", streamer_name=""):
        if is_live is None:
            is_live = (result == blm.CheckResult.LIVE)
        live_status = {blm.CheckResult.LIVE: 1, blm.CheckResult.NOT_LIVE: 0,
                       blm.CheckResult.ROUND: 2}.get(result)
        status = blm.LiveStatus(is_live=is_live, live_status=live_status,
                                title=title, area_name=area, room_id=123,
                                streamer_name=streamer_name)
        self.monitor._handle_result(self.rs, result, status)

    def test_slow_capture_does_not_block_alert_or_schedule_twice(self):
        from concurrent.futures import ThreadPoolExecutor
        entered, release = threading.Event(), threading.Event()
        self.monitor._record_rooms.add(123)
        self.monitor._full_recorder = mock.Mock()
        self.monitor._full_recorder.is_healthy.return_value = False
        self.monitor._live_alerts = mock.Mock()
        self.notifier.live_channels = lambda: ['robin']
        submitted = self.monitor._live_alerts.submit
        def slow_start(*args):
            self.assertTrue(submitted.called)
            entered.set()
            release.wait(3)
        with ThreadPoolExecutor(max_workers=1) as pool:
            self.monitor._capture_pool = pool
            with mock.patch.object(self.monitor, '_start_full_record', side_effect=slow_start) as start:
                try:
                    self._feed(blm.CheckResult.NOT_LIVE)
                    self._feed(blm.CheckResult.LIVE)
                    self.assertTrue(entered.wait(2))
                    self._feed(blm.CheckResult.LIVE)
                    self.assertTrue(self.monitor._capture_pending(123))
                    self.monitor._write_heartbeat_snapshot({123: (blm.CheckResult.RATE_LIMITED, None)})
                    state = json.loads(Path(self._hb).read_text('utf-8'))['room_states']['123']
                    self.assertFalse(state['active'])
                    self.assertTrue(state['recording'])
                    submitted.assert_called_once()
                    start.assert_called_once()
                finally:
                    release.set()

    def test_socket_live_hint_is_coalesced_and_requires_http_confirmation(self):
        from concurrent.futures import Future
        m = self.monitor
        m._running = True
        m._event_observer_room = 123
        m._capture_trace = mock.Mock()
        m._check_pool = mock.Mock()
        m._checker = mock.Mock()
        self._feed(blm.CheckResult.NOT_LIVE)
        hint = blm.LiveEventObserver(123, 123, m._capture_trace, m._logger, m._live_hint.set)
        hint._dispatch('{"cmd":"PREPARING"}')
        m._service_live_hint(58)
        m._check_pool.submit.assert_not_called()
        first = Future()
        m._check_pool.submit.return_value = first
        for _ in range(3):
            hint._dispatch('{"cmd":"LIVE"}')
            m._service_live_hint(50)
        self.assertFalse(self.rs.last_live_state)
        m._check_pool.submit.assert_called_once_with(m._checker.check, 123)
        first.set_result((blm.CheckResult.NOT_LIVE, None))
        m._service_live_hint(48)
        hint._dispatch('{"cmd":"LIVE"}')
        m._service_live_hint(47)
        self.assertFalse(self.rs.last_live_state)
        self.assertEqual(m._check_pool.submit.call_count, 1)
        m._hint_after = 0
        confirmed = Future()
        m._check_pool.submit.return_value = confirmed
        hint._dispatch('{"cmd":"LIVE"}')
        m._service_live_hint(44)
        confirmed.set_result((blm.CheckResult.LIVE, blm.LiveStatus(is_live=True, live_status=1, room_id=123)))
        m._service_live_hint(43)
        self.assertTrue(self.rs.last_live_state)
        self.assertTrue(json.loads(Path(self._hb).read_text('utf8'))['room_states']['123']['active'])
        self.assertEqual(m._check_pool.submit.call_count, 2)

    def test_fast_recovery_is_bounded_and_never_creates_a_second_writer(self):
        from concurrent.futures import ThreadPoolExecutor
        m = self.monitor
        m._record_rooms = {123}
        m._confirmed_capture_rooms.add(123)
        m._running = True
        rec = m._full_recorder = mock.Mock(_space_blocked=False, available=True)
        rec.sample_storage.return_value = dict(low=False, blocked=False)
        rec.needs_attention.return_value = True
        rec.is_healthy.return_value = False
        rec.start.return_value = False
        m._checker = mock.Mock()
        m._checker.resolve_streamer_name.return_value = 'fixture'
        m._live_alerts = mock.Mock()
        m._notifier = mock.Mock()
        with ThreadPoolExecutor(max_workers=1) as pool, mock.patch.object(blm.time, 'monotonic', return_value=100) as clock:
            m._capture_pool = pool
            for now, expected in [(100,1),(101,1),(103,2),(105,2),(109,3)]:
                clock.return_value = now
                m._service_captures()
                m._capture_starts[123].result(timeout=5)
                self.assertEqual(rec.start.call_count, expected)
            m._live_alerts.submit.assert_called_once()
            clock.return_value = 190
            m._net_is_down = True
            m._service_captures()
            m._net_is_down = False
            m._confirmed_capture_rooms.clear()
            m._service_captures()
            self.assertEqual(rec.start.call_count, 3)
            m._confirmed_capture_rooms.add(123)
            rec.start.return_value = True
            m._service_captures()
            m._capture_starts[123].result(timeout=5)
            self.assertEqual(rec.start.call_count, 4)
            rec.needs_attention.return_value = False
            clock.return_value = 260
            m._service_captures()
            self.assertNotIn(123, m._capture_retry)
            self.assertEqual(rec.start.call_count, 4)

    def test_heartbeat_tracks_media_and_packaging_without_refreshing_the_http_probe(self):
        monitor = self.monitor
        monitor._record_rooms = {123}
        rec = monitor._full_recorder = blm.FullRecorder(enabled=False)
        proc = mock.Mock()
        proc.poll.return_value = None
        rec._recs[123] = {"proc": proc, "progress": {}}
        monitor._write_heartbeat_snapshot({123: (blm.CheckResult.LIVE, None)})
        def read():
            doc = json.loads(Path(self._hb).read_text(encoding="utf-8"))
            return doc, doc["room_states"]["123"]
        initial, room = read()
        self.assertFalse(room["recording"])
        self.assertTrue(room["capture_start_pending"])
        rec._recs[123]["progress"]["media_us"] = 1000000
        monitor._refresh_capture_flags()
        current, live = read()
        self.assertTrue(live["recording"])
        self.assertFalse(live["capture_start_pending"])
        self.assertEqual(initial["last_check_ts"], current["last_check_ts"])
        self.assertEqual(room["checked_at_ts"], live["checked_at_ts"])
        with mock.patch.object(blm, "atomic_write_json") as save:
            monitor._refresh_capture_flags()
            save.assert_not_called()
        proc.poll.return_value = 0
        rec._package_running = True
        monitor._refresh_capture_flags()
        done, room = read()
        self.assertFalse(room["recording"])
        self.assertTrue(done["packaging"])
        self.assertEqual(done["last_check_ts"], initial["last_check_ts"])
        rec._package_running = False
        monitor._refresh_capture_flags()
        self.assertFalse(read()[0]["packaging"])

    def test_live_eof_waits_for_room_confirmation_before_warning_about_restart(self):
        m = self.monitor
        m._running = True
        m._record_rooms = {123}
        rec = m._full_recorder = blm.FullRecorder(enabled=False)
        rec._enabled = True
        rec._sessions[123] = {"segments": [dict(last_media_ts=120), {}, {}]}
        m._checker = mock.Mock()
        m._checker.resolve_streamer_name.return_value = "fixture"
        m._live_alerts = mock.Mock()
        m._notifier = mock.Mock()
        m._capture_retry[123] = (4, 0)
        with mock.patch.object(rec, "start", return_value=False) as start:
            m._rooms[123].last_live_ts = 100
            m._start_full_record(123)
            m._live_alerts.submit.assert_not_called()
            m._rooms[123].last_live_ts = 140
            m._start_full_record(123)
            m._live_alerts.submit.assert_called_once()
            self.assertEqual(start.call_count, 2)

    def test_package_notice_counts_only_existing_nonempty_sources(self):
        m = self.monitor
        m._live_alerts = mock.Mock()
        m._notifier = mock.Mock()
        with tempfile.TemporaryDirectory() as d:
            good = Path(d) / "good.flv"
            good.write_bytes(b'bytes')
            m._report_package_problem({"session_id":"fixture","room_id":123,"package":{"status":"failed"},
                "segments":[{"path":str(good)},{"path":str(Path(d)/"missing.flv")},{}]})
            text = m._live_alerts.submit.call_args.args[1]["content"]
            self.assertIn("现有非空文件 1，原路径缺失或为空 1，未核实 1", text)

    def test_start_failure_then_end_is_one_recap_per_failed_channel(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "events.db"
            calls = []
            def deliver(item):
                calls.append((item["channel"], item.get("kind", "start"), item))
                return item["channel"] == "robin" or item.get("kind") == "missed"
            def queue():
                return blm.LiveAlertQueue(path, deliver, self.monitor._logger.warning,
                                          inspect_start=self.monitor._inspect_pending_start)
            self.monitor._live_alerts = queue()
            self.notifier.live_channels = lambda: ["robin", "feishu"]
            self._feed(blm.CheckResult.NOT_LIVE)
            self._feed(blm.CheckResult.LIVE)
            self.monitor._live_alerts.flush()
            self._feed(blm.CheckResult.ROUND)
            self._feed(blm.CheckResult.NOT_LIVE)
            self.monitor._live_alerts = queue()  # End and pending start survive a restart.
            self.monitor._live_alerts.flush()
            self.monitor._live_alerts.flush()
            self.assertEqual([kind for ch, kind, _ in calls if ch == "feishu"], ["start", "missed"])
            self.assertEqual([kind for ch, kind, _ in calls if ch == "robin"], ["start", "end"])
            recap = next(msg for _, kind, msg in calls if kind == "missed")
            self.assertIn("已结束", recap["title"])
            self.assertIn("检测到开播", recap["content"])
            self.assertIn("检测到下播", recap["content"])
            self.assertEqual(self.monitor._live_alerts.store.pending_count(), 0)

    def test_restart_holds_old_start_until_room_has_confirmed_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = mock.Mock(return_value=True)
            q = blm.LiveAlertQueue(Path(tmp) / "events.db", output, self.monitor._logger.warning,
                                   inspect_start=self.monitor._inspect_pending_start)
            self.monitor._live_alerts = q
            q.submit("bili-live:123:1700000100.0", {"title": "开播了", "content": "旧消息"}, ["feishu"])
            q.flush()
            output.assert_not_called()
            self._feed(blm.CheckResult.NOT_LIVE)
            with q.store._connect() as conn:
                conn.execute("UPDATE relay_outbox SET available_at=0")
            q.flush()
            q.flush()
            output.assert_called_once()
            self.assertEqual(output.call_args.args[0]["kind"], "missed")

    def test_end_waits_for_inflight_start_outcome(self):
        for accepted in (True, False):
            with self.subTest(accepted=accepted), tempfile.TemporaryDirectory() as tmp:
                entered, release, finished = threading.Event(), threading.Event(), threading.Event()
                kinds = []
                def deliver(item):
                    kind = item.get("kind", "start")
                    kinds.append(kind)
                    if kind == "start":
                        entered.set()
                        release.wait(5)
                        return accepted
                    finished.set()
                    return True
                q = blm.LiveAlertQueue(Path(tmp) / "alerts.db", deliver, self.monitor._logger.warning,
                                       inspect_start=lambda _: True)
                q.start()
                try:
                    q.submit("one", {"title": "start"}, ["feishu"])
                    self.assertTrue(entered.wait(3))
                    q.finish_session("one", {"title": "end", "missed_title": "recap"}, ["feishu"])
                    self.assertFalse(finished.is_set())
                    release.set()
                    self.assertTrue(finished.wait(3))
                finally:
                    release.set()
                    q.stop()
                self.assertEqual(kinds, ["start", "end" if accepted else "missed"])

    def test_robin_transport_keeps_retriable_start_in_the_session_queue(self):
        notifier = blm.ReliableNotifier(mock.Mock(), self._sf, relay_notify=mock.Mock())
        item = dict(channel="robin", event_id="bili-live:123:1700000100.0", title="开播", content="正文")
        with mock.patch.object(blm, "deliver_live_event", side_effect=[OSError("offline"), True]) as send:
            with self.assertRaises(OSError):
                notifier.deliver_live(item)
            self.assertTrue(notifier.deliver_live(dict(item, kind="missed", title="直播已结束",
                                                      event_id=item["event_id"] + ":end",
                                                      occurred_at="2026-11-20T10:00:00+08:00")))
            self.assertEqual([call.args[3] for call in send.call_args_list], ["live_start", "live_end"])
            self.assertTrue(notifier.deliver_live(dict(item, kind="end")))
            self.assertEqual(send.call_count, 2)
            notifier._relay_notify.assert_not_called()

    def test_robin_accepts_new_room_while_feishu_call_is_blocked(self):
        block, release, second_robin = threading.Event(), threading.Event(), threading.Event()
        calls = []
        def deliver(item):
            if item["channel"] == "feishu":
                block.set()
                release.wait(5)
            if item["channel"] == "robin" and item["event_id"] == "second":
                second_robin.set()
            calls.append((item["event_id"], item["channel"]))
            return True
        with tempfile.TemporaryDirectory() as tmp:
            q = blm.LiveAlertQueue(Path(tmp) / "alerts.db", deliver, self.monitor._logger.warning)
            q.start()
            try:
                q.submit("first", {}, ["feishu", "robin"])
                self.assertTrue(block.wait(3))
                q.submit("second", {}, ["robin"])
                self.assertTrue(second_robin.wait(3))
                self.assertNotIn(("first", "feishu"), calls)
            finally:
                release.set()
                q.stop()

    def test_fast_room_notifies_and_starts_before_slow_check_finishes(self):
        from concurrent.futures import ThreadPoolExecutor
        m = self.monitor
        slow, release, started = threading.Event(), threading.Event(), threading.Event()
        m.room_ids = [456, 123]
        m._rooms[456] = blm.RoomState(room_id=456)
        status = blm.LiveStatus(is_live=True, live_status=1, title="test", streamer_name="test")
        def check(room):
            if room == 456:
                slow.set()
                release.wait(5)
                return blm.CheckResult.NOT_LIVE, None
            slow.wait(3)
            return blm.CheckResult.LIVE, status
        m._checker = mock.Mock()
        m._checker.check.side_effect = check
        self.rs.first_check_done = True
        self.rs.last_live_state = False
        with ThreadPoolExecutor(max_workers=2) as pool, mock.patch.object(
                m, "_schedule_capture", side_effect=lambda *args: started.set()):
            m._check_pool = pool
            thread = threading.Thread(target=m._check_all_rooms)
            thread.start()
            try:
                self.assertTrue(started.wait(3))
                self.assertTrue(thread.is_alive())
                self.assertTrue(any("开播" in title for title in self.notifier.titles()))
                self.assertTrue(json.loads(Path(self._hb).read_text("utf-8"))["room_states"]["123"]["active"])
            finally:
                release.set()
                thread.join(5)
            self.assertEqual(set(json.loads(Path(self._hb).read_text("utf-8"))["room_states"]), {"123", "456"})

    def test_live_then_offline_notifies(self):
        self._feed(blm.CheckResult.NOT_LIVE)   # 首次：未播
        self._feed(blm.CheckResult.LIVE)       # 开播
        self._feed(blm.CheckResult.NOT_LIVE)   # 下播
        titles = self.notifier.titles()
        self.assertTrue(any("开播" in t for t in titles))
        self.assertTrue(any("下播" in t for t in titles))

    def test_lifecycle_notifications_include_streamer_name(self):
        self._feed(blm.CheckResult.NOT_LIVE, streamer_name="示例主播")
        self._feed(blm.CheckResult.LIVE, streamer_name="示例主播")
        self._feed(blm.CheckResult.NOT_LIVE, streamer_name="示例主播")
        self.assertIn("🔴 示例主播 开播了", self.notifier.titles())
        self.assertIn("⚫ 示例主播 下播了", self.notifier.titles())
        self.assertTrue(all("**主播**: 示例主播" in content for content in self.notifier.contents))

    def test_round_then_offline_notifies_stop(self):
        # 回归测试：直播 → 轮播 → 下播 应当发下播通知（旧版守卫漏了这条路径）
        self._feed(blm.CheckResult.NOT_LIVE)   # 首次未播
        self._feed(blm.CheckResult.LIVE)       # 开播
        self._feed(blm.CheckResult.ROUND)      # 转轮播
        self.notifier.alerts.clear()           # 只关心轮播之后
        self._feed(blm.CheckResult.NOT_LIVE)   # 关播
        self.assertTrue(any("下播" in t for t in self.notifier.titles()),
                        "轮播后下播应当发下播通知")

    def test_round_freezes_live_since(self):
        self._feed(blm.CheckResult.NOT_LIVE)
        self._feed(blm.CheckResult.LIVE)
        self.assertIsNotNone(self.rs.live_since)
        self._feed(blm.CheckResult.ROUND)
        # 轮播应冻结起点：live_since 清空、live_since_before_round 保留
        self.assertIsNone(self.rs.live_since)
        self.assertIsNotNone(self.rs.live_since_before_round)

    def test_round_back_to_live_resumes_duration(self):
        self._feed(blm.CheckResult.NOT_LIVE)
        self._feed(blm.CheckResult.LIVE)
        original_since = self.rs.live_since
        self._feed(blm.CheckResult.ROUND)
        self._feed(blm.CheckResult.LIVE)       # 轮播 → 恢复直播
        # 恢复后沿用进入轮播前的起点，时长连续
        self.assertEqual(self.rs.live_since, original_since)
        self.assertIsNone(self.rs.live_since_before_round)

    def test_repeated_round_resumes_have_distinct_notification_ids(self):
        self.monitor._live_alerts = mock.Mock()
        self.notifier.live_channels = lambda: ["robin"]
        self._feed(blm.CheckResult.NOT_LIVE)
        start = blm.time.time()
        for index in range(3):
            with mock.patch.object(blm.time, "time", return_value=start + index * 2 + 1):
                self._feed(blm.CheckResult.LIVE)
            with mock.patch.object(blm.time, "time", return_value=start + index * 2 + 2):
                self._feed(blm.CheckResult.ROUND)
        ids = [c.args[0] for c in self.monitor._live_alerts.submit.call_args_list]
        self.assertEqual(len(ids), 3)
        self.assertEqual(len(set(ids)), 3)

    def test_long_round_starts_new_session_not_month_old_origin(self):
        self._feed(blm.CheckResult.NOT_LIVE)
        self._feed(blm.CheckResult.LIVE)
        self._feed(blm.CheckResult.ROUND)
        old = self.rs.live_since_before_round
        with mock.patch.object(blm.time, "time", return_value=self.rs.round_entered_at + 600):
            self._feed(blm.CheckResult.LIVE)
        self.assertNotEqual(self.rs.live_since, old)

    def test_legacy_round_without_entered_at_discards_frozen_start(self):
        state = blm.RoomState.from_dict(123, dict(last_live_state=False,
            first_check_done=True, live_since_before_round=1785499395.0))
        self.assertIsNone(state.live_since_before_round)

    def test_no_duplicate_start_on_consecutive_live(self):
        self._feed(blm.CheckResult.NOT_LIVE)
        self._feed(blm.CheckResult.LIVE)
        self.notifier.alerts.clear()
        self._feed(blm.CheckResult.LIVE)       # 持续在播，不应重复发开播
        self.assertEqual(self.notifier.titles(), [])

    def test_platform_confirms_new_live_after_a_monitoring_gap(self):
        self._feed(blm.CheckResult.NOT_LIVE)
        self._feed(blm.CheckResult.LIVE)
        self.notifier.alerts.clear()
        now = int(blm.time.time())
        self.rs.last_live_ts = now - 600
        new_live = blm.LiveStatus(is_live=True, live_status=1, room_id=123,
                                  platform_started_at=now - 300, title="新直播")
        self.monitor._handle_result(self.rs, blm.CheckResult.LIVE, new_live)
        self.assertEqual(sum("开播了" in item for item in self.notifier.titles()), 1)
        self.notifier.alerts.clear()
        self.monitor._handle_result(self.rs, blm.CheckResult.LIVE, new_live)
        self.assertEqual(self.notifier.titles(), [])

    def test_reopen_detection(self):
        self._feed(blm.CheckResult.NOT_LIVE)
        self._feed(blm.CheckResult.LIVE)
        self._feed(blm.CheckResult.NOT_LIVE)   # 下播，记录 last_stop_time
        self.notifier.alerts.clear()
        with mock.patch.object(blm.time, "time", return_value=self.rs.last_stop_time + 1):
            self._feed(blm.CheckResult.LIVE)
        self.assertTrue(any("重新开播" in t for t in self.notifier.titles()),
                        "短时间内重开应发闪断重开通知")

    def test_no_meta_change_when_not_live(self):
        """未开播时标题从空变为有值不应误报（重启后首次 NOT_LIVE 常见）。"""
        self.monitor.notify_title_change = True
        self.monitor.gap_reminder = False  # This case only verifies metadata notifications.
        self.rs.first_check_done = True
        self.rs.last_live_state = False
        self.rs.last_status = blm.LiveStatus(
            is_live=False, live_status=0, title="", area_name="", room_id=123,
        )
        self._feed(blm.CheckResult.NOT_LIVE, title="新标题", area="新区")
        self.assertEqual(self.notifier.titles(), [])

    def test_last_live_ts_set_on_offline(self):
        self._feed(blm.CheckResult.NOT_LIVE)
        self._feed(blm.CheckResult.LIVE)
        self._feed(blm.CheckResult.NOT_LIVE)
        self.assertIsNotNone(self.rs.last_stop_time)
        self.assertIsNotNone(self.rs.last_live_ts)


class TestMultiRoomHeartbeat(unittest.TestCase):
    def test_empty_install_writes_idle_heartbeat(self):
        with tempfile.TemporaryDirectory() as directory:
            heartbeat = Path(directory) / "heartbeat.json"
            monitor = blm.LiveMonitor(
                room_ids=[], interval=60,
                auto_open=False, local_notify=False,
                state_file=str(Path(directory) / "state.json"),
                heartbeat_file=str(heartbeat),
            )
            self.assertTrue(monitor._check_all_rooms())
            payload = json.loads(heartbeat.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "NOT_CONFIGURED")
            self.assertEqual(payload["room_states"], {})

    def test_snapshot_keeps_live_room_when_last_room_is_round(self):
        tmp_state = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
        tmp_state.close()
        tmp_hb = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
        tmp_hb.close()
        try:
            monitor = blm.LiveMonitor(
                room_ids=[910005, 910003], interval=60,
                auto_open=False, local_notify=False,
                state_file=tmp_state.name, heartbeat_file=tmp_hb.name,
            )
            monitor._write_heartbeat_snapshot({
                910005: (blm.CheckResult.LIVE, None),
                910003: (blm.CheckResult.ROUND, None),
            })
            payload = json.loads(Path(tmp_hb.name).read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "LIVE")
            self.assertEqual(payload["room_id"], 910005)
            self.assertTrue(payload["room_states"]["910005"]["active"])
            self.assertFalse(payload["room_states"]["910003"]["active"])
            self.assertEqual(payload["room_states"]["910003"]["status"], "ROUND")
        finally:
            Path(tmp_state.name).unlink(missing_ok=True)
            Path(tmp_hb.name).unlink(missing_ok=True)


class TestGapBackfill(unittest.TestCase):
    def test_backfill_from_last_stop_time(self):
        tmp_state = tempfile.NamedTemporaryFile(suffix=".json", delete=False, mode="w", encoding="utf-8")
        json.dump({
            "rooms": {
                "123": {
                    "room_id": 123,
                    "first_check_done": True,
                    "last_live_state": False,
                    "last_stop_time": 1700000000.0,
                    "last_live_ts": None,
                    "last_title": "旧标题",
                    "last_area_name": "分区",
                    "last_online": 0,
                }
            }
        }, tmp_state)
        tmp_state.close()
        tmp_hb = tempfile.NamedTemporaryFile(suffix=".json", delete=False)
        tmp_hb.close()
        try:
            with mock.patch.object(blm.SessionRecorder, "last_end_for_room", return_value=None):
                monitor = blm.LiveMonitor(
                    room_ids=[123], interval=60, auto_open=False, local_notify=False,
                    state_file=tmp_state.name, heartbeat_file=tmp_hb.name,
                )
            rs = monitor._rooms[123]
            self.assertEqual(rs.last_live_ts, 1700000000.0)
        finally:
            Path(tmp_state.name).unlink(missing_ok=True)
            Path(tmp_hb.name).unlink(missing_ok=True)


class TestFeishuHttpError(unittest.TestCase):
    def test_format_http_error_parses_json_body(self):
        class FakeHTTPError(urllib.error.HTTPError):
            def read(self):
                return b'{"code":99991663,"msg":"invalid receive_id"}'

        e = FakeHTTPError("https://example.com", 400, "Bad Request", {}, None)
        msg = blm.FeishuNotifier._format_http_error(e)
        self.assertIn("invalid receive_id", msg)
        self.assertIn("400", msg)
        self.assertTrue(e.closed)

    def test_error_response_closes_even_when_body_read_fails(self):
        error = urllib.error.HTTPError("https://example.invalid", 400, "Bad Request", {}, None)
        error.read = mock.Mock(side_effect=OSError("connection lost"))
        self.assertEqual(blm.FeishuNotifier._format_http_error(error), "HTTP 400 Bad Request")
        self.assertTrue(error.closed)


class TestRoomStateRoundTrip(unittest.TestCase):
    def test_to_dict_from_dict(self):
        rs = blm.RoomState(room_id=42)
        rs.last_live_state = True
        rs.first_check_done = True
        rs.live_since = 1000.0
        rs.last_status = blm.LiveStatus(is_live=True, live_status=1, title="T", area_name="A", online=5)
        d = rs.to_dict()
        rs2 = blm.RoomState.from_dict(42, d)
        self.assertEqual(rs2.last_live_state, True)
        self.assertTrue(rs2.first_check_done)
        self.assertEqual(rs2.live_since, 1000.0)
        self.assertEqual(rs2.last_status.title, "T")

    def test_first_check_done_requires_known_state(self):
        # last_live_state 未知时，即使存了 first_check_done=True 也应回退为 False
        rs2 = blm.RoomState.from_dict(42, {"first_check_done": True})
        self.assertFalse(rs2.first_check_done)


class TestLocalNotifier(unittest.TestCase):
    """本地通知：降级链、去重原子性、缓存命中。"""

    def test_disabled_returns_false(self):
        n = blm.LocalNotifier(enabled=False)
        self.assertFalse(n.notify("t", "m"))

    def test_dedup_blocks_repeat(self):
        n = blm.LocalNotifier(enabled=True)
        n._method = "burnttoast"
        n._notify_burnttoast = lambda t, m: True  # stub, 不真弹
        self.assertTrue(n.notify("t", "m", dedup_key="k1"))
        self.assertFalse(n.notify("t", "m", dedup_key="k1"))  # 冷却内
        # 不同 key 不受影响
        self.assertTrue(n.notify("t", "m", dedup_key="k2"))

    def test_dedup_atomic_no_race(self):
        """并发 10 线程同时 notify 同一 key，只应有 1 个成功。"""
        n = blm.LocalNotifier(enabled=True)
        n._method = "burnttoast"
        n._notify_burnttoast = lambda t, m: True
        results = []
        lock = threading.Lock()

        def try_notify():
            ok = n.notify("t", "m", dedup_key="race")
            with lock:
                results.append(ok)

        threads = [threading.Thread(target=try_notify) for _ in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sum(results), 1)  # 只有一个成功

    def test_dispatch_fallback_burnttoast_to_native(self):
        """BurntToast 失败 → 降级到 native_toast。"""
        n = blm.LocalNotifier(enabled=True)
        calls = []
        n._notify_burnttoast = lambda t, m: (calls.append("bt") or False)
        n._notify_native = lambda t, m: (calls.append("native") or True)
        n._notify_messagebox = lambda t, m: (calls.append("msgbox") or True)
        n._dispatch("burnttoast", "t", "m")
        self.assertIn("bt", calls)
        self.assertIn("native", calls)
        self.assertNotIn("msgbox", calls)  # native 成功了，不再降级

    def test_dispatch_fallback_to_messagebox(self):
        """BurntToast + native 都失败 → 降级到 messagebox。"""
        n = blm.LocalNotifier(enabled=True)
        calls = []
        n._notify_burnttoast = lambda t, m: (calls.append("bt") or False)
        n._notify_native = lambda t, m: (calls.append("native") or False)
        n._notify_messagebox = lambda t, m: (calls.append("msgbox") or True)
        n._dispatch("burnttoast", "t", "m")
        self.assertEqual(calls, ["bt", "native", "msgbox"])

    def test_dispatch_updates_cache_on_fallback(self):
        """降级成功后更新 _method 和缓存。"""
        n = blm.LocalNotifier(enabled=True)
        n._method = "burnttoast"
        n._notify_burnttoast = lambda t, m: False
        n._notify_native = lambda t, m: True
        n._save_cached_method = lambda m: None  # stub
        n._dispatch("burnttoast", "t", "m")
        self.assertEqual(n._method, "native_toast")  # 降级后更新了

    def test_dispatch_all_fail_logs_warning(self):
        """所有方式都失败时不崩，记 warning。"""
        n = blm.LocalNotifier(enabled=True)
        n._notify_burnttoast = lambda t, m: False
        n._notify_native = lambda t, m: False
        n._notify_messagebox = lambda t, m: False
        n._dispatch("burnttoast", "t", "m")  # 不抛即过

    def test_critical_adds_messagebox_after_toast(self):
        """critical=True 且 Toast 成功时，额外弹一个 MessageBoxW。"""
        n = blm.LocalNotifier(enabled=True)
        calls = []
        n._notify_burnttoast = lambda t, m: (calls.append("bt") or True)
        n._notify_native = lambda t, m: (calls.append("native") or True)
        n._notify_messagebox = lambda t, m: (calls.append("msgbox") or True)
        n._dispatch("burnttoast", "t", "m", critical=True)
        # Toast 成功 + MessageBoxW 补充
        self.assertIn("bt", calls)
        self.assertIn("msgbox", calls)

    def test_critical_no_double_messagebox_on_fallback(self):
        """critical=True 但降级到 MessageBoxW 时，不重复弹。"""
        n = blm.LocalNotifier(enabled=True)
        calls = []
        n._notify_burnttoast = lambda t, m: (calls.append("bt") or False)
        n._notify_native = lambda t, m: (calls.append("native") or False)
        n._notify_messagebox = lambda t, m: (calls.append("msgbox") or True)
        n._dispatch("burnttoast", "t", "m", critical=True)
        # 降级链已经弹了一次 msgbox，critical 不应再补第二次
        self.assertEqual(calls.count("msgbox"), 1)

    def test_non_critical_no_messagebox_when_toast_ok(self):
        """非 critical 且 Toast 成功时，不弹 MessageBoxW。"""
        n = blm.LocalNotifier(enabled=True)
        calls = []
        n._notify_burnttoast = lambda t, m: (calls.append("bt") or True)
        n._notify_messagebox = lambda t, m: (calls.append("msgbox") or True)
        n._dispatch("burnttoast", "t", "m", critical=False)
        self.assertIn("bt", calls)
        self.assertNotIn("msgbox", calls)

    def test_cache_load_returns_none_when_expired(self):
        """缓存过期返回 None。"""
        import tempfile as _tf, json as _json, os as _os, time as _time
        f = _tf.NamedTemporaryFile(suffix=".json", delete=False, mode="w", encoding="utf-8")
        _json.dump({"method": "burnttoast", "ts": _time.time() - 100000}, f)  # 100000s 前，已过期
        f.close()
        old = blm.LocalNotifier.METHOD_CACHE_FILE
        try:
            blm.LocalNotifier.METHOD_CACHE_FILE = f.name
            self.assertIsNone(blm.LocalNotifier._load_cached_method())
        finally:
            blm.LocalNotifier.METHOD_CACHE_FILE = old
            _os.unlink(f.name)

    def test_cache_load_returns_value_when_fresh(self):
        """缓存未过期返回 method。"""
        import tempfile as _tf, json as _json, time as _time, os as _os2
        f = _tf.NamedTemporaryFile(suffix=".json", delete=False, mode="w", encoding="utf-8")
        _json.dump({"method": "native_toast", "ts": _time.time()}, f)  # 刚写，未过期
        f.close()
        old = blm.LocalNotifier.METHOD_CACHE_FILE
        try:
            blm.LocalNotifier.METHOD_CACHE_FILE = f.name
            self.assertEqual(blm.LocalNotifier._load_cached_method(), "native_toast")
        finally:
            blm.LocalNotifier.METHOD_CACHE_FILE = old
            _os2.unlink(f.name)


class TestHealthchecksPing(unittest.TestCase):
    """外部心跳 ping（死亡开关）：URL 构造、worker 行为、未配置时 no-op。"""

    def setUp(self):
        self.monitor, self._sf, self._hb = make_monitor()

    def tearDown(self):
        for p in (self._sf, self._hb):
            Path(p).unlink(missing_ok=True)

    def test_url_empty_when_not_configured(self):
        # 默认未配置 → 构造出空 URL
        self.assertEqual(self.monitor._hc_ping_url_for(), "")
        self.assertEqual(self.monitor._hc_ping_url_for("fail"), "")

    def test_url_success_unchanged(self):
        self.monitor._hc_ping_url = "https://hc-ping.com/abc"
        self.assertEqual(self.monitor._hc_ping_url_for(), "https://hc-ping.com/abc")

    def test_url_fail_appends_fail_path(self):
        self.monitor._hc_ping_url = "https://hc-ping.com/abc"
        self.assertEqual(self.monitor._hc_ping_url_for("fail"), "https://hc-ping.com/abc/fail")
        # 末尾斜杠要 rstrip，避免 //fail
        self.monitor._hc_ping_url = "https://hc-ping.com/abc/"
        self.assertEqual(self.monitor._hc_ping_url_for("fail"), "https://hc-ping.com/abc/fail")

    def test_send_noop_when_not_configured(self):
        # 未配置时不应起任何线程
        with mock.patch("bili_live_monitor.threading.Thread") as MockThread:
            self.monitor._send_hc_ping()
            self.monitor._send_hc_ping("fail")
            MockThread.assert_not_called()

    def test_worker_gets_url(self):
        called = {}

        class FakeResp:
            def read(self):
                return b"OK"
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        def fake_urlopen(req, timeout=None):
            called["url"] = req.full_url
            called["method"] = req.get_method()
            return FakeResp()

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            self.monitor._hc_ping_worker("https://hc-ping.com/x")
        self.assertEqual(called["url"], "https://hc-ping.com/x")
        self.assertEqual(called["method"], "GET")

    def test_worker_swallows_network_error(self):
        # 网络异常不应向上抛（否则会杀掉后台线程并刷日志噪声）
        def fake_urlopen(req, timeout=None):
            raise urllib.error.URLError("connection refused")
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            # 不应抛异常
            self.monitor._hc_ping_worker("https://hc-ping.com/x")


class TestDanmakuStatsWatch(unittest.TestCase):
    """盯人子跟踪器：匹配 uid 才计入、未配置 no-op、字段导出/渲染正确。"""

    def test_watch_danmu_counts_only_matching_uid(self):
        st = blm.DanmakuStats(watch_uid=19527)
        st.on_danmu(19527, "加油", "示例主播单推人")
        st.on_danmu(19527, "冲鸭", "示例主播单推人")
        st.on_danmu(1001, "别人", "路人")
        w = st.watch_session_fields()
        self.assertEqual(w["danmu_count"], 2)
        self.assertEqual(w["danmu_samples"], ["加油", "冲鸭"])
        self.assertEqual(w["name"], "示例主播单推人")  # uname 从首个匹配事件捕获
        # 全场弹幕仍计 3 条（盯人只影响 watch 子计数，不破坏主统计）
        self.assertEqual(st.danmu_count, 3)

    def test_watch_gift_gold_only_silver_ignored(self):
        st = blm.DanmakuStats(watch_uid=19527)
        st.on_gift(19527, "示例主播单推人", "gold", 10000, 2, "辣条")  # 10元
        st.on_gift(19527, "示例主播单推人", "silver", 0, 1, "免费礼物")
        w = st.watch_session_fields()
        self.assertAlmostEqual(w["gift_rmb"], 10.0)
        self.assertEqual(len(w["gifts"]), 1)
        self.assertEqual(w["gifts"][0]["name"], "辣条")
        self.assertEqual(w["gifts"][0]["num"], 2)

    def test_watch_sc_and_guard(self):
        st = blm.DanmakuStats(watch_uid=19527)
        st.on_super_chat(19527, "示例主播单推人", 50, "主播加油")
        st.on_guard(19527, "示例主播单推人", 1998000, 1, 2)  # 提督
        w = st.watch_session_fields()
        self.assertEqual(w["sc_count"], 1)
        self.assertAlmostEqual(w["sc_rmb"], 50.0)
        self.assertEqual(w["sc_texts"], ["主播加油"])
        self.assertEqual(w["guard_count"], 1)
        self.assertEqual(w["guard_level"], 2)
        self.assertGreater(w["guard_rmb"], 0)

    def test_watch_uid_zero_never_matches(self):
        # 匿名 uid=0 不应命中任何 watch（即使 watch_uid 设了非零）
        st = blm.DanmakuStats(watch_uid=19527)
        st.on_danmu(0, "匿名", "江***人")
        self.assertEqual(st.watch_session_fields()["danmu_count"], 0)

    def test_not_configured_is_noop(self):
        st = blm.DanmakuStats()
        st.on_danmu(19527, "x", "y")
        st.on_gift(19527, "y", "gold", 1000, 1, "g")
        self.assertIsNone(st.watch_session_fields())
        self.assertEqual(st.watch_stop_line(), "")
        # to_session_fields 不应包含 watch_user 键
        self.assertNotIn("watch_user", st.to_session_fields())

    def test_to_session_fields_includes_watch_user(self):
        st = blm.DanmakuStats(watch_uid=19527)
        st.on_danmu(19527, "嗨", "示例主播单推人")
        f = st.to_session_fields()
        self.assertIn("watch_user", f)
        self.assertEqual(f["watch_user"]["danmu_count"], 1)

    def test_watch_stop_line_format(self):
        st = blm.DanmakuStats(watch_uid=19527)
        st.on_danmu(19527, "加油", "示例主播单推人")
        st.on_gift(19527, "示例主播单推人", "gold", 30000, 1, "小电视")  # 30元
        line = st.watch_stop_line()
        self.assertIn("🌟 示例主播单推人 本场：", line)
        self.assertIn("弹幕 1 条", line)
        self.assertIn("礼物 ¥30", line)
        self.assertIn("小电视×1", line)

    def test_watch_stop_line_empty_when_no_activity(self):
        st = blm.DanmakuStats(watch_uid=19527)
        # 配了 watch_uid 但本场该用户没任何活动
        self.assertEqual(st.watch_stop_line(), "")


class TestAggregateWatchUser(unittest.TestCase):
    """跨会话聚合 aggregate_watch_user：累加 + 最常送礼物 + 无记录返回 None。"""

    def test_none_when_no_watch_user(self):
        sessions = [{"danmu_count": 10}, {"danmu_count": 5}]
        self.assertIsNone(blm.aggregate_watch_user(sessions))

    def test_aggregates_across_sessions(self):
        sessions = [
            {"watch_user": {"name": "示例主播单推人", "danmu_count": 3,
                            "gift_rmb": 30, "gifts": [{"name": "辣条", "num": 3}],
                            "sc_count": 0, "sc_rmb": 0, "sc_texts": [],
                            "guard_count": 0, "guard_rmb": 0}},
            {"watch_user": {"name": "示例主播单推人", "danmu_count": 7,
                            "gift_rmb": 50, "gifts": [{"name": "小电视", "num": 1}, {"name": "辣条", "num": 2}],
                            "sc_count": 1, "sc_rmb": 50, "sc_texts": ["冲"],
                            "guard_count": 1, "guard_rmb": 1998}},
        ]
        agg = blm.aggregate_watch_user(sessions)
        self.assertIsNotNone(agg)
        self.assertEqual(agg["name"], "示例主播单推人")
        self.assertEqual(agg["danmu_count"], 10)
        self.assertAlmostEqual(agg["gift_rmb"], 80.0)
        self.assertEqual(agg["sc_count"], 1)
        self.assertEqual(agg["guard_count"], 1)
        # 最常送：辣条 5 件 (3+2) 排第一
        self.assertEqual(agg["top_gifts"][0], ("辣条", 5))
        self.assertGreater(agg["total_rmb"], 0)

    def test_render_lines_empty_when_no_activity(self):
        agg = {"name": "x", "danmu_count": 0, "gift_rmb": 0, "sc_count": 0,
               "sc_rmb": 0, "guard_count": 0, "guard_rmb": 0, "total_rmb": 0,
               "top_gifts": [], "sc_texts": []}
        self.assertEqual(blm.render_watch_summary_lines(agg, "本周"), [])


class TestBurstDetector(unittest.TestCase):
    """猛增检测：SC 触发+冷却、弹幕滑动窗口+冷却、reset 清状态。"""

    def _make(self, **kw):
        triggered = []
        d = blm.BurstDetector(on_burst=lambda rid, reason: triggered.append((rid, reason)), **kw)
        return d, triggered

    def test_sc_triggers(self):
        d, trig = self._make(sc_trigger=True, sc_cooldown=60)
        d.on_sc(123, 50, "加油")
        self.assertEqual(len(trig), 1)
        self.assertIn("SC", trig[0][1])

    def test_sc_cooldown_blocks_repeat(self):
        d, trig = self._make(sc_trigger=True, sc_cooldown=60)
        d.on_sc(123, 50)
        d.on_sc(123, 100)  # 冷却内，不触发
        self.assertEqual(len(trig), 1)

    def test_sc_disabled(self):
        d, trig = self._make(sc_trigger=False)
        d.on_sc(123, 50)
        self.assertEqual(trig, [])

    def test_danmu_burst_at_threshold(self):
        d, trig = self._make(danmu_burst=True, danmu_threshold=10, danmu_cooldown=120, danmu_window=60)
        for _ in range(9):
            d.on_danmu(123)
        self.assertEqual(trig, [])  # 未达阈值
        d.on_danmu(123)
        self.assertEqual(len(trig), 1)  # 第 10 条触发

    def test_danmu_burst_cooldown(self):
        d, trig = self._make(danmu_burst=True, danmu_threshold=5, danmu_cooldown=120, danmu_window=60)
        for _ in range(5):
            d.on_danmu(123)
        self.assertEqual(len(trig), 1)
        for _ in range(10):
            d.on_danmu(123)  # 冷却内不再触发
        self.assertEqual(len(trig), 1)

    def test_danmu_disabled(self):
        d, trig = self._make(danmu_burst=False)
        for _ in range(100):
            d.on_danmu(123)
        self.assertEqual(trig, [])

    def test_reset_clears_state(self):
        d, trig = self._make(sc_trigger=True, sc_cooldown=60, danmu_burst=True,
                             danmu_threshold=5, danmu_cooldown=120)
        d.on_sc(123, 50)  # 进入冷却
        for _ in range(5):
            d.on_danmu(123)  # 触发+进入冷却
        self.assertEqual(len(trig), 2)
        d.reset(123)
        # reset 后冷却清空，可再次触发
        d.on_sc(123, 50)
        self.assertEqual(len(trig), 3)

    def test_rooms_isolated(self):
        d, trig = self._make(sc_trigger=True, sc_cooldown=60)
        d.on_sc(123, 50)
        d.on_sc(456, 50)  # 不同房间，都触发
        self.assertEqual(len(trig), 2)


class TestReplayRecorderAvailable(unittest.TestCase):
    """ReplayRecorder 软依赖：未启用 no-op、available 正确。"""

    def test_disabled_is_noop(self):
        r = blm.ReplayRecorder(enabled=False)
        self.assertFalse(r.available)
        # 未启用：start/trigger/stop 都不应抛、不应真启动
        self.assertFalse(r.start(123, "https://x.flv"))
        self.assertIsNone(r.trigger_clip(123, "test"))
        r.stop(123)  # 不抛即过
        r.stop_all()

    def test_trigger_no_recording_returns_none(self):
        # 启用但未 start（没在录）：trigger 应返回 None 不抛
        r = blm.ReplayRecorder(enabled=True)
        # available 取决于 ffmpeg 是否在 PATH，但即使 available，未 start 也无缓冲
        if r.available:
            self.assertIsNone(r.trigger_clip(123, "test"))
        r.stop_all()

    def test_is_running_detects_dead_ffmpeg(self):
        class FakeProc:
            def __init__(self, code):
                self.code = code
            def poll(self):
                return self.code

        r = blm.ReplayRecorder(enabled=False)
        r._recs[1] = {"proc": FakeProc(None), "buf_dir": Path("."), "url": "x"}
        r._recs[2] = {"proc": FakeProc(1), "buf_dir": Path("."), "url": "x"}
        self.assertTrue(r.is_running(1))
        self.assertFalse(r.is_running(2))


class TestFullRecorderAvailable(unittest.TestCase):
    """FullRecorder 软依赖：未启用 no-op、available 正确、is_running 判定、配置解析。"""

    def test_disabled_is_noop(self):
        r = blm.FullRecorder(enabled=False)
        self.assertFalse(r.available)
        # 未启用：start 不真正启动、stop/stop_all 不抛
        self.assertFalse(r.start(123, "https://x.flv"))
        r.stop(123)
        r.stop_all()

    def test_media_tools_survive_stale_task_path(self):
        with mock.patch.object(blm.os.path, 'isfile', return_value=True), \
             mock.patch('shutil.which', return_value=None), \
             mock.patch.dict(os.environ, {'LOCALAPPDATA': 'X:/Local'}):
            self.assertIn('WinGet', blm._media_tool('ffmpeg'))
            self.assertTrue(blm._media_tool('ffprobe').endswith('ffprobe.exe'))

    def test_tool_recovery_does_not_require_monitor_restart(self):
        with tempfile.TemporaryDirectory() as d, \
             mock.patch.object(blm, '_ffmpeg_available', return_value=False), \
             mock.patch.object(blm.FullRecorder, '_recover_recent_packages'):
            r = blm.FullRecorder(enabled=True, record_dir=d)
            self.assertFalse(r.available)
            r._last_tool_probe -= 61
            with mock.patch.object(blm, '_ffmpeg_available', return_value=True):
                self.assertTrue(r.available)

    def test_unavailable_recorder_still_alerts_once(self):
        monitor = object.__new__(blm.LiveMonitor)
        monitor._record_rooms = {123}
        monitor._full_recorder = mock.Mock(available=False)
        monitor._full_recorder.is_running.return_value = False
        monitor._checker = mock.Mock()
        monitor._record_start_failure_alerted = set()
        monitor._notifier = mock.Mock()
        monitor._live_alerts = None
        monitor._logger = mock.Mock()
        monitor._resolve_streamer_name = mock.Mock(return_value='测试主播')
        monitor._start_full_record(123)
        monitor._start_full_record(123)
        monitor._full_recorder.start.assert_not_called()
        monitor._notifier.send_alert.assert_called_once()

    def test_recording_failure_remains_retryable_until_durably_queued(self):
        monitor = object.__new__(blm.LiveMonitor)
        monitor._record_rooms = {123}
        monitor._rooms = {123: mock.Mock(live_event_since=456, live_since=456)}
        monitor._full_recorder = mock.Mock(available=False)
        monitor._full_recorder.is_running.return_value = False
        monitor._checker = mock.Mock()
        monitor._record_start_failure_alerted = set()
        monitor._notifier = mock.Mock()
        monitor._notifier.live_channels.return_value = ['feishu', 'robin']
        monitor._live_alerts = mock.Mock()
        monitor._live_alerts.submit.side_effect = [False, True]
        monitor._logger = mock.Mock()
        monitor._start_full_record(123)
        self.assertNotIn(123, monitor._record_start_failure_alerted)
        monitor._start_full_record(123)
        monitor._start_full_record(123)
        self.assertEqual(monitor._live_alerts.submit.call_count, 2)
        self.assertEqual({info.args[0] for info in monitor._live_alerts.submit.call_args_list}, {'bili-record-error:123:456'})
        self.assertTrue(all(info.args[1]['kind'] == 'recording_error' for info in monitor._live_alerts.submit.call_args_list))

    def test_config_parsing_record_fields(self):
        # 配置解析：record_rooms / record_dir 应能从文件层读入 AppConfig
        import tempfile
        import json as _json
        import os as _os
        with tempfile.TemporaryDirectory() as d:
            p = _os.path.join(d, "c.json")
            with open(p, "w", encoding="utf-8") as f:
                _json.dump({"rooms": [200, 300], "record_rooms": [200], "record_dir": "D:/rec"}, f)
            cfg = blm.config_from_file(p)
            self.assertEqual(cfg.record_rooms, [200])
            self.assertEqual(cfg.record_dir, "D:/rec")

    def test_config_record_all_rooms_expands_to_every_monitored_room(self):
        import tempfile
        import json as _json
        import os as _os
        with tempfile.TemporaryDirectory() as d:
            p = _os.path.join(d, "c.json")
            with open(p, "w", encoding="utf-8") as f:
                _json.dump({"rooms": [200, 300], "record_all_rooms": True, "record_rooms": []}, f)
            cfg = blm.config_from_file(p)
            self.assertTrue(cfg.record_all_rooms)
            self.assertEqual(cfg.record_rooms, [200, 300])

    def test_is_running_detects_dead_ffmpeg(self):
        class FakeProc:
            def __init__(self, code):
                self.code = code

            def poll(self):
                return self.code

        r = blm.FullRecorder(enabled=False)
        r._recs[1] = {"proc": FakeProc(None), "path": "x.flv"}
        r._recs[2] = {"proc": FakeProc(0), "path": "y.flv"}
        self.assertTrue(r.is_running(1))
        self.assertFalse(r.is_running(2))

    def test_full_capture_stop_falls_back_when_ffmpeg_ignores_quit(self):
        proc = mock.Mock()
        proc.poll.return_value = None
        proc.wait.side_effect = [blm.subprocess.TimeoutExpired("ffmpeg", 3), 1]
        blm.FullRecorder._stop_capture_proc(proc)
        proc.stdin.write.assert_called_once_with(b"q\n")
        proc.terminate.assert_called_once()

    def test_cancelled_resolve_never_launches_writer_or_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder = blm.FullRecorder(enabled=False, record_dir=directory)
            recorder._enabled = True
            cancel = threading.Event()
            def fetch(_):
                cancel.set()
                return 'https://example.invalid/live.m3u8'
            with mock.patch.object(blm.subprocess, 'Popen') as start:
                self.assertFalse(recorder.start(123, fetch_url_fn=fetch, cancelled=cancel))
                start.assert_not_called()
            self.assertNotIn(123, recorder._recs)

    def test_rejected_history_returns_to_normal_source_without_history(self):
        with tempfile.TemporaryDirectory() as directory:
            recorder = blm.FullRecorder(enabled=False, record_dir=directory)
            recorder._enabled = True
            rejected, normal = mock.Mock(), mock.Mock()
            rejected.poll.return_value = 1
            now = blm.datetime.now()
            next_attempt = now + blm.timedelta(seconds=1)

            def fallback(_):
                clock.now.return_value = next_attempt
                return 'https://sample.invalid/live.flv'

            normal.poll.return_value = None
            def muxed(pipe, *args, ready, **kw):
                if pipe is normal.stdout:
                    ready.set()
            with mock.patch.object(blm.subprocess, 'Popen', side_effect=[rejected, normal]) as spawn, \
                 mock.patch.object(blm, 'datetime', wraps=blm.datetime) as clock, \
                 mock.patch.object(blm, '_media_tool', return_value='ffmpeg'), \
                 mock.patch.object(blm, 'watch_muxed_media', side_effect=muxed), \
                 mock.patch.object(recorder, '_probe_file', return_value={'status': 'invalid', 'byte_size': 0}):
                clock.now.return_value = now
                self.assertTrue(recorder.start(123, 'https://sample.invalid/live.m3u8', history=6,
                                               fallback_fetch_url_fn=fallback))
            first, second = (call.args[0] for call in spawn.call_args_list)
            self.assertIn('-live_start_index', first)
            self.assertNotIn('-live_start_index', second)
            self.assertIn('https://sample.invalid/live.flv', second)
            self.assertNotEqual(first[-1], second[-1])
            recorder._recs[123]['stderr'].close()

    def test_second_writer_cannot_replace_one_installed_while_resolving_url(self):
        with tempfile.TemporaryDirectory() as directory:
            r = blm.FullRecorder(enabled=False, record_dir=directory)
            r._enabled = True
            first = {"proc": mock.Mock()}
            def delayed(_):
                r._recs[123] = first
                return "https://sample.invalid/live.flv"
            with mock.patch.object(blm, "_media_tool", return_value="ffmpeg"), \
                    mock.patch.object(blm.subprocess, "Popen") as launch, \
                    mock.patch.object(r, "_disk_free", return_value=30*1024**3):
                self.assertFalse(r.start(123, fetch_url_fn=delayed))
            launch.assert_not_called()
            self.assertIs(r._recs[123], first)

    def test_storage_guard_resumes_with_margin_and_stops_only_at_critical_free_space(self):
        recorder = blm.FullRecorder(enabled=False)
        with mock.patch.object(recorder, '_disk_free', side_effect=[9*1024**3, 100, 1500*1024**2, 3*1024**3]):
            self.assertTrue(recorder.sample_storage()['low'])
            self.assertFalse(recorder._space_blocked)
            self.assertTrue(recorder.sample_storage()['blocked'])
            self.assertTrue(recorder.sample_storage()['blocked'])
            self.assertFalse(recorder.sample_storage()['blocked'])

    def test_storage_projection_includes_other_writers_and_is_reset(self):
        r = blm.FullRecorder(enabled=False)
        gb, mb = 1024**3, 1024**2
        self.assertEqual(r._estimate_storage(('x',), gb, 13*gb, 0), {})
        self.assertEqual(r._estimate_storage(('x',), gb+10*mb, 13*gb-20*mb, 10), {})
        data = r._estimate_storage(('x',), gb+40*mb, 13*gb-80*mb, 40)
        self.assertEqual(data['volume_bytes_per_sec'], 2*mb)
        self.assertEqual(data['package_seconds_left'], (2*1024-120)//3)
        self.assertEqual(data['capture_seconds_left'], (12*1024-80)//2)
        self.assertEqual(r._estimate_storage(('y',), gb+80*mb, 12*gb, 80), {})
        self.assertEqual(r._estimate_storage(('y',), gb+120*mb, -1, 120), {})
        self.assertEqual(r._estimate_storage((), 0, 12*gb, 180), {})

    def test_growth_sampler_detects_ffmpeg_fake_alive(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "segment.flv"
            path.write_bytes(b"1234")
            r = blm.FullRecorder(enabled=False, record_dir=d, stall_seconds=30)
            rec = {"path": str(path), "last_size": 4, "last_growth_ts": 100.0}
            self.assertFalse(r._sample_is_stalled(rec, now_ts=129.0))
            self.assertTrue(r._sample_is_stalled(rec, now_ts=131.0))
            path.write_bytes(b"123456")
            self.assertFalse(r._sample_is_stalled(rec, now_ts=132.0))

    def test_health_check_finalizes_stalled_ffmpeg(self):
        class FakeProc:
            stopped = False
            def poll(self):
                return 1 if self.stopped else None

        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "segment.flv"
            path.write_bytes(b"1234")
            r = blm.FullRecorder(enabled=False, record_dir=d, stall_seconds=30)
            rec = {
                "proc": FakeProc(),
                "path": str(path),
                "last_size": 4,
                "last_growth_ts": 100.0,
            }
            r._recs[123] = rec
            with mock.patch("time.time", return_value=131.0), \
                    mock.patch.object(r, "_stop_capture_proc", side_effect=lambda p: setattr(p, "stopped", True)) as stop_proc, \
                    mock.patch.object(r, "_finalize_segment") as finalize:
                self.assertFalse(r.is_healthy(123))

            self.assertNotIn(123, r._recs)
            stop_proc.assert_called_once_with(rec["proc"])
            finalize.assert_called_once_with(123, rec, "stalled", 1)

    def test_unfinished_writer_never_packaged_on_shutdown(self):
        with tempfile.TemporaryDirectory() as directory:
            r = blm.FullRecorder(enabled=False, record_dir=directory)
            proc = mock.Mock()
            proc.poll.return_value = None
            r._recs[123] = {"proc": proc}
            with mock.patch.object(r, "_stop_capture_proc"), mock.patch.object(r, "_close_session") as close, \
                    mock.patch.object(r, "_finalize_segment") as finalize:
                r.stop_all()
                self.assertIn(123, r._recs)
                close.assert_not_called()
                finalize.assert_not_called()

    def test_interruption_is_visible_in_filename_even_when_all_files_exist(self):
        with tempfile.TemporaryDirectory() as directory:
            media = Path(directory) / "one.flv"
            media.write_bytes(b"fixture")
            r = blm.FullRecorder(enabled=False, record_dir=directory)
            for reason in ("disk_low", "monitor_interrupted", "monitor_shutdown", "stalled"):
                with self.subTest(reason=reason):
                    session = dict(room_id=123, session_id=f"123_{reason}", segments=[
                        dict(path=str(media), exit_reason=reason, integrity={"status": "ok"})])
                    with mock.patch.object(blm, "merge_segments_to_mp4", return_value=(True, "out")) as merge:
                        r._package_session(session)
                    self.assertIn("部分录像", merge.call_args.args[1].name)
                    self.assertEqual(session["package"]["status"], "partial")
                    self.assertTrue(session["package"]["error"])

    def test_ffmpeg_eof_is_only_a_reconnect_when_followed_by_more_media(self):
        with tempfile.TemporaryDirectory() as directory:
            media = Path(directory) / "a.flv"
            again = Path(directory) / "b.flv"
            media.write_bytes(b"first")
            again.write_bytes(b"second")
            recorder = blm.FullRecorder(enabled=False, record_dir=directory)
            for more in (False, True):
                with self.subTest(reconnected=more):
                    parts = [dict(path=str(media), exit_reason="ffmpeg_exit", integrity={"status": "ok"})]
                    if more:
                        parts.append(dict(path=str(again), exit_reason="stream_ended", integrity={"status": "ok"}))
                    session = dict(room_id=123, session_id=f"123_eof_{int(more)}", status="completed", segments=parts)
                    with mock.patch.object(blm, "merge_segments_to_mp4", return_value=(True, "out")) as merge:
                        recorder._package_session(session)
                    package = session["package"]
                    self.assertEqual(package["status"], "partial" if more else "completed")
                    self.assertIn("中断_部分录像" if more else "完整", merge.call_args.args[1].name)
                    self.assertEqual(package["missing_segments"], [])
                    if more:
                        self.assertIn("断流后已续录", package["error"])

    def test_recover_marks_stale_recording_interrupted_and_queues_package(self):
        with tempfile.TemporaryDirectory() as d:
            segment = Path(d) / "123_20260825_000000.flv"
            segment.write_bytes(b"flv-data")
            manifest_dir = Path(d) / ".sessions"
            manifest_dir.mkdir()
            manifest = manifest_dir / "123_session.json"
            manifest.write_text(json.dumps({
                "schema_version": 1,
                "session_id": "123_session",
                "room_id": 123,
                "status": "recording",
                "ended_at": None,
                "segments": [{
                    "path": str(segment),
                    "started_at": "2026-08-25T00:00:00+08:00",
                    "ended_at": None,
                    "exit_reason": None,
                    "exit_code": None,
                    "integrity": None,
                }],
            }), encoding="utf-8")
            r = blm.FullRecorder(enabled=False, record_dir=d)
            with mock.patch.object(r, "_probe_file",
                                   return_value={"status": "ok", "byte_size": 8}), \
                    mock.patch.object(blm.threading, "Thread") as thread_cls:
                r._recover_recent_packages()

            recovered = json.loads(manifest.read_text(encoding="utf-8"))
            self.assertEqual(recovered["status"], "interrupted")
            self.assertEqual(recovered["segments"][0]["exit_reason"], "monitor_interrupted")
            self.assertEqual(recovered["segments"][0]["integrity"]["status"], "ok")
            self.assertEqual(recovered["package"]["status"], "pending")
            thread_cls.assert_called_once()
            thread_cls.return_value.start.assert_called_once()

    def test_session_manifest_groups_and_validates_segment(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "segment.flv"
            path.write_bytes(b"flv-data")
            r = blm.FullRecorder(enabled=False, record_dir=d)
            session = r._ensure_session(123)
            session["segments"].append({
                "path": str(path), "started_at": r._iso_now(), "ended_at": None,
                "exit_reason": None, "exit_code": None, "integrity": None,
            })
            with mock.patch.object(r, "_probe_file", return_value={"status": "ok", "byte_size": 8}):
                r._finalize_segment(123, {"path": str(path)}, "stream_ended", 0)
            r._close_session(123)
            manifest = json.loads(r._manifest_path(session["session_id"]).read_text(encoding="utf-8"))
            self.assertEqual(manifest["status"], "completed")
            self.assertEqual(len(manifest["segments"]), 1)
            self.assertEqual(manifest["segments"][0]["exit_reason"], "stream_ended")
            self.assertEqual(manifest["segments"][0]["integrity"]["status"], "ok")

    def test_empty_404_only_at_confirmed_end_does_not_mark_missing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            media = root / "captured.flv"
            media.write_bytes(b"fixture")
            end = root / "empty-end.flv"
            recorder = blm.FullRecorder(enabled=False, record_dir=directory)
            session = dict(room_id=123, session_id="123_test", status="completed", segments=[
                dict(path=str(media), integrity={"status": "ok"}),
                dict(path=str(end), integrity={"status": "invalid", "byte_size": 0},
                     exit_reason="stream_ended", exit_code=3419392776),
            ])
            with mock.patch.object(blm, "merge_segments_to_mp4", return_value=(True, "out")):
                recorder._package_session(session)
            self.assertEqual(session["package"]["status"], "completed")
            self.assertEqual(session["package"]["missing_segments"], [])
            self.assertEqual(session["package"]["empty_end_attempt"], str(end))

    def test_probe_file_degrades_when_ffprobe_missing(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "segment.flv"
            path.write_bytes(b"x")
            r = blm.FullRecorder(enabled=False, record_dir=d)
            with mock.patch.object(blm, '_media_tool', return_value=None):
                result = r._probe_file(str(path))
            self.assertEqual(result["status"], "unavailable")
            self.assertEqual(result["byte_size"], 1)

    def test_package_session_uses_title_streamer_and_cover(self):
        with tempfile.TemporaryDirectory() as d:
            segment = Path(d) / "123_20260816_000000.flv"
            segment.write_bytes(b"flv-data")
            cover = Path(d) / "cover.jpg"
            cover.write_bytes(b"image")
            session = {
                "session_id": "123_20260816_000000_111111",
                "room_id": 123,
                "title": "今晚标题",
                "streamer_name": "测试主播",
                "cover_path": str(cover),
                "segments": [{"path": str(segment), "integrity": {"status": "ok"}}],
                "package": {"status": "pending"},
            }
            recorder = blm.FullRecorder(enabled=False, record_dir=d)
            with mock.patch.object(recorder, "_write_manifest", return_value=True), \
                    mock.patch.object(blm, "merge_segments_to_mp4",
                                      return_value=(True, str(Path(d) / "done.mp4"))) as merge:
                recorder._package_session(session)

            self.assertEqual(session["package"]["status"], "completed")
            kwargs = merge.call_args.kwargs
            self.assertEqual(kwargs["title"], "今晚标题")
            self.assertEqual(kwargs["artist"], "测试主播")
            self.assertEqual(kwargs["cover_path"], cover)

    def test_missing_registered_segment_marks_output_partial(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            good = root / 'good.flv'
            good.write_bytes(b'fixture')
            missing = root / 'missing.flv'
            session = dict(room_id=123, session_id='123_test_1', segments=[
                dict(path=str(path), integrity={'status': 'ok'}) for path in (good, missing)])
            recorder = blm.FullRecorder(enabled=False, record_dir=directory)
            with mock.patch.object(blm, 'merge_segments_to_mp4', return_value=(True, 'out')) as merge:
                recorder._package_session(session)
            self.assertIn('部分录像', merge.call_args.args[1].name)
            self.assertEqual(session['package']['status'], 'partial')
            self.assertEqual(session['package']['missing_segments'], [str(missing)])
            self.assertTrue(good.exists())

    def test_package_failure_is_marked_for_restart_retry(self):
        with tempfile.TemporaryDirectory() as d:
            segment = Path(d) / "123_20260816_000000.flv"
            segment.write_bytes(b"flv-data")
            session = {
                "session_id": "123_20260816_000000_111111",
                "room_id": 123,
                "title": "今晚标题",
                "streamer_name": "测试主播",
                "segments": [{"path": str(segment), "integrity": {"status": "ok"}}],
                "package": {"status": "pending"},
            }
            recorder = blm.FullRecorder(enabled=False, record_dir=d)
            with mock.patch.object(recorder, "_write_manifest", return_value=True), \
                    mock.patch.object(blm, "merge_segments_to_mp4",
                                      return_value=(False, "FFmpeg 合并失败(rc=-1)")):
                recorder._package_session(session)

            self.assertEqual(session["package"]["status"], "retry_pending")
            self.assertEqual(session["package"]["attempts"], 1)
            self.assertIn("rc=-1", session["package"]["error"])


class TestWakeGapThreshold(unittest.TestCase):
    def test_normal_interval_and_network_quiet_period(self):
        self.assertEqual(blm.LiveMonitor._wake_gap_threshold(60, 60), 120)
        self.assertEqual(blm.LiveMonitor._wake_gap_threshold(60, 360), 540)


class TestExtractStreamUrl(unittest.TestCase):
    """extract_stream_url 从 getRoomPlayInfo 取流地址。"""

    def test_returns_first_url_when_present(self):
        client = FakeHTTPClient(responses={
            "getRoomPlayInfo": {"code": 0, "data": {
                "playurl_info": {"playurl": {"stream": [
                    {"format": [{"codec": [{"url_list": ["https://x.flv", "https://y.flv"]}]}]}
                ]}}
            }},
        })
        cooldown = StubCooldown()
        checker = blm.LiveChecker(client, cooldown)
        url = checker.extract_stream_url(123)
        self.assertEqual(url, "https://x.flv")

    def test_returns_none_when_no_stream(self):
        client = FakeHTTPClient(responses={
            "getRoomPlayInfo": {"code": 0, "data": {"playurl_info": {"playurl": {"stream": []}}}},
        })
        checker = blm.LiveChecker(client, StubCooldown())
        self.assertIsNone(checker.extract_stream_url(123))

    def test_returns_none_on_bad_code(self):
        client = FakeHTTPClient(responses={
            "getRoomPlayInfo": {"code": -412, "data": None},
        })
        checker = blm.LiveChecker(client, StubCooldown())
        self.assertIsNone(checker.extract_stream_url(123))


class TestFirstStreamUrl(unittest.TestCase):
    """_first_stream_url 遍历嵌套结构取第一个可用 URL。"""

    def test_picks_first_url(self):
        data = {"playurl_info": {"playurl": {"stream": [
            {"format": [{"codec": [{"url_list": ["https://a.flv"]}]}]},
            {"format": [{"codec": [{"url_list": ["https://b.flv"]}]}]},
        ]}}}
        self.assertEqual(blm.LiveChecker._first_stream_url(data), "https://a.flv")

    def test_none_when_empty(self):
        self.assertIsNone(blm.LiveChecker._first_stream_url({}))
        self.assertIsNone(blm.LiveChecker._first_stream_url({"playurl_info": None}))

    def test_accepts_object_url_list_and_prefers_flv(self):
        data = {"playurl_info": {"playurl": {"stream": [{"format": [
            {"format_name": "ts", "codec": [{"url_list": [{"url": "https://x/live.m3u8"}]}]},
            {"format_name": "flv", "codec": [{"url_list": [{"url": "https://x/live.flv"}]}]},
        ]}]}}}
        self.assertTrue(blm.LiveChecker._has_playurl(data))
        self.assertEqual(blm.LiveChecker._first_stream_url(data), "https://x/live.flv")

    def test_builds_url_from_current_bilibili_schema(self):
        data = {"playurl_info": {"playurl": {"stream": [{"format": [{
            "format_name": "flv",
            "codec": [{
                "base_url": "/live-bvc/test.flv?stream=1",
                "url_info": [
                    {"host": "https://cn-live.example.com", "extra": "&token=abc"},
                    {"host": "https://backup.example.com/", "extra": "&token=def"},
                ],
            }],
        }]}]}}}
        self.assertEqual(
            blm.LiveChecker._first_stream_url(data),
            "https://cn-live.example.com/live-bvc/test.flv?stream=1&token=abc",
        )


class TestNtfyNotifier(unittest.TestCase):
    """ntfy 推送叫醒：priority=5、冷却、未配置 no-op。"""

    def _capture(self, notifier):
        captured = {}

        class FakeResp:
            def read(self):
                return b"OK"
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["headers"] = req.headers
            captured["data"] = req.data
            captured["method"] = req.get_method()
            return FakeResp()

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            notifier._worker("https://ntfy.sh/test-topic", "🔴 开播", "房间123")
        return captured

    def test_disabled_is_noop(self):
        n = blm.NtfyNotifier(enabled=False, topic="x")
        self.assertFalse(n.is_configured)
        self.assertFalse(n.notify(123, "t", "m"))

    def test_empty_topic_is_noop(self):
        n = blm.NtfyNotifier(enabled=True, topic="")
        self.assertFalse(n.is_configured)
        self.assertFalse(n.notify(123, "t", "m"))

    def test_worker_sends_priority5(self):
        n = blm.NtfyNotifier(enabled=True, topic="bili-monitor-abc")
        url = f"{n._server}/{n._topic}"
        cap = self._capture(n)
        # _capture 用固定 URL 调 worker，这里覆盖回 notifier 真实 URL 验证头/数据
        cap2 = {}
        class FakeResp:
            def read(self):
                return b"OK"
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False
        def fake_urlopen(req, timeout=None):
            cap2["url"] = req.full_url
            cap2["headers"] = req.headers
            cap2["data"] = req.data
            return FakeResp()
        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            n._worker(url, "🔴 开播", "房间123")
        self.assertEqual(cap2["url"], "https://ntfy.sh/bili-monitor-abc")
        self.assertEqual(cap2["headers"].get("Priority"), "5")
        self.assertEqual(cap2["headers"].get("Title"), "Bili Live")
        cap2["headers"]["Title"].encode("latin-1")
        self.assertIn("房间123", cap2["data"].decode("utf-8"))

    def test_cooldown_blocks_repeat(self):
        n = blm.NtfyNotifier(enabled=True, topic="x", cooldown=3600)
        # Check scheduling without starting a real notification worker.
        with mock.patch.object(blm.threading.Thread, "start") as start:
            self.assertTrue(n.notify(123, "t", "m"))
            self.assertFalse(n.notify(123, "t", "m"))
            self.assertTrue(n.notify(456, "t", "m"))
            self.assertEqual(start.call_count, 2)

    def test_worker_swallows_error(self):
        n = blm.NtfyNotifier(enabled=True, topic="x")
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("x")):
            n._worker("https://ntfy.sh/x", "t", "m")  # 不抛


class TestPhoneNotifier(unittest.TestCase):
    """Twilio 电话叫醒：Basic Auth、Calls API、冷却、未配置 no-op。"""

    def test_disabled_noop(self):
        p = blm.PhoneNotifier(enabled=False)
        self.assertFalse(p.is_configured)
        self.assertFalse(p.call(123))

    def test_missing_creds_noop(self):
        # 开了但凭证不全 → no-op
        p = blm.PhoneNotifier(enabled=True, account_sid="sid", auth_token="t",
                              from_number="", to_number="+86x", twiml_url="u")
        self.assertFalse(p.is_configured)

    def test_worker_calls_twilio_with_basic_auth(self):
        p = blm.PhoneNotifier(
            enabled=True, account_sid="ACxxx", auth_token="secret",
            from_number="+1555", to_number="+86139", twiml_url="https://twiml.bin/x",
        )
        captured = {}

        class FakeResp:
            def read(self):
                return b"{}"
            def __enter__(self):
                return self
            def __exit__(self, *a):
                return False

        def fake_urlopen(req, timeout=None):
            captured["url"] = req.full_url
            captured["headers"] = req.headers
            captured["data"] = req.data.decode("utf-8")
            return FakeResp()

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen):
            p._worker(123)
        self.assertIn("api.twilio.com", captured["url"])
        self.assertIn("ACxxx", captured["url"])
        self.assertIn("Calls.json", captured["url"])
        # Basic Auth header 存在且含 base64(sid:token)
        auth = captured["headers"].get("Authorization", "")
        self.assertTrue(auth.startswith("Basic "))
        import base64 as _b64
        decoded = _b64.b64decode(auth[6:]).decode()
        self.assertEqual(decoded, "ACxxx:secret")
        # 请求体含 To/From/Url
        self.assertIn("To=%2B86139", captured["data"])  # + 被编码成 %2B
        self.assertIn("Url=https", captured["data"])

    def test_cooldown_blocks_repeat(self):
        p = blm.PhoneNotifier(
            enabled=True, account_sid="s", auth_token="t",
            from_number="+1", to_number="+86", twiml_url="u", cooldown=3600,
        )
        with mock.patch.object(blm.threading.Thread, "start") as start:
            self.assertTrue(p.call(123))
            self.assertFalse(p.call(123))
            start.assert_called_once()

    def test_worker_swallows_error(self):
        p = blm.PhoneNotifier(
            enabled=True, account_sid="s", auth_token="t",
            from_number="+1", to_number="+86", twiml_url="u",
        )
        with mock.patch("urllib.request.urlopen", side_effect=urllib.error.URLError("x")):
            p._worker(123)  # 不抛


class TestEventLogging(unittest.TestCase):
    """验证 _log_event 标记 event=True，使业务事件能被 events.log 的过滤器选中。"""

    def test_log_event_marks_record(self):
        monitor, sf, hb = make_monitor()
        self.addCleanup(lambda: Path(sf).unlink(missing_ok=True))
        self.addCleanup(lambda: Path(hb).unlink(missing_ok=True))

        captured = []

        class CaptureHandler(logging.Handler):
            def emit(self, record):
                captured.append(record)

        handler = CaptureHandler()
        # 复刻 events.log 的过滤器：只收 event=True
        handler.addFilter(lambda record: getattr(record, "event", False))
        original_handlers = list(monitor._logger.handlers)
        for original in original_handlers:
            monitor._logger.removeHandler(original)
        monitor._logger.addHandler(handler)
        def restore_handlers():
            monitor._logger.removeHandler(handler)
            for original in original_handlers:
                monitor._logger.addHandler(original)
        self.addCleanup(restore_handlers)

        # 测试模块顶部 disable 了日志，这里临时恢复
        logging.disable(logging.NOTSET)
        try:
            monitor._log_event("开播事件")        # 应被过滤器选中
            monitor._logger.info("普通 info")      # 不应被选中
        finally:
            logging.disable(logging.CRITICAL)

        msgs = [r.getMessage() for r in captured]
        self.assertIn("开播事件", msgs)
        self.assertNotIn("普通 info", msgs)

    def test_paid_event_dedup_uses_event_identity(self):
        first = blm.DanmakuManager._event_dedup_suffix({"uid": 1, "event_id": "a"})
        second = blm.DanmakuManager._event_dedup_suffix({"uid": 1, "event_id": "b"})
        self.assertNotEqual(first, second)


class TestReliableNotifier(unittest.TestCase):
    class FakeFeishu:
        def __init__(self, succeed=False):
            self.succeed = succeed
            self.calls = []

        @property
        def is_configured(self):
            return True

        def _should_dedup(self, key):
            return False

        def reset_dedup(self, key):
            pass

        def send_alert(self, title, content, dedup_key=""):
            self.calls.append((title, content, dedup_key))
            return self.succeed

    def test_failed_message_survives_restart_and_retries(self):
        with tempfile.TemporaryDirectory() as td:
            outbox = str(Path(td) / "outbox.json")
            failed = self.FakeFeishu(succeed=False)
            relay_calls = []
            first = blm.ReliableNotifier(
                failed, outbox, relay_notify=lambda *args: relay_calls.append(args)
            )
            self.assertTrue(first.send_alert("开播", "正文", "live_1"))
            self.assertEqual(first.pending_count, 1)
            self.assertEqual(len(relay_calls), 1)

            recovered = self.FakeFeishu(succeed=True)
            second = blm.ReliableNotifier(recovered, outbox)
            self.assertEqual(second.pending_count, 1)
            for item in second._pending.values():
                item["next_attempt"] = 0
            self.assertEqual(second.retry_pending(), 0)
            self.assertEqual(recovered.calls[-1], ("开播", "正文", ""))
            self.assertEqual(len(relay_calls), 1)

    def test_enqueue_coalesces_same_dedup_key_and_avoids_duplicate_robin(self):
        with tempfile.TemporaryDirectory() as td:
            outbox = str(Path(td) / "outbox.json")
            failed = self.FakeFeishu(succeed=False)
            relay_calls = []
            notifier = blm.ReliableNotifier(
                failed, outbox, relay_notify=lambda *args: relay_calls.append(args)
            )
            notifier.send_alert("异常", "连续 3 次异常", "target_probe_failed:fixture-room")
            notifier.send_alert("异常", "连续 4 次异常", "target_probe_failed:fixture-room")
            notifier.send_alert("异常", "连续 5 次异常", "target_probe_failed:fixture-room")

            self.assertEqual(notifier.pending_count, 1)
            self.assertEqual(len(relay_calls), 1)
            item = next(iter(notifier._pending.values()))
            self.assertEqual(item["content"], "连续 5 次异常")

    def test_target_fault_backoff_and_post_retry_dedup(self):
        with tempfile.TemporaryDirectory() as td:
            sender = blm.FeishuNotifier(webhook_url="fixture")
            relay = mock.Mock()
            sending = mock.Mock(side_effect=[blm.FeishuError("offline"), blm.FeishuError("offline"), None])
            sender._send_webhook = sending
            notifier = blm.ReliableNotifier(sender, str(Path(td)/"outbox.json"), relay_notify=relay)
            key = "target_probe_failed:1"
            with mock.patch.object(blm.time,"time",return_value=10000) as clock:
                for offset in (0,31,60,80):
                    clock.return_value=10000+offset
                    notifier.send_alert("故障",str(offset),key)
                    notifier.retry_pending()
                self.assertEqual(sending.call_count,2)
                row = next(iter(notifier._pending.values()))
                self.assertEqual((row["attempts"],row["content"],row["next_attempt"]),(1,"80",10091))
                clock.return_value=10092
                self.assertEqual(notifier.retry_pending(),0)
                clock.return_value=10120
                notifier.send_alert("故障","new",key)
                notifier.retry_pending()
                self.assertEqual(sending.call_count,3)
                self.assertEqual(relay.call_count,1)

    def test_load_coalesces_duplicate_dedup_keys_and_cancel_pending(self):
        with tempfile.TemporaryDirectory() as td:
            outbox = Path(td) / "outbox.json"
            now = blm.time.time()
            outbox.write_text(json.dumps({
                "pending": [
                    {"id": "a", "title": "t", "content": "c1", "dedup_key": "target_probe_failed:1", "created_at": now - 60, "attempts": 0, "next_attempt": 0},
                    {"id": "b", "title": "t", "content": "c2", "dedup_key": "target_probe_failed:1", "created_at": now - 10, "attempts": 0, "next_attempt": 0},
                    {"id": "c", "title": "t", "content": "keep", "dedup_key": "other", "created_at": now - 5, "attempts": 0, "next_attempt": 0},
                ]
            }, ensure_ascii=False), encoding="utf-8")
            notifier = blm.ReliableNotifier(self.FakeFeishu(succeed=False), str(outbox))
            self.assertEqual(notifier.pending_count, 2)
            self.assertEqual(notifier.cancel_pending("target_probe_failed:1"), 1)
            self.assertEqual(notifier.pending_count, 1)
            self.assertEqual(next(iter(notifier._pending.values()))["dedup_key"], "other")

    def test_network_down_does_not_spam_target_probe_failed_and_recovery_cancels_pending(self):
        with tempfile.TemporaryDirectory() as td:
            sf = str(Path(td) / "state.json")
            hb = str(Path(td) / "hb.json")
            outbox = str(Path(td) / "outbox.json")
            monitor = blm.LiveMonitor(
                room_ids=[101, 102], interval=60,
                auto_open=False, local_notify=False,
                state_file=sf, heartbeat_file=hb,
            )
            monitor._notifier = blm.ReliableNotifier(self.FakeFeishu(succeed=False), outbox)
            monitor._checker = mock.Mock()
            with blm.concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                monitor._check_pool = pool

                # 全网断网连续 5 轮：不产生逐房间 target_probe_failed 待发通知
                monitor._checker.check = lambda rid: (blm.CheckResult.NETWORK_DOWN, None)
                for _ in range(5):
                    self.assertFalse(monitor._check_all_rooms())
                self.assertEqual(monitor._notifier.pending_count, 0)

                # 网络恢复，但 101 持续单房间异常、102 正常：只为 101 合并保留 1 条待发通知
                monitor._rooms[101].probe_failure_streak = 0
                monitor._rooms[102].probe_failure_streak = 0
                def one_room_limited(rid):
                    if rid == 101:
                        return blm.CheckResult.RATE_LIMITED, None
                    return blm.CheckResult.NOT_LIVE, blm.LiveStatus(is_live=False, live_status=0, room_id=rid)
                monitor._checker.check = one_room_limited
                for _ in range(4):
                    self.assertTrue(monitor._check_all_rooms())
                self.assertEqual(monitor._notifier.pending_count, 1)
                self.assertEqual(next(iter(monitor._notifier._pending.values()))["dedup_key"], "target_probe_failed:101")

                # 101 恢复正常：自动撤销队列中尚未发出的过时 target_probe_failed 告警
                monitor._checker.check = lambda rid: (blm.CheckResult.NOT_LIVE, blm.LiveStatus(is_live=False, live_status=0, room_id=rid))
                self.assertTrue(monitor._check_all_rooms())
                pending_keys = [item["dedup_key"] for item in monitor._notifier._pending.values()]
                self.assertNotIn("target_probe_failed:101", pending_keys)


class TestNewReliabilityEdges(unittest.TestCase):
    def test_replay_segments_follow_mtime_and_exclude_active(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            paths = [root / "seg_000.flv", root / "seg_001.flv", root / "seg_002.flv"]
            for path in paths:
                path.write_bytes(b"x")
            # 环形覆盖后编号顺序与时间顺序不同：002 最旧、000 次之、001 正在写。
            os.utime(paths[2], (10, 10))
            os.utime(paths[0], (20, 20))
            os.utime(paths[1], (30, 30))
            ordered = blm.ReplayRecorder._ordered_completed_segments(root, recorder_running=True)
            self.assertEqual([p.name for p in ordered], ["seg_002.flv", "seg_000.flv"])

    def test_ntfy_failure_releases_cooldown(self):
        notifier = blm.NtfyNotifier(enabled=True, topic="topic")
        error = urllib.error.HTTPError("https://example.invalid", 429, "Too Many Requests", {}, None)
        for failure in (urllib.error.URLError("down"), error):
            notifier._last_sent[1] = 123.0
            with mock.patch("urllib.request.urlopen", side_effect=failure):
                notifier._worker("https://example.invalid/topic", "t", "m", 1, 123.0)
            self.assertNotIn(1, notifier._last_sent)
        self.assertTrue(error.closed)

    def test_phone_failure_releases_cooldown(self):
        notifier = blm.PhoneNotifier(
            enabled=True, account_sid="s", auth_token="t",
            from_number="+1", to_number="+86", twiml_url="u",
        )
        error = urllib.error.HTTPError("https://example.invalid", 401, "Unauthorized", {}, None)
        for failure in (urllib.error.URLError("down"), error):
            notifier._last_sent[1] = 123.0
            with mock.patch("urllib.request.urlopen", side_effect=failure):
                notifier._worker(1, 123.0)
            self.assertNotIn(1, notifier._last_sent)
        self.assertTrue(error.closed)

    def test_summary_no_data_is_distinct_from_send_failure(self):
        monitor, sf, hb = make_monitor()
        self.addCleanup(lambda: Path(sf).unlink(missing_ok=True))
        self.addCleanup(lambda: Path(hb).unlink(missing_ok=True))
        with mock.patch.object(monitor._summarizer, "build_content", return_value=None):
            self.assertIsNone(monitor._send_summary("weekly"))

    def test_outbox_falls_back_to_jsonl_when_atomic_write_fails(self):
        with tempfile.TemporaryDirectory() as td:
            outbox = str(Path(td) / "outbox.json")
            fallback = str(Path(td) / "fallback.jsonl")
            failed = TestReliableNotifier.FakeFeishu(succeed=False)
            notifier = blm.ReliableNotifier(failed, outbox, fallback_file=fallback)
            with mock.patch.object(blm, "atomic_write_json", return_value=False):
                self.assertTrue(notifier.send_alert("标题", "正文", "key"))
            self.assertTrue(Path(fallback).exists())
            recovered = blm.ReliableNotifier(failed, outbox, fallback_file=fallback)
            self.assertEqual(recovered.pending_count, 1)

    def test_once_is_notification_dry_run(self):
        monitor, sf, hb = make_monitor()
        self.addCleanup(lambda: Path(sf).unlink(missing_ok=True))
        self.addCleanup(lambda: Path(hb).unlink(missing_ok=True))
        original = monitor._notifier
        status = blm.LiveStatus(is_live=True, live_status=1, title="测试", room_id=123)
        with mock.patch.object(blm.LiveChecker, "check", return_value=(blm.CheckResult.LIVE, status)):
            self.assertEqual(monitor.run_once(), 0)
        self.assertEqual(original.alerts, [])
        self.assertIs(monitor._notifier, original)

    def test_crash_budget_opens_circuit(self):
        with tempfile.TemporaryDirectory() as td:
            history = str(Path(td) / "history.json")
            circuit = str(Path(td) / "circuit.json")
            with (mock.patch.object(blm, "CRASH_HISTORY_FILE", history),
                  mock.patch.object(blm, "CRASH_CIRCUIT_FILE", circuit)):
                for index in range(blm.MAX_CRASHES_PER_WINDOW):
                    count, opened = blm.register_process_crash(1000 + index)
                self.assertEqual(count, blm.MAX_CRASHES_PER_WINDOW)
                self.assertGreater(opened, 0)
                self.assertGreater(blm.crash_circuit_remaining(1010), 0)

    def test_replay_cleanup_removes_only_expired_clips(self):
        with tempfile.TemporaryDirectory() as td:
            old = Path(td) / "old.flv"
            fresh = Path(td) / "fresh.flv"
            old.write_bytes(b"x")
            fresh.write_bytes(b"x")
            os.utime(old, (1, 1))
            recorder = blm.ReplayRecorder(enabled=False, clip_dir=td, retention_days=30)
            recorder._cleanup_old_clips()
            self.assertFalse(old.exists())
            self.assertTrue(fresh.exists())

    def test_legacy_summary_date_migrates_to_period_label(self):
        monitor, sf, hb = make_monitor()
        self.addCleanup(lambda: Path(sf).unlink(missing_ok=True))
        self.addCleanup(lambda: Path(hb).unlink(missing_ok=True))
        marker = monitor._normalize_summary_marker("weekly", "2026-07-13")
        self.assertEqual(marker, monitor._summary_period_label("weekly", blm.datetime(2026, 7, 13)))

    def test_websocket_open_disables_idle_read_timeout(self):
        client = object.__new__(blm.DanmakuClient)
        client._room_id = 1
        client._real_room_id = 1
        client._uid = 0
        client._token = ""
        client._logger = logging.getLogger("test-ws")
        client._running = False
        sock = mock.Mock()
        ws = mock.Mock(sock=sock)
        client._on_open(ws)
        sock.settimeout.assert_called_once_with(None)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class ToastTextTests(unittest.TestCase):
    def test_toast_passes_unicode_text_via_environment(self):
        notifier = object.__new__(blm.LocalNotifier)
        notifier._logger = mock.Mock()
        title = "中文 ‘引号’"
        body = "换行\n'文本'"
        with mock.patch.object(blm.subprocess, "run", return_value=mock.Mock(returncode=0)) as run:
            self.assertTrue(notifier._notify_burnttoast(title, body))
            self.assertTrue(notifier._notify_native(title, body))
        for args, kwargs in run.call_args_list:
            self.assertNotIn(title, args[0][-1])
            self.assertNotIn(body, args[0][-1])
            self.assertEqual(kwargs["env"]["MONITORSUITE_TOAST_TITLE"], title)
            self.assertEqual(kwargs["env"]["MONITORSUITE_TOAST_BODY"], body)
