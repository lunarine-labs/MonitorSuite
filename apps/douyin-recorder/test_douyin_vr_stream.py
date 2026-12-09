import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock


APP_ROOT = pathlib.Path(__file__).resolve().parent
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))

from src import spider, stream  # noqa: E402


def make_stream_data(*, hls: str, flv: str, bitrate: int) -> dict:
    return {
        "main": {
            "hls": hls,
            "flv": flv,
            "sdk_params": json.dumps({"vbitrate": bitrate}),
        }
    }


class DouyinVrParserTests(unittest.TestCase):
    def test_follow_page_and_direct_link_use_same_numeric_room_id(self):
        self.assertEqual(spider._douyin_web_rid('https://www.douyin.com/follow/live/123456?anchor_id=789'), '123456')
        self.assertEqual(spider._douyin_web_rid('https://live.douyin.com/123456/'), '123456')
        with self.assertRaises(ValueError):
            spider._douyin_web_rid('https://www.douyin.com/user/123456')

    def test_pull_datas_audio_is_normalized_and_not_offered_with_video(self):
        for with_video in (False, True):
            qualities = {'ao': make_stream_data(hls='https://cdn/audio.m3u8', flv='', bitrate=0)}
            if with_video:
                qualities['hd'] = make_stream_data(hls='https://cdn/video.m3u8', flv='', bitrate=1000)
            room = {'status': 2, 'stream_url': {'pull_datas': {
                'mobile': {'stream_data': {'data': qualities}}
            }}}
            result = spider._prepare_douyin_stream_urls(room)
            self.assertEqual(result['audio_only_stream'], not with_video)
            self.assertEqual(list(result['stream_url']['hls_pull_url_map']), ['hd'] if with_video else ['AUDIO'])

    def test_pull_streams_are_sorted_by_bitrate(self):
        payload = {
            "data": {
                "low": make_stream_data(hls="https://cdn/low.m3u8", flv="", bitrate=800),
                "high": make_stream_data(hls="https://cdn/high.m3u8", flv="https://cdn/high.flv", bitrate=2400),
            }
        }

        hls_map, flv_map = spider._parse_douyin_pull_streams(payload)

        self.assertEqual(list(hls_map), ["high", "low"])
        self.assertEqual(flv_map, {"high": "https://cdn/high.flv"})

    def test_double_stream_payload_is_marked_as_vr(self):
        room = {
            "status": 2,
            "stream_url": {
                "stream_orientation": 2,
                "pull_datas": {
                    "vr": {
                        "stream_data": json.dumps({
                            "data": {
                                "uhd": make_stream_data(
                                    hls="https://cdn/vr-uhd.m3u8",
                                    flv="https://cdn/vr-uhd.flv",
                                    bitrate=5000,
                                )
                            }
                        })
                    }
                },
            },
        }

        parsed = spider._prepare_douyin_stream_urls(room, prefer_vr=True)

        self.assertTrue(parsed["vr_stream"])
        self.assertEqual(parsed["stream_orientation"], 2)
        self.assertEqual(
            parsed["stream_url"]["hls_pull_url_map"]["uhd"],
            "https://cdn/vr-uhd.m3u8",
        )

    def test_portrait_orientation_is_not_mislabeled_as_vr(self):
        room = {
            "status": 2,
            "stream_url": {
                "stream_orientation": 2,
                "hls_pull_url_map": {"origin": "https://cdn/portrait.m3u8"},
                "flv_pull_url": {},
            },
        }

        parsed = spider._prepare_douyin_stream_urls(room)

        self.assertFalse(parsed.get("vr_stream", False))
        self.assertEqual(parsed["stream_orientation"], 2)


class DouyinSdkStreamDataParsingTests(unittest.TestCase):
    def test_stream_data_without_origin_uses_graded_qualities(self):
        """手机端 reflow 常见形态：没有 origin，只有 hd/sd 等分档画质。"""
        room = {
            "status": 2,
            "stream_url": {
                "live_core_sdk_data": {
                    "pull_data": {
                        "stream_data": json.dumps({
                            "data": {
                                "sd": make_stream_data(
                                    hls="https://cdn/sd.m3u8", flv="https://cdn/sd.flv", bitrate=1000,
                                ),
                                "hd": make_stream_data(
                                    hls="https://cdn/hd.m3u8", flv="https://cdn/hd.flv", bitrate=2000,
                                ),
                                "ao": make_stream_data(
                                    hls="https://cdn/audio.m3u8", flv="", bitrate=128,
                                ),
                            }
                        })
                    }
                },
            },
        }

        parsed = spider._prepare_douyin_stream_urls(room)

        self.assertEqual(list(parsed["stream_url"]["hls_pull_url_map"]), ["hd", "sd"])
        self.assertEqual(parsed["stream_url"]["flv_pull_url"]["hd"], "https://cdn/hd.flv")
        self.assertNotIn("ao", parsed["stream_url"]["hls_pull_url_map"])
        self.assertFalse(parsed.get("audio_only_stream", False))

    def test_stream_data_with_only_audio_quality_marks_voice_room(self):
        """语音直播（仅手机可看）：stream_data 只有 ao，没有任何视频档位。"""
        room = {
            "status": 2,
            "stream_url": {
                "live_core_sdk_data": {
                    "pull_data": {
                        "stream_data": json.dumps({
                            "data": {
                                "ao": make_stream_data(
                                    hls="https://cdn/audio.m3u8",
                                    flv="https://cdn/audio.flv",
                                    bitrate=0,
                                ),
                            }
                        })
                    }
                },
            },
        }

        parsed = spider._prepare_douyin_stream_urls(room)

        self.assertTrue(parsed["audio_only_stream"])
        self.assertEqual(parsed["stream_url"]["hls_pull_url_map"], {"AUDIO": "https://cdn/audio.m3u8"})
        self.assertEqual(parsed["stream_url"]["flv_pull_url"], {"AUDIO": "https://cdn/audio.flv"})

    def test_stream_data_with_origin_keeps_origin_first_with_codec(self):
        room = {
            "status": 2,
            "stream_url": {
                "live_core_sdk_data": {
                    "pull_data": {
                        "stream_data": json.dumps({
                            "data": {
                                "origin": {
                                    "main": {
                                        "hls": "https://cdn/origin.m3u8",
                                        "flv": "https://cdn/origin.flv",
                                        "sdk_params": json.dumps({"vbitrate": 9000, "VCodec": "h265"}),
                                    }
                                },
                                "hd": make_stream_data(
                                    hls="https://cdn/hd.m3u8", flv="", bitrate=2000,
                                ),
                            }
                        })
                    }
                },
            },
        }

        parsed = spider._prepare_douyin_stream_urls(room)
        hls_map = parsed["stream_url"]["hls_pull_url_map"]

        self.assertEqual(list(hls_map)[0], "ORIGIN")
        self.assertEqual(hls_map["ORIGIN"], "https://cdn/origin.m3u8&codec=h265")
        self.assertIn("hd", hls_map)

    def test_legacy_maps_stay_stable_for_desktop_rooms(self):
        """电脑端已有分档映射时，分档画质不得混入，避免画质按序号选择漂移。"""
        room = {
            "status": 2,
            "stream_url": {
                "hls_pull_url_map": {"FULL_HD1": "https://cdn/full-hd1.m3u8"},
                "flv_pull_url": {"FULL_HD1": "https://cdn/full-hd1.flv"},
                "live_core_sdk_data": {
                    "pull_data": {
                        "stream_data": json.dumps({
                            "data": {
                                "origin": {
                                    "main": {
                                        "hls": "https://cdn/origin.m3u8",
                                        "flv": "",
                                        "sdk_params": json.dumps({"vbitrate": 9000}),
                                    }
                                },
                                "hd": make_stream_data(
                                    hls="https://cdn/hd.m3u8", flv="", bitrate=2000,
                                ),
                            }
                        })
                    }
                },
            },
        }

        parsed = spider._prepare_douyin_stream_urls(room)

        self.assertEqual(
            list(parsed["stream_url"]["hls_pull_url_map"]),
            ["ORIGIN", "FULL_HD1"],
        )

    def test_single_hls_pull_url_is_used_as_last_resort(self):
        room = {
            "status": 2,
            "stream_url": {"hls_pull_url": "https://cdn/single.m3u8"},
        }

        parsed = spider._prepare_douyin_stream_urls(room)

        self.assertEqual(
            parsed["stream_url"]["hls_pull_url_map"],
            {"ORIGIN": "https://cdn/single.m3u8"},
        )

    def test_mobile_camel_case_payload_is_normalized(self):
        """手机端字段名变化时仍应生成录制器使用的 snake_case URL 映射。"""
        room = {
            "status": 2,
            "streamUrl": {
                "streamOrientation": 1,
                "liveCoreSdkData": {
                    "pullData": {
                        "streamData": json.dumps({
                            "data": {
                                "hd": {
                                    "main": {
                                        "hlsUrl": "https://cdn/mobile-hd.m3u8",
                                        "flvUrl": "https://cdn/mobile-hd.flv",
                                        "sdkParams": json.dumps({"vbitrate": 2000}),
                                    }
                                }
                            }
                        })
                    }
                },
            },
        }

        parsed = spider._prepare_douyin_stream_urls(room)

        self.assertEqual(parsed["stream_url"]["hls_pull_url_map"]["hd"],
                         "https://cdn/mobile-hd.m3u8")
        self.assertEqual(parsed["stream_url"]["flv_pull_url"]["hd"],
                         "https://cdn/mobile-hd.flv")

    def test_single_camel_case_flv_url_is_used_as_last_resort(self):
        room = {
            "status": 2,
            "streamUrl": {"flvPullUrl": "https://cdn/single.flv"},
        }

        parsed = spider._prepare_douyin_stream_urls(room)

        self.assertEqual(parsed["stream_url"]["flv_pull_url"],
                         {"ORIGIN": "https://cdn/single.flv"})


class DouyinMobileFallbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Payload dumps must land in a scratch directory, never in the live logs/.
        self.debug_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.debug_dir.cleanup)
        for patcher in (
            mock.patch.object(spider, "REFLOW_DEBUG_DIR", self.debug_dir.name),
            mock.patch.object(spider, "DOUYIN_REFLOW_RETRY_DELAYS", (0, 0)),
            mock.patch("src.spider.get_xbogus", new=mock.AsyncMock(return_value="xsigned")),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        spider._reflow_debug_last_dump.clear()

    async def test_reflow_request_retries_transport_failure_then_alternate_signature(self):
        """请求本身失败（超时/空响应）时，同一轮内换 HTTP 版本与签名方案重试，而不是直接放弃。"""
        calls = []
        live_payload = {
            "data": {
                "room": {
                    "status": 2,
                    "owner": {"nickname": "示例主播"},
                    "stream_url": {"hls_pull_url_map": {"HD1": "https://cdn/hd.m3u8"}, "flv_pull_url": {}},
                }
            }
        }

        async def flaky_request(*, url, http2=True, **_kwargs):
            calls.append((("X-Bogus=" in url) and "x_bogus" or "a_bogus", http2))
            if len(calls) == 1:
                return "ReadTimeout: timed out"  # async_req 把异常文本当响应返回
            if len(calls) == 2:
                return ""  # 空响应 = 风控
            return json.dumps(live_payload)

        with mock.patch("src.spider.async_req", new=flaky_request), \
                mock.patch("src.spider.ab_sign", return_value="signed"):
            room = await spider._get_douyin_app_room_data("7669554081391725327", "sec-user-id")

        self.assertEqual(calls, [("a_bogus", True), ("a_bogus", False), ("x_bogus", False)])
        self.assertEqual(room["mobile_fetch_plan"], "x_bogus/h1")
        self.assertEqual(room["stream_url"]["hls_pull_url_map"]["HD1"], "https://cdn/hd.m3u8")

    async def test_reflow_request_failure_lists_every_attempt_reason(self):
        async def always_timeout(**_kwargs):
            return "ConnectTimeout: unable to reach webcast.amemv.com"

        with mock.patch("src.spider.async_req", new=always_timeout), \
                mock.patch("src.spider.ab_sign", return_value="signed"):
            with self.assertRaises(RuntimeError) as raised:
                await spider._get_douyin_app_room_data("7669554081391725327", "sec-user-id")

        message = str(raised.exception)
        self.assertIn("after 3 attempts", message)
        self.assertIn("a_bogus/h2: 请求异常: ConnectTimeout", message)
        self.assertIn("x_bogus/h1", message)
        self.assertNotIn("Expecting value", message)

    async def test_live_room_without_media_dumps_payload_once(self):
        empty_payload = {
            "data": {
                "room": {
                    "status": 2,
                    "owner": {"nickname": "示例主播"},
                    "stream_url": {},
                }
            }
        }

        async def fake_request(**_kwargs):
            return json.dumps(empty_payload)

        with mock.patch("src.spider.async_req", new=fake_request), \
                mock.patch("src.spider.ab_sign", return_value="signed"):
            for _ in range(2):
                await spider._get_douyin_app_room_data_with_fallback(
                    "7669554081391725327", "sec-user-id", cookies="sessionid=x",
                )

        dumps = sorted(pathlib.Path(self.debug_dir.name).glob("*.json"))
        self.assertEqual(len(dumps), 1, "同一房间十分钟内只应留存一份样本")
        saved = json.loads(dumps[0].read_text(encoding="utf-8"))
        self.assertEqual(saved["room_id"], "7669554081391725327")
        self.assertEqual(len(saved["attempts"]), 2)
        self.assertEqual(saved["room"]["stream_url"], {})

    async def test_mobile_resolver_tries_anonymous_before_login_cookie(self):
        request_modes = []
        empty_payload = {
            "data": {"room": {"status": 2, "owner": {"nickname": "示例主播"}, "stream_url": {}}}
        }
        cookie_payload = {
            "data": {
                "room": {
                    "status": 2,
                    "owner": {"nickname": "示例主播"},
                    "stream_url": {
                        "hls_pull_url_map": {"origin": "https://cdn/cookie-fallback.m3u8"},
                        "flv_pull_url": {},
                    },
                }
            }
        }

        async def fake_request(*, headers, **_kwargs):
            has_cookie = bool(headers.get("Cookie"))
            request_modes.append("cookie" if has_cookie else "anonymous")
            return json.dumps(cookie_payload if has_cookie else empty_payload)

        with mock.patch("src.spider.async_req", new=fake_request), \
                mock.patch("src.spider.ab_sign", return_value="signed"):
            room = await spider._get_douyin_app_room_data_with_fallback(
                "7669554081391725327",
                "sec-user-id",
                cookies="sessionid=private-login-state",
            )

        self.assertEqual(request_modes, ["anonymous", "cookie"])
        self.assertEqual(room["mobile_fetch_mode"], "cookie")
        self.assertEqual(
            room["stream_url"]["hls_pull_url_map"]["origin"],
            "https://cdn/cookie-fallback.m3u8",
        )

    async def test_offline_short_link_is_verified_with_cookie(self):
        request_modes = []
        offline_payload = {
            "data": {
                "room": {
                    "status": 4,
                    "owner": {"nickname": "示例主播"},
                    "stream_url": {},
                }
            }
        }

        async def fake_request(*, headers, **_kwargs):
            request_modes.append("cookie" if headers.get("Cookie") else "anonymous")
            return json.dumps(offline_payload)

        with mock.patch("src.spider.async_req", new=fake_request), \
                mock.patch("src.spider.ab_sign", return_value="signed"):
            room = await spider._get_douyin_app_room_data_with_fallback(
                "7669554081391725327",
                "sec-user-id",
                cookies="sessionid=private-login-state",
            )

        self.assertEqual(request_modes, ["anonymous", "cookie"])
        self.assertEqual(room["status"], 4)
        self.assertEqual(room["mobile_fetch_mode"], "cookie")
        self.assertIn("mobile_fetch_attempts", room)

    async def test_anonymous_offline_can_be_live_with_cookie(self):
        responses = [{"status": 4}, {"status": 2, "stream_url": {
            "flv_pull_url": {"ORIGIN": "https://cdn.example/live.flv"}}}]
        with mock.patch("src.spider._get_douyin_app_room_data", new=mock.AsyncMock(side_effect=responses)) as fetch:
            room = await spider._get_douyin_app_room_data_with_fallback("room", "uid", cookies="fixture")
        self.assertEqual(fetch.await_count, 2)
        self.assertEqual(room["status"], 2)
        self.assertEqual(room["mobile_fetch_mode"], "cookie")

    async def test_missing_mobile_status_is_not_offline(self):
        with mock.patch("src.spider._get_douyin_app_room_data", new=mock.AsyncMock(return_value={})), \
                self.assertRaises(RuntimeError):
            await spider._get_douyin_app_room_data_with_fallback("room", "uid")

    async def test_live_room_without_media_reports_both_attempts(self):
        request_modes = []
        empty_payload = {
            "data": {
                "room": {
                    "status": 2,
                    "owner": {"nickname": "示例主播"},
                    "stream_url": {},
                }
            }
        }

        async def fake_request(*, headers, **_kwargs):
            request_modes.append("cookie" if headers.get("Cookie") else "anonymous")
            return json.dumps(empty_payload)

        with mock.patch("src.spider.async_req", new=fake_request), \
                mock.patch("src.spider.ab_sign", return_value="signed"):
            room = await spider._get_douyin_app_room_data_with_fallback(
                "7669554081391725327",
                "sec-user-id",
                cookies="sessionid=private-login-state",
            )

        self.assertEqual(request_modes, ["anonymous", "cookie"])
        self.assertEqual(room["mobile_fetch_mode"], "none")
        self.assertEqual(len(room["mobile_fetch_attempts"]), 2)
        self.assertTrue(room["mobile_fetch_attempts"][0].startswith("anonymous:"))
        self.assertTrue(room["mobile_fetch_attempts"][1].startswith("cookie:"))

    async def test_empty_desktop_room_uses_mobile_reflow_stream(self):
        web_payload = {
            "data": {
                "data": [],
                "room_status": 1,
                "enter_room_id": "7669554081391725327",
                "user": {
                    "nickname": "示例主播",
                    "sec_uid": "sec-user-id",
                },
            }
        }
        app_payload = {
            "data": {
                "room": {
                    "status": 2,
                    "title": "手机端特殊直播",
                    "owner": {"nickname": "示例主播"},
                    "stream_url": {
                        "stream_orientation": 2,
                        "hls_pull_url_map": {"origin": "https://cdn/mobile.m3u8"},
                        "flv_pull_url": {},
                    },
                }
            }
        }

        async def fake_request(*, url, **_kwargs):
            if "/web/enter/" in url:
                return json.dumps(web_payload)
            if "/reflow/info/" in url:
                return json.dumps(app_payload)
            raise AssertionError(f"unexpected request: {url}")

        with mock.patch("src.spider.async_req", new=fake_request), \
                mock.patch("src.spider.ab_sign", return_value="signed"):
            room = await spider.get_douyin_web_stream_data("https://live.douyin.com/910002")

        self.assertTrue(room["mobile_only_stream"])
        self.assertFalse(room.get("vr_stream", False))
        self.assertEqual(room["stream_url"]["hls_pull_url_map"]["origin"], "https://cdn/mobile.m3u8")

    async def test_reflow_graded_qualities_without_origin_are_recordable(self):
        """完整链路：reflow 只给 hd/sd（无 origin、无旧映射）也必须能录。"""
        web_payload = {
            "data": {
                "data": [],
                "room_status": 1,
                "enter_room_id": "7669554081391725327",
                "user": {"nickname": "示例主播", "sec_uid": "sec-user-id"},
            }
        }
        app_payload = {
            "data": {
                "room": {
                    "status": 2,
                    "title": "手机端特殊直播",
                    "owner": {"nickname": "示例主播"},
                    "stream_url": {
                        "live_core_sdk_data": {
                            "pull_data": {
                                "stream_data": json.dumps({
                                    "data": {
                                        "hd": make_stream_data(
                                            hls="https://cdn/mobile-hd.m3u8",
                                            flv="https://cdn/mobile-hd.flv",
                                            bitrate=2000,
                                        ),
                                        "sd": make_stream_data(
                                            hls="https://cdn/mobile-sd.m3u8",
                                            flv="",
                                            bitrate=1000,
                                        ),
                                    }
                                })
                            }
                        },
                    },
                }
            }
        }

        async def fake_request(*, url, **_kwargs):
            if "/web/enter/" in url:
                return json.dumps(web_payload)
            if "/reflow/info/" in url:
                return json.dumps(app_payload)
            raise AssertionError(f"unexpected request: {url}")

        with mock.patch("src.spider.async_req", new=fake_request), \
                mock.patch("src.spider.ab_sign", return_value="signed"):
            room = await spider.get_douyin_web_stream_data("https://live.douyin.com/910002")

        self.assertTrue(room["mobile_only_stream"])
        self.assertNotIn("unrecordable", room)
        self.assertEqual(
            list(room["stream_url"]["hls_pull_url_map"]),
            ["hd", "sd"],
        )

    async def test_reflow_with_empty_stream_url_reports_parse_reason(self):
        web_payload = {
            "data": {
                "data": [],
                "room_status": 1,
                "enter_room_id": "7669554081391725327",
                "user": {"nickname": "示例主播", "sec_uid": "sec-user-id"},
            }
        }
        app_payload = {
            "data": {
                "room": {
                    "status": 2,
                    "owner": {"nickname": "示例主播"},
                    "stream_url": {},
                }
            }
        }

        async def fake_request(*, url, **_kwargs):
            if "/web/enter/" in url:
                return json.dumps(web_payload)
            if "/reflow/info/" in url:
                return json.dumps(app_payload)
            raise AssertionError(f"unexpected request: {url}")

        with mock.patch("src.spider.async_req", new=fake_request), \
                mock.patch("src.spider.ab_sign", return_value="signed"):
            room = await spider.get_douyin_web_stream_data("https://live.douyin.com/910002")

        self.assertTrue(room["unrecordable"])
        self.assertEqual(room["unrecordable_reason"], "mobile_reflow_no_media_parsed")
        self.assertIn("stream_url 为空", room["unrecordable_detail"])

    async def test_missing_ids_reports_distinct_reason(self):
        web_payload = {
            "data": {
                "data": [],
                "room_status": 1,
                "user": {"nickname": "示例主播"},
            }
        }

        async def fake_request(*, url, **_kwargs):
            if "/web/enter/" in url:
                return json.dumps(web_payload)
            raise AssertionError(f"reflow must not be called: {url}")

        with mock.patch("src.spider.async_req", new=fake_request), \
                mock.patch("src.spider._dump_reflow_payload") as dump, \
                mock.patch("src.spider.ab_sign", return_value="signed"):
            room = await spider.get_douyin_web_stream_data("https://live.douyin.com/910002")

        self.assertTrue(room["unrecordable"])
        self.assertEqual(room["unrecordable_reason"], "mobile_reflow_missing_ids")
        self.assertIn("room_id", room["unrecordable_detail"])
        dump.assert_called_once()

    async def test_live_desktop_room_without_media_automatically_uses_mobile(self):
        payload = {'data': {'data': [{'status': 2, 'id_str': '1234567890123456789',
                                     'title': 'test title', 'owner': {'sec_uid': 'expected', 'nickname': 'test'},
                                     'stream_url': {}}], 'user': {'nickname': 'test'}}}
        mobile = {'status': 2, 'title': 'test title', 'stream_url': {'flv_pull_url': {'ORIGIN': 'https://example.test/live'}}}
        with mock.patch('src.spider.async_req', new=mock.AsyncMock(return_value=json.dumps(payload))), \
                mock.patch('src.spider.ab_sign', return_value='signed'), \
                mock.patch('src.spider._get_douyin_app_room_data_with_fallback', new=mock.AsyncMock(return_value=mobile)) as resolver:
            room = await spider.get_douyin_web_stream_data('https://live.douyin.com/123', cookies='fixture')
        self.assertTrue(room['mobile_only_stream'])
        self.assertEqual(resolver.call_args.args[:2], ('1234567890123456789', 'expected'))

    async def test_desktop_media_does_not_make_mobile_request(self):
        payload = {'data': {'data': [{'status': 2, 'stream_url': {'flv_pull_url': {'ORIGIN': 'https://example.test/live'}}}],
                           'user': {'nickname': 'test'}}}
        with mock.patch('src.spider.async_req', new=mock.AsyncMock(return_value=json.dumps(payload))), \
                mock.patch('src.spider.ab_sign', return_value='signed'), \
                mock.patch('src.spider._get_douyin_app_room_data_with_fallback', new=mock.AsyncMock()) as resolver:
            room = await spider.get_douyin_web_stream_data('https://live.douyin.com/123', cookies='fixture')
        self.assertTrue(room['stream_url']['flv_pull_url'])
        resolver.assert_not_called()

    async def test_mobile_offline_overrides_stale_desktop_live(self):
        payload = {'data': {'data': [], 'room_status': 1, 'enter_room_id': '123',
                           'user': {'nickname': 'test', 'sec_uid': 'expected'}}}
        with mock.patch('src.spider.async_req', new=mock.AsyncMock(return_value=json.dumps(payload))), \
                mock.patch('src.spider.ab_sign', return_value='signed'), \
                mock.patch('src.spider._get_douyin_app_room_data_with_fallback', new=mock.AsyncMock(return_value={'status': 4})):
            room = await spider.get_douyin_web_stream_data('https://live.douyin.com/123', cookies='fixture')
        self.assertFalse(room['is_live'])
        self.assertFalse(room.get('unrecordable', False))

    async def test_qr_seed_resolves_missing_id_only_with_matching_owner(self):
        payload = {'data': {'data': [], 'room_status': 1, 'enter_room_id': '',
                           'qrcode_url': 'https://p3-pc.douyinpic.com/img/aweme-qrcode/Abc1234567890123456789~c5.webp',
                           'user': {'nickname': 'test', 'sec_uid': 'expected'}}}
        for owner, success in [('expected', True), ('different', False), ('', False)]:
            mobile = {'status': 2, 'owner': {'sec_uid': owner},
                      'stream_url': {'flv_pull_url': {'ORIGIN': 'https://example.test/live.flv'}}}
            with mock.patch('src.spider.async_req', new=mock.AsyncMock(return_value=json.dumps(payload))), \
                    mock.patch('src.spider.ab_sign', return_value='signed'), \
                    mock.patch('src.spider._get_douyin_app_room_data_with_fallback', new=mock.AsyncMock(return_value=mobile)) as resolver:
                room = await spider.get_douyin_web_stream_data('https://live.douyin.com/123', cookies='fixture')
            self.assertEqual(bool(room.get('stream_url')), success)
            self.assertEqual(resolver.call_args.args[:2], ('1234567890123456789', 'expected'))

    async def test_reflow_request_failure_reports_request_reason(self):
        web_payload = {
            "data": {
                "data": [],
                "room_status": 1,
                "enter_room_id": "7669554081391725327",
                "user": {"nickname": "示例主播", "sec_uid": "sec-user-id"},
            }
        }

        async def fake_request(*, url, **_kwargs):
            if "/web/enter/" in url:
                return json.dumps(web_payload)
            if "/reflow/info/" in url:
                return ""  # 触发风控空响应
            raise AssertionError(f"unexpected request: {url}")

        with mock.patch("src.spider.async_req", new=fake_request), \
                mock.patch("src.spider.ab_sign", return_value="signed"):
            room = await spider.get_douyin_web_stream_data("https://live.douyin.com/910002")

        self.assertTrue(room["unrecordable"])
        self.assertEqual(room["unrecordable_reason"], "mobile_reflow_request_failed")
        self.assertIn("空响应（疑似风控）", room["unrecordable_detail"])
        self.assertIn("after 3 attempts", room["unrecordable_detail"])


class DouyinVrSelectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_hls_head_failure_never_downgrades_flv(self):
        room = {'status': 2, 'stream_url': {
            'flv_pull_url': {'origin': 'https://cdn/high.flv', 'hd': 'https://cdn/low.flv'},
            'hls_pull_url_map': {'hd': 'https://cdn/low.m3u8', 'origin': 'https://cdn/high.m3u8'},
        }}
        with mock.patch('src.stream.get_response_status', new=mock.AsyncMock(return_value=False)) as head:
            result = await stream.get_douyin_stream_url(room, 'OD', None)
        self.assertEqual(result['selected_quality_key'], 'origin')
        self.assertEqual(result['flv_url'], 'https://cdn/high.flv')
        self.assertEqual(result['m3u8_url'], 'https://cdn/high.m3u8')
        head.assert_not_called()

    async def test_parser_exception_keeps_original_payload(self):
        room = {'status': 2, 'stream_url': {'unrecognized': ['actual-sample']}}
        def bad_parser(payload):
            payload['stream_url']['unrecognized'] = 'mutated'
            raise ValueError('unexpected shape')
        with (mock.patch.object(spider, '_get_douyin_app_room_data', new=mock.AsyncMock(return_value=room)),
              mock.patch.object(spider, '_prepare_douyin_stream_urls', side_effect=bad_parser),
              mock.patch.object(spider, '_dump_reflow_payload', return_value='sample.json') as dump):
            result = await spider._get_douyin_app_room_data_with_fallback('room', 'uid')
        self.assertEqual(result['mobile_fetch_mode'], 'none')
        self.assertEqual(dump.call_args.args[0]['stream_url']['unrecognized'], ['actual-sample'])

    async def test_selected_quality_is_reported_with_available_candidates(self):
        room = {
            "status": 2,
            "title": "普通直播",
            "anchor_name": "测试主播",
            "stream_url": {
                "hls_pull_url_map": {
                    "origin": "https://cdn/origin.m3u8",
                    "hd": "https://cdn/hd.m3u8",
                },
                "flv_pull_url": {},
            },
        }

        with mock.patch("src.stream.get_response_status", new=mock.AsyncMock(return_value=True)):
            result = await stream.get_douyin_stream_url(room, "OD", None)

        self.assertEqual(result["record_url"], "https://cdn/origin.m3u8")
        self.assertEqual(result["record_url_candidates"], ["https://cdn/origin.m3u8"])
        self.assertEqual(result["selected_quality_key"], "origin")
        self.assertEqual(result["available_quality_keys"], ["origin", "hd"])

    async def test_audio_only_room_is_recordable_and_flagged(self):
        room = {
            "status": 2,
            "title": "语音直播",
            "anchor_name": "测试主播",
            "mobile_only_stream": True,
            "audio_only_stream": True,
            "stream_url": {
                "hls_pull_url_map": {"AUDIO": "https://cdn/audio.m3u8"},
                "flv_pull_url": {"AUDIO": "https://cdn/audio.flv"},
            },
        }

        with mock.patch("src.stream.get_response_status", new=mock.AsyncMock(return_value=True)):
            result = await stream.get_douyin_stream_url(room, "OD", None)

        self.assertTrue(result["is_live"])
        self.assertFalse(result.get("unrecordable", False))
        self.assertTrue(result["audio_only_stream"])
        self.assertEqual(result["record_url"], "https://cdn/audio.m3u8")
        self.assertEqual(result["selected_quality_key"], "AUDIO")

    async def test_vr_hls_is_recordable_without_flv(self):
        room = {
            "status": 2,
            "title": "VR直播",
            "anchor_name": "测试主播",
            "vr_stream": True,
            "stream_orientation": 2,
            "stream_url": {
                "hls_pull_url_map": {"uhd": "https://cdn/vr.m3u8"},
                "flv_pull_url": {},
            },
        }

        with mock.patch("src.stream.get_response_status", new=mock.AsyncMock(return_value=True)):
            result = await stream.get_douyin_stream_url(room, "OD", None)

        self.assertTrue(result["is_live"])
        self.assertTrue(result["vr_stream"])
        self.assertEqual(result["record_url"], "https://cdn/vr.m3u8")
        self.assertEqual(result["selected_quality_key"], "uhd")
        self.assertEqual(result["available_quality_keys"], ["uhd"])
        self.assertNotIn("unrecordable", result)

    async def test_normal_live_keeps_flv_and_hls_as_protocol_fallbacks(self):
        room = {
            "status": 2,
            "title": "普通直播",
            "anchor_name": "测试主播",
            "stream_url": {
                "hls_pull_url_map": {"origin": "https://cdn/live.m3u8"},
                "flv_pull_url": {"origin": "https://cdn/live.flv"},
            },
        }

        with mock.patch("src.stream.get_response_status", new=mock.AsyncMock(return_value=True)):
            result = await stream.get_douyin_stream_url(room, "OD", None)

        self.assertEqual(
            result["record_url_candidates"],
            ["https://cdn/live.flv", "https://cdn/live.m3u8"],
        )


if __name__ == "__main__":
    unittest.main()
