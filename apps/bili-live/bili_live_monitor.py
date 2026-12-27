#!/usr/bin/env python3
"""
B站直播状态监控器 v19.0（多房间）
─────────────────────────
• 纯标准库，零第三方依赖
• 多房间轮询监控（共享 HTTP/冷却/飞书，每房间独立状态）
• 飞书机器人报警（开播 / 下播 / 标题变化 / 风控 / 恢复，含完整上下文）
• 跨平台路径与文件锁支持
• HTTP 层 WAF 风控精准识别
• 冷启动智能通知策略
• 生产级日志轮转（文件只记 WARNING+，stdout 记 INFO+）、原子文件 I/O
• 持久化状态恢复、心跳与看门狗
• 三层配置：命令行 > 环境变量 > config.json > 默认值

v13.0 的修复（保留）:
1. check() 不再"首个成功即返回"，权威接口优先 + 交叉验证；
   room_play_info 改为基于 playurl_info/流地址判定。
2. HTTP 客户端支持 Cookie（BILI_COOKIE），缓解无 Cookie 被风控。
3. 飞书 webhook/app 二选一语义明确，双配则告警并默认走 webhook。
4. _send_card 改用标准 card schema，修复空 template_id 永远发不出去。
5. 风控恢复通知不再漏报，状态机在任意非风控结果时清理。
6. LiveRoomOpenDetector 读取 session 文件失败时降级为 debug 日志。
7. HTTP 退避重试加上限保护。
8. 命令行参数补全 + --once 单次调试。

v14.0 新增:
1. 多房间监控：--room-id 可多次使用或逗号分隔，单进程串行轮询。
2. 标题/分区变化通知：开播期间标题或分区变化即提醒（可 --no-notify-title-change 关闭）。
3. 开播时长统计：下播时通知本次直播时长。
4. 配置文件 config.json：--gen-config 生成示例，--config 指定路径。
5. 文件日志只记 WARNING+，避免长跑堆积；stdout 仍记 INFO。
6. 崩溃自动重启：运行时崩溃返回码 2 自动重试，连崩 5 次退避 60s；配置错误不重启。
   （--help/--version 的 SystemExit 不误判为崩溃）
7. 网络死亡螺旋防护：网络层错误单独归类（NETWORK_DOWN），连续 N 轮全断进入静默期
   （暂停飞书、检查间隔 ×6 避免空转），网络恢复时发一次汇总通知。抖动（未达阈值）不误报。
8. 本地弹窗通知（LocalNotifier）：网络断开/恢复、崩溃时在 Windows 本地弹 Toast，
   不依赖网络（飞书发不出去时的兜底）。三级降级：BurntToast > 原生 Toast > MessageBoxW。
   可用 --no-local-notify 关闭。
9. 闪断重开识别：下播后 10 分钟内又开播 → 发「🔁 重新开播」特殊通知（区别于普通开播），
   避免用户误以为是延迟而忽略。阈值 REOPEN_THRESHOLD_SECONDS 可调。

v15.0 新增:
1. 并行轮询：房间检查从串行改为线程池并行（concurrent.futures，并发上限 MAX_CHECK_WORKERS=8），
   一轮耗时不再随房间数线性增长。仅网络请求 check() 并行，结果按房间顺序串行交给
   _handle_result，状态落盘 / 飞书通知 / 自动打开调度仍在主线程串行，无竞态。
   LiveChecker._rl_counter 已加锁保护。单房间退化为直接调用，不付线程池开销。
2. 飞书 @提醒 / 加急的 open_id 抽成配置项 feishu.mention_open_ids（数组或逗号串），
   不再硬编码；未配置则不 @、不加急。环境变量 FEISHU_MENTION_OPEN_IDS 亦可。
3. 卡片按钮按需生成：content 里提取不到直播间链接时（如"网络已恢复"通知）不再加按钮，
   消除按钮指向无关硬编码房间的问题。加急成功也会检查 invalid_user_id_list 并提示。
4. 单元测试 test_bili_live_monitor.py（纯标准库 unittest，零依赖）：覆盖 LiveChecker.check()
   各判定分支、_has_playurl、配置三层解析、_send_card 卡片构造、_handle_result 状态机、
   RoomState 持久化往返。运行: python -m unittest test_bili_live_monitor -v
5. 修复：直播→轮播(ROUND)→下播 时收不到下播通知（旧守卫只认 last_live_state is True，
   而轮播那一跳已把它置 False）。改为同时识别 live_since_before_round，时长接续正确。
6. _save_state 改为整轮统一写一次（原每房间各 fsync 一次）；正常轮询间隔加随机抖动
   （0~interval*0.15，封顶 10s），并行后避免所有房间同一瞬间打接口形成规律峰值。
7. 线程池复用：检查线程池在 _run_loop 初始化一次并复用，退出时 shutdown(wait=False)，
   不再每轮创建/销毁。单房间不建池。
8. 业务事件日志 events.log：开播/下播/重开/轮播/元信息变化/网络恢复等 INFO 级关键事件
   经 _log_event 标记后单独落盘（monitor.log 仍只记 WARNING+，保持干净）。

v16.0 新增:
1. 结构化会话日志 sessions.jsonl：每场直播下播时追加一行 JSON，记录房间号、标题、
   分区、开播/下播 epoch、时长秒数、峰值人气、日期与星期。区别于 events.log（人读文本），
   JSONL 便于后续按周/月聚合统计，坏行自动跳过、不影响监控。SessionRecorder 负责读写。
2. 峰值人气追踪：RoomState 增加 peak_online 字段（持久化），开播时初始化、每轮在播取 max，
   下播写入会话记录后清零；轮播沿用，与 live_since 的冻结/恢复逻辑一致。
3. 每周总结自动推送：默认每周一 09:00 把"上一自然周（上周一 00:00 ~ 本周一 00:00）"的
   每场直播明细汇总成飞书卡片推送。按房间分组，逐场列出开播日期/星期/起止/时长/标题/峰值人气，
   每房间附场次与累计时长小计；明细过多按房间截断并标注。借主循环轮询节拍触发，不新增线程/进程，
   错过整点会在当天后续轮次补发；last_summary_date 落盘到 state.json 去重。
   配置项 weekly_summary / summary_weekday / summary_hour（config.json / 环境变量 / 命令行）。
4. 新增 --weekly-summary-now：立刻生成并发送上一周总结后退出，便于测试周报格式。
"""

# v17.0 新增（在 v16 基础上扩展报表与陪伴感能力）:
#  1. 月报 / 年报：默认每月 1 号 09:00 推送上一自然月汇总，每年 1 月 1 日推送上一年汇总。
#     复用 sessions.jsonl，含总场次/累计时长/场均/最长一场/峰值人气/活跃天数等。
#  2. 开播规律分析：统计最常开播的星期与时段、平均开播/下播时刻，附在月报/年报里，
#     帮助预判"今晚大概几点播"。
#  3. 断更提醒：某房间超过 gap_days 天（默认 3）没有任何直播，推送一次"已断更 N 天"提醒；
#     该房间一旦再次开播即自动复位，下次断更重新计算。last_live_ts 落盘并在启动时从历史回填。
#  4. 连续开播天数（streak）：报表中展示统计区间内的活跃天数；月报附"最长连续开播天数"。
#  5. 新增 --monthly-summary-now / --yearly-summary-now：立刻发送上一月 / 上一年总结后退出。
#  配置项：monthly_summary / yearly_summary / gap_reminder / gap_days（config.json/环境变量/命令行）。

# v18.0 新增（弹幕长连接，软依赖 websocket-client + brotli）:
#  1. 弹幕统计：开播时建立弹幕 WebSocket 长连接（protover=2/zlib，brotli 兜底），
#     下播时把本场弹幕条数、独立用户数、礼物/SC/上舰"打赏流水"写进会话记录，自动进周/月/年报。
#     连接是纯增量旁路：软依赖缺失或连接失败都只降级，主监控流程零影响。
#  2. 弹幕关键词报警：命中 danmaku_keywords 里的词即发飞书（带去重，高频词不刷屏）。
#  3. 大额打赏实时推送：SC / 上舰 / 超过 big_gift_threshold 金瓜子的礼物 → 实时飞书提醒。
#  4. 弹幕全量落盘（可选 danmaku_raw_log）：原始弹幕写 danmaku.log，便于事后复盘。
#  注：金瓜子按 1元=1000 折算为"观众打赏流水（税前）"，非主播实际到手收入。
#  配置项：danmaku_enabled(默认false) / danmaku_keywords / keyword_alert /
#         big_gift_threshold / danmaku_raw_log。需 pip install websocket-client brotli。

# v19.0 新增（外部心跳 + 盯人 + 回放录制 + 电话叫醒，全部软依赖零新依赖）:
#  1. 外部心跳检测（死亡开关）：每轮检查后 GET 一次 Healthchecks.io ping URL，
#     电脑死机/断网/休眠 → ping 停 → Healthchecks 按 grace 判定失联后主动通知用户，
#     弥补"本机挂了发不出任何通知"的盲区。网络静默期也照常 ping（发不出正好触发告警），
#     崩溃时 best-effort 发 /fail ping。
#  2. 盯人功能：DanmakuStats 增加 watch_uid 子跟踪器，匹配 uid 的事件单独累计
#     弹幕/礼物/SC/上舰明细。下播通知追加一行「🌟 名字 本场：...」；周/月/年报末尾
#     追加「🌟 名字 本周/月/年数据」小节（aggregate_watch_user + render_watch_summary_lines）。
#     需登录态 Cookie 才能生效（匿名连接 uid 被屏蔽为 0 无法匹配）。
#  3. 回放录制（NVIDIA ShadowPlay 式环形缓冲 + 条件触发切片）：开播时 ffmpeg 以
#     segment 模式录最近 N 分钟滚动覆盖；SC/弹幕猛增触发时把缓冲段 concat 成一个 flv
#     存到 clips/，飞书推路径。BurstDetector 检测猛增（SC 每条触发带冷却、弹幕 60s
#     滑动窗口达阈值触发带冷却）。LiveChecker 新增 extract_stream_url() 取流地址。
#  4. 电话/响铃通知（开播叫醒，两个互补通道）：B 通道 NtfyNotifier 往 ntfy.sh 发
#     priority=5 推送 → 手机 Tasker 触发循环响铃绕过静音（Android，零成本）；
#     D 通道 PhoneNotifier 调 Twilio Calls API 真打电话 TTS 播报（~$2/月，兜底）。
#     两者都带每房间 1h 冷却防刷屏，仅开播触发。死机版叫醒走 Cloudflare Worker。
#  注：四个新功能全部软依赖，未配置/依赖缺失都只降级 no-op，主监控流程零影响。
#      零新第三方依赖（ntfy/Twilio/Healthchecks 全用 urllib 标准库）。回放录制需 ffmpeg。
#  配置项：healthchecks_ping_url / watch_uid / replay_enabled / replay_buffer_minutes /
#         sc_trigger_cooldown / danmu_burst_threshold(默认10) / danmu_burst_cooldown /
#         ntfy_enabled / ntfy_topic / phone_enabled / twilio_account_sid / twilio_auth_token /
#         twilio_from_number / phone_to_number / phone_twiml_url（config.json/环境变量/命令行）。
#  单元测试扩充至 70 个（盯人 DanmakuStats/aggregate_watch_user、外部心跳、回放
#         BurstDetector/ReplayRecorder/extract_stream_url、叫醒 NtfyNotifier/PhoneNotifier）。

import os
import sys
import json
import time
import signal
import hmac
import base64
import hashlib
import random
import socket
import logging
import logging.handlers
import platform
import argparse
import threading
import tempfile
import subprocess
import re
import webbrowser
import zlib
import struct
import concurrent.futures
import urllib.request
import urllib.error
import urllib.parse
from enum import Enum, auto
from pathlib import Path

_MONITOR_SUITE_ROOT = Path(__file__).resolve().parents[2]
if str(_MONITOR_SUITE_ROOT) not in sys.path:
    sys.path.insert(0, str(_MONITOR_SUITE_ROOT))
from shared.robin_relay import deliver_live_event, notify_robin_async
from shared.live_alert_queue import LiveAlertQueue
from shared.live_capture import LiveTrace, history_segments, media_protocol, platform_start, watch_muxed_media, with_hls_history
from shared.media_runtime import MediaTools
from shared.recording_cover import download_cover_async, first_image_url
from shared.recording_packager import merge_segments_to_mp4, resolve_cover
from shared.bili_auth import CookieProvider
from typing import Any, Optional, Dict, List, Tuple
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from collections import Counter, deque

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
from secure_store import load_secure_config
SECRETS_FILE = SCRIPT_DIR / "secrets.dpapi.json"

# ── 强制禁用代理（脚本不需要走代理，避免 v2rayN 关闭后 urllib 读系统代理导致连接失败）──
for _proxy_var in ('HTTP_PROXY', 'http_proxy', 'HTTPS_PROXY', 'https_proxy', 'ALL_PROXY', 'all_proxy'):
    os.environ.pop(_proxy_var, None)
# 同时禁用 Windows 系统代理读取
import urllib.request as _urllib_req
_urllib_req.install_opener(_urllib_req.build_opener(_urllib_req.ProxyHandler({})))

# ── 弹幕功能的软依赖 ──
# websocket-client（同步 ws 客户端）+ brotli（protover=3 兜底解压）。
# 缺失时弹幕功能整体禁用、主监控流程完全不受影响（_DANMAKU_IMPORT_ERROR 记录原因）。
try:
    import websocket as _ws_client  # type: ignore
    _HAS_WEBSOCKET = True
    _DANMAKU_IMPORT_ERROR = ""
except ImportError as _e:  # pragma: no cover - 取决于运行环境
    _ws_client = None
    _HAS_WEBSOCKET = False
    _DANMAKU_IMPORT_ERROR = f"websocket-client 未安装: {_e}"
try:
    import brotli as _brotli  # type: ignore
    _HAS_BROTLI = True
except ImportError:  # pragma: no cover
    _brotli = None
    _HAS_BROTLI = False


# ═══════════════════════════════════════════════
#  1. 跨平台工具
# ═══════════════════════════════════════════════

def get_data_dir() -> Path:
    system = platform.system()
    if system == "Windows":
        base = os.environ.get("APPDATA", tempfile.gettempdir())
    elif system == "Darwin":
        base = os.path.expanduser("~/Library/Application Support")
    else:
        base = os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share"))
    d = Path(base) / "monitorsuite_community_bili_live"
    d.mkdir(parents=True, exist_ok=True)
    return d


DATA_DIR = get_data_dir()
LOCK_PATH = str(DATA_DIR / "monitor.lock")
COOLDOWN_FILE = str(DATA_DIR / "cooldown.json")
RATE_LIMIT_COUNTER_FILE = str(DATA_DIR / "rate_limit_counter.json")
STATE_FILE = str(DATA_DIR / "state.json")
HEARTBEAT_FILE = str(DATA_DIR / "heartbeat.json")
LOG_FILE = str(DATA_DIR / "monitor.log")
# 业务事件日志（开播/下播/重开/轮播/自动打开等 INFO 级关键事件）。
# 与 monitor.log（只记 WARNING+）分开：主日志保持干净，事件历史可长期回溯。
EVENTS_LOG_FILE = str(DATA_DIR / "events.log")
AUTO_OPEN_STATE_FILE = str(DATA_DIR / "auto_open_state.json")
# 结构化会话日志：每场直播下播时追加一行 JSON（room_id/title/start_ts/end_ts/
# duration_sec/peak_online/date/weekday 等）。供每周总结按区间聚合，坏行自动跳过。
SESSIONS_FILE = str(DATA_DIR / "sessions.jsonl")
NOTIFICATION_OUTBOX_FILE = str(DATA_DIR / "notification_outbox.json")
NOTIFICATION_FALLBACK_FILE = str(DATA_DIR / "notification_outbox_fallback.jsonl")
CRASH_HISTORY_FILE = str(DATA_DIR / "crash_history.json")
CRASH_CIRCUIT_FILE = str(DATA_DIR / "crash_circuit.json")
CRASH_WINDOW_SECONDS = 24 * 3600
MAX_CRASHES_PER_WINDOW = 10
MIN_INTERVAL_SECONDS = 10
DEFAULT_SOCKET_TIMEOUT = 15
DEFAULT_AUTO_OPEN_DELAY = 60
MIN_AUTO_OPEN_DELAY = 5
# 网络断开判定：连续多少"轮"所有房间都拿不到数据，才判定网络断了。
# （不是单次失败就报警，避免偶发抖动误报）
NET_DOWN_THRESHOLD = 3
# 网络断开静默期内的检查间隔倍数：interval * NET_DOWN_INTERVAL_MULTIPLIER
# 拉长间隔避免网络断了还在疯狂重试空转。
NET_DOWN_INTERVAL_MULTIPLIER = 6
# 快速重开判定：下播后 N 秒内又开播，识别为"重新开播"（区别于正常开播）。
# 默认 10 分钟。超过这个时间的重开按普通开播处理。
REOPEN_THRESHOLD_SECONDS = 600
# 并行检查房间时的最大并发线程数。房间检查是网络 I/O bound，
# 上限避免房间很多时同一 IP 瞬间打太多请求被风控。
MAX_CHECK_WORKERS = 8
# 每周总结默认推送时间：周一(0) 09:00，总结"上一自然周"。可被配置覆盖。
DEFAULT_SUMMARY_WEEKDAY = 0   # 0=周一 ... 6=周日（与 datetime.weekday() 一致）
DEFAULT_SUMMARY_HOUR = 9
# 周报里每个房间最多列出的明细场次，超出则截断并标注总数，避免撑爆飞书卡片字数上限。
WEEKLY_MAX_SESSIONS_PER_ROOM = 20
# 断更提醒：某房间连续多少天没有任何直播就提醒一次（默认 3 天）。再次开播自动复位。
DEFAULT_GAP_DAYS = 3
# ── 弹幕长连接相关 ──
# 弹幕原始日志（开启 danmaku_raw_log 时全量落盘，便于事后复盘）。
DANMAKU_LOG_FILE = str(DATA_DIR / "danmaku.log")
# 金瓜子→人民币折算：1 元 = 1000 金瓜子（B 站固定汇率）。用于把礼物/SC 折成"打赏流水"。
GOLD_PER_RMB = 1000
# 大额礼物实时推送的默认阈值（金瓜子）。5000 金瓜子 = 5 元。
DEFAULT_BIG_GIFT_THRESHOLD = 5000
# 弹幕连接心跳间隔（B 站要求 30s 内必须有心跳，否则断开）。
DANMAKU_HEARTBEAT_INTERVAL = 25

socket.setdefaulttimeout(DEFAULT_SOCKET_TIMEOUT)


def parse_env_int(name: str, default: int, min_value: Optional[int] = None) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as e:
        raise ValueError(f"{name} 必须是整数，当前值: {raw!r}") from e
    if min_value is not None and value < min_value:
        raise ValueError(f"{name} 不能小于 {min_value}，当前值: {value}")
    return value


def parse_env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if not raw:
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "y", "on"}:
        return True
    if value in {"0", "false", "no", "n", "off"}:
        return False
    raise ValueError(f"{name} 必须是布尔值，支持 1/0/true/false/yes/no，当前值: {raw!r}")


def parse_bool_value(value, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        raw = value.strip().lower()
        # 空字符串视为"未设置"，回退到 default（与 None 语义一致），
        # 避免配置文件里 "notify_on_start": "" 被误判成 False。
        if raw == "":
            return default
        if raw in {"1", "true", "yes", "y", "on"}:
            return True
        if raw in {"0", "false", "no", "n", "off"}:
            return False
        raise ValueError(f"无法解析布尔值: {value!r}")
    return bool(value)


def atomic_write_json(path: str, data: dict, logger: Optional[logging.Logger] = None) -> bool:
    tmp_path = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(3):
            try:
                os.replace(tmp_path, path)
                break
            except PermissionError:
                if attempt == 2:
                    raise
                time.sleep(.05 * (attempt + 1))
        return True
    except (IOError, OSError) as e:
        if logger:
            logger.error(f"原子写入文件失败 {path}: {e}")
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        return False


def register_process_crash(now: Optional[float] = None) -> Tuple[int, float]:
    now = float(now if now is not None else time.time())
    timestamps = []
    try:
        data = json.loads(Path(CRASH_HISTORY_FILE).read_text(encoding="utf-8"))
        timestamps = [float(x) for x in data.get("timestamps", [])]
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        pass
    timestamps = [x for x in timestamps if 0 <= now - x < CRASH_WINDOW_SECONDS]
    timestamps.append(now)
    atomic_write_json(CRASH_HISTORY_FILE, {"timestamps": timestamps, "updated_at": now})
    open_until = 0.0
    if len(timestamps) >= MAX_CRASHES_PER_WINDOW:
        open_until = min(timestamps) + CRASH_WINDOW_SECONDS
        atomic_write_json(CRASH_CIRCUIT_FILE, {
            "opened_at": now,
            "open_until": open_until,
            "crash_count": len(timestamps),
        })
    return len(timestamps), open_until


def crash_circuit_remaining(now: Optional[float] = None) -> float:
    now = float(now if now is not None else time.time())
    try:
        data = json.loads(Path(CRASH_CIRCUIT_FILE).read_text(encoding="utf-8"))
        remaining = float(data.get("open_until", 0)) - now
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return 0.0
    if remaining > 0:
        return remaining
    try:
        os.remove(CRASH_CIRCUIT_FILE)
    except OSError:
        pass
    return 0.0


# ═══════════════════════════════════════════════
#  2. 跨平台文件锁
# ═══════════════════════════════════════════════

def is_pid_alive(pid: int) -> bool:
    """跨平台检查指定 PID 的进程是否还在运行。"""
    if pid <= 0:
        return False
    try:
        if platform.system() == "Windows":
            # Windows: OpenProcess 返回非零表示进程存在
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            STILL_ACTIVE = 259
            kernel32 = ctypes.windll.kernel32
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            if not handle:
                return False  # 拒绝访问或进程不存在都算"不存在"
            try:
                exit_code = ctypes.c_ulong()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return False
                return exit_code.value == STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        else:
            # Unix: kill(pid, 0) 不发信号只检查存在性
            os.kill(pid, 0)
            return True
    except (OSError, ProcessLookupError, PermissionError):
        return False
    except Exception as e:
        # 记录意外异常类型，便于调试
        import logging
        logging.getLogger(__name__).debug(f"is_pid_alive 捕获意外异常: {type(e).__name__}: {e}")
        return False


class CrossPlatformFileLock:
    def __init__(self, path: str):
        self._path = path
        self._fd: Optional[int] = None
        self._locked = False

    @property
    def is_locked(self) -> bool:
        return self._locked

    def acquire(self, blocking: bool = True) -> bool:
        if self._locked:
            return True

        Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        self._fd = os.open(self._path, os.O_RDWR | os.O_CREAT, 0o644)

        if platform.system() == "Windows":
            import msvcrt
            try:
                os.lseek(self._fd, 0, os.SEEK_SET)
            except OSError:
                pass
            if not blocking:
                try:
                    msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
                    self._locked = True
                    return True
                except OSError:
                    os.close(self._fd)
                    self._fd = None
                    return False
            else:
                deadline = time.time() + 30
                while True:
                    try:
                        msvcrt.locking(self._fd, msvcrt.LK_NBLCK, 1)
                        self._locked = True
                        return True
                    except OSError:
                        if time.time() >= deadline:
                            os.close(self._fd)
                            self._fd = None
                            return False
                        time.sleep(1)
        else:
            import fcntl
            op = fcntl.LOCK_EX if blocking else (fcntl.LOCK_EX | fcntl.LOCK_NB)
            try:
                fcntl.flock(self._fd, op)
                self._locked = True
                return True
            except OSError:
                os.close(self._fd)
                self._fd = None
                return False

    def release(self):
        if not self._locked or self._fd is None:
            return
        try:
            if platform.system() == "Windows":
                import msvcrt
                os.lseek(self._fd, 0, os.SEEK_SET)
                msvcrt.locking(self._fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._fd, fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None
            self._locked = False

    def cleanup(self):
        self.release()
        try:
            if os.path.exists(self._path):
                os.remove(self._path)
        except OSError:
            pass

    def read_content(self) -> Optional[bytes]:
        """用已锁定的同一 fd 读取文件全部内容。

        Windows 上 os.open 默认不共享（FILE_SHARE_NONE），一旦本进程持有该 fd，
        任何另起 fd 的 open() 读/写都会 PermissionError。所以 owner 信息必须用
        同一个 fd 维护，否则 _write_lock_owner 会静默失败、孤儿锁检测形同虚设。
        未持锁或读失败返回 None。
        """
        if self._fd is None:
            return None
        try:
            os.lseek(self._fd, 0, os.SEEK_SET)
            chunks = []
            while True:
                b = os.read(self._fd, 65536)
                if not b:
                    break
                chunks.append(b)
            return b"".join(chunks)
        except OSError:
            return None

    def write_content(self, data: bytes) -> bool:
        """用已锁定的同一 fd 覆盖写入（截断后写）。失败返回 False。"""
        if self._fd is None:
            return False
        try:
            os.lseek(self._fd, 0, os.SEEK_SET)
            os.write(self._fd, data)
            # 截断到已写长度，避免残留旧内容（旧 owner 文本可能比新长）
            os.ftruncate(self._fd, len(data))
            os.fsync(self._fd)
            return True
        except OSError:
            return False


# ═══════════════════════════════════════════════
#  3. 自定义异常
# ═══════════════════════════════════════════════

class AppError(Exception):
    pass

class LockAcquisitionError(AppError):
    pass

class FeishuError(AppError):
    pass


# ═══════════════════════════════════════════════
#  4. 枚举与数据类
# ═══════════════════════════════════════════════

class CheckResult(Enum):
    LIVE = auto()
    NOT_LIVE = auto()
    ROUND = auto()
    RATE_LIMITED = auto()
    NO_DATA = auto()
    NETWORK_DOWN = auto()   # 网络层故障（DNS/连接/超时），区别于"接口返回错误"
    ERROR = auto()

class APIOutcome(Enum):
    SUCCESS = auto()
    EMPTY_DATA = auto()
    RATE_LIMITED = auto()
    BAD_CODE = auto()
    NETWORK_ERROR = auto()  # 网络层异常（URLError/TimeoutError/socket 错误）
    REQUEST_ERROR = auto()  # 接口返回了 HTTP 错误码等非网络问题

@dataclass
class LiveStatus:
    is_live: bool = False
    live_status: Optional[int] = None
    room_id: Optional[int] = None
    title: str = ""
    area_name: str = ""
    online: int = 0
    uid: Optional[int] = None
    streamer_name: str = ""
    cover_url: str = ""
    platform_started_at: Optional[int] = None
    observed_platform_started_at: Optional[int] = None
    check_time: datetime = field(default_factory=datetime.now)

@dataclass
class APIResult:
    api_name: str
    outcome: APIOutcome
    status: Optional[LiveStatus] = None
    code: Optional[int] = None
    message: str = ""
    raw_data: Optional[dict] = None


@dataclass
class RoomState:
    """单个房间的运行时状态。多房间监控下，每个房间独立维护一份。"""
    room_id: int
    first_check_done: bool = False
    last_live_state: Optional[bool] = None
    last_status: Optional[LiveStatus] = None
    was_rate_limited: bool = False
    consecutive_unhealthy: int = 0
    unhealthy_alerted: bool = False
    live_since: Optional[float] = None  # epoch 秒；开播瞬间记录，下播时用于计算时长
    last_stop_time: Optional[float] = None  # 上次下播的 epoch 秒；用于判断是否"快速重开"
    # 进入轮播(ROUND)前最后一次真实开播的起点；用于在 LIVE→ROUND→NOT_LIVE 时
    # 避免把轮播时长也算进"直播时长"。None 表示当前不在轮播中。
    live_since_before_round: Optional[float] = None
    round_entered_at: Optional[float] = None
    round_paused_seconds: float = 0.0
    live_event_since: Optional[float] = None  # 通知身份，不与统计起点共用
    probe_failure_streak: int = 0
    # 本场直播迄今的峰值人气（在播期间每轮取 max）。下播写入会话记录后清零。
    peak_online: int = 0
    # 最近一次"在播"的 epoch 秒（每轮在播时刷新）。用于断更提醒：当前时间距它超过
    # gap_days 天则提醒。启动时若为空会从历史会话回填。
    last_live_ts: Optional[float] = None
    # 断更提醒是否已就本轮断更发过（避免每轮重复提醒）。再次开播时复位为 False。
    gap_alerted: bool = False

    def to_dict(self) -> dict:
        return {
            "room_id": self.room_id,
            # first_check_done 必须持久化：否则崩溃重启后会被重置为 False，
            # 导致房间"仍在播"时误走"冷启动已开播"分支，每次重启都重发开播通知。
            "first_check_done": self.first_check_done,
            "last_live_state": self.last_live_state,
            "was_rate_limited": self.was_rate_limited,
            "last_live_status": self.last_status.live_status if self.last_status else None,
            "last_title": self.last_status.title if self.last_status else "",
            "last_area_name": self.last_status.area_name if self.last_status else "",
            "last_online": self.last_status.online if self.last_status else 0,
            "last_uid": self.last_status.uid if self.last_status else None,
            "last_streamer_name": self.last_status.streamer_name if self.last_status else "",
            "live_since": self.live_since,
            "last_stop_time": self.last_stop_time,
            "live_since_before_round": self.live_since_before_round,
            "round_entered_at": self.round_entered_at,
            "round_paused_seconds": self.round_paused_seconds,
            "live_event_since": self.live_event_since,
            "probe_failure_streak": self.probe_failure_streak,
            "peak_online": self.peak_online,
            "last_live_ts": self.last_live_ts,
            "gap_alerted": self.gap_alerted,
        }

    @classmethod
    def from_dict(cls, room_id: int, d: dict) -> "RoomState":
        s = cls(room_id=room_id)
        # 只有同时恢复了 last_live_state 时，first_check_done=True 才有意义
        # （否则状态是"未知的"，理应走首次检查流程）。
        s.last_live_state = d.get("last_live_state")
        if s.last_live_state is not None:
            s.first_check_done = bool(d.get("first_check_done", False))
        s.was_rate_limited = d.get("was_rate_limited", False)
        if s.last_live_state is not None:
            s.last_status = LiveStatus(
                is_live=s.last_live_state,
                live_status=d.get("last_live_status"),
                title=d.get("last_title", ""),
                area_name=d.get("last_area_name", ""),
                online=d.get("last_online", 0),
                uid=d.get("last_uid"),
                streamer_name=d.get("last_streamer_name", ""),
            )
        s.live_since = d.get("live_since")
        s.last_stop_time = d.get("last_stop_time")
        s.live_since_before_round = d.get("live_since_before_round")
        s.round_entered_at = d.get("round_entered_at")
        s.round_paused_seconds = float(d.get("round_paused_seconds") or 0)
        s.live_event_since = d.get("live_event_since") or s.live_since
        s.probe_failure_streak = int(d.get("probe_failure_streak") or 0)
        if s.live_since_before_round and not s.round_entered_at:
            # 旧格式没有轮播进入时间，不能把几个月前的起点接到下一场。
            s.live_since_before_round = None
            s.live_event_since = None
        s.peak_online = int(d.get("peak_online") or 0)
        s.last_live_ts = d.get("last_live_ts")
        s.gap_alerted = bool(d.get("gap_alerted", False))
        return s


# ═══════════════════════════════════════════════
#  4.5 直播会话记录（结构化 JSONL）
# ═══════════════════════════════════════════════

WEEKDAY_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


class SessionRecorder:
    """把每场直播下播时的会话信息追加到 sessions.jsonl（每行一个 JSON）。

    与 events.log（人读文本）解耦：JSONL 结构化，便于按时间区间聚合做周报/月报。
    写入用追加模式 + fsync，单行原子（一次 write）；读取容错，坏行直接跳过，
    任何一行损坏都不影响其余记录与监控主流程。
    """

    def __init__(self, path: str = SESSIONS_FILE, logger: Optional[logging.Logger] = None):
        self._path = path
        self._logger = logger or logging.getLogger(__name__)
        self._lock = threading.Lock()
        self._pending: List[dict] = []

    def _append_entry(self, entry: dict) -> bool:
        line = json.dumps(entry, ensure_ascii=False)
        try:
            Path(self._path).parent.mkdir(parents=True, exist_ok=True)
            with open(self._path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
                f.flush()
                os.fsync(f.fileno())
            return True
        except (IOError, OSError) as e:
            self._logger.error(f"写入会话记录失败 {self._path}: {e}")
            return False

    def record(
        self,
        room_id: int,
        title: str,
        area_name: str,
        start_ts: float,
        end_ts: float,
        peak_online: int = 0,
        extra: Optional[dict] = None,
    ) -> bool:
        """追加一条已结束的直播会话。start_ts 为真实开播起点（已扣除轮播段）。
        extra：弹幕/打赏统计等附加字段，原样并入记录（供报表聚合）。"""
        duration = max(0, int(end_ts - start_ts)) if start_ts else 0
        start_dt = datetime.fromtimestamp(start_ts) if start_ts else datetime.fromtimestamp(end_ts)
        entry = {
            "room_id": room_id,
            "title": title or "",
            "area_name": area_name or "",
            "start_ts": start_ts,
            "end_ts": end_ts,
            "duration_sec": duration,
            "peak_online": int(peak_online or 0),
            "date": start_dt.strftime("%Y-%m-%d"),
            "weekday": start_dt.weekday(),  # 0=周一
            "recorded_at": datetime.now().isoformat(),
        }
        if extra:
            entry.update(extra)
        with self._lock:
            if self._append_entry(entry):
                return True
            self._pending.append(entry)
            return False

    def flush_pending(self) -> int:
        """重试本进程内尚未写盘的会话，返回仍待写入的数量。"""
        with self._lock:
            while self._pending:
                if not self._append_entry(self._pending[0]):
                    break
                self._pending.pop(0)
            return len(self._pending)

    def load_range(self, start_ts: float, end_ts: float) -> List[dict]:
        """读出 start_ts <= 会话起点 < end_ts 的所有会话，按起点升序。坏行跳过。"""
        sessions: List[dict] = []
        if not os.path.exists(self._path):
            return sessions
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                for raw in f:
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        entry = json.loads(raw)
                    except (json.JSONDecodeError, ValueError):
                        continue
                    st = entry.get("start_ts")
                    if not isinstance(st, (int, float)):
                        continue
                    if start_ts <= st < end_ts:
                        sessions.append(entry)
        except IOError as e:
            self._logger.warning(f"读取会话记录失败 {self._path}: {e}")
        sessions.sort(key=lambda e: e.get("start_ts", 0))
        return sessions

    def last_end_for_room(self, room_id: int) -> Optional[float]:
        """返回某房间历史上最近一场直播的下播 epoch；无记录返回 None。

        用于启动时回填 last_live_ts（断更提醒的基准），坏行/缺字段跳过。
        """
        latest: Optional[float] = None
        if not os.path.exists(self._path):
            return None
        try:
            with open(self._path, "r", encoding="utf-8") as f:
                for raw in f:
                    raw = raw.strip()
                    if not raw:
                        continue
                    try:
                        entry = json.loads(raw)
                    except (json.JSONDecodeError, ValueError):
                        continue
                    if entry.get("room_id") != room_id:
                        continue
                    end = entry.get("end_ts")
                    if isinstance(end, (int, float)) and (latest is None or end > latest):
                        latest = end
        except IOError as e:
            self._logger.warning(f"读取会话记录失败 {self._path}: {e}")
        return latest


def format_duration(seconds: float) -> str:
    """把秒数格式化成 1h02m / 5m30s / 12s 这种人类可读形式。"""
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h{m:02d}m"
    if m:
        return f"{m}m{s:02d}s"
    return f"{s}s"


def aggregate_sessions(sessions: List[dict]) -> dict:
    """对一组会话做基础聚合：场次 / 累计时长 / 场均 / 最长一场 / 峰值人气 / 打赏流水。"""
    count = len(sessions)
    total = sum(int(s.get("duration_sec") or 0) for s in sessions)
    longest = max((s for s in sessions), key=lambda s: int(s.get("duration_sec") or 0), default=None)
    peak = max((int(s.get("peak_online") or 0) for s in sessions), default=0)
    # 弹幕/打赏（仅有 danmaku 字段的会话才有，缺省按 0）
    total_rmb = sum(float(s.get("total_rmb") or 0) for s in sessions)
    danmu = sum(int(s.get("danmu_count") or 0) for s in sessions)
    sc = sum(int(s.get("sc_count") or 0) for s in sessions)
    guard = sum(int(s.get("guard_count") or 0) for s in sessions)
    return {
        "count": count,
        "total_sec": total,
        "avg_sec": (total / count) if count else 0,
        "longest": longest,
        "peak_online": peak,
        "total_rmb": total_rmb,
        "danmu_count": danmu,
        "sc_count": sc,
        "guard_count": guard,
    }


def aggregate_watch_user(sessions: List[dict]) -> Optional[dict]:
    """跨会话聚合盯人用户（watch_user）数据；该区间无任何 watch_user 记录返回 None。

    从每条会话的 watch_user 块累加：弹幕数、礼物流水、SC 数/流水、上舰数/流水、
    最常送的礼物（按件数）。供周/月报里"🌟 你的数据"小节。
    """
    has = False
    name = ""
    danmu = 0
    gift_rmb = 0.0
    sc_count = 0
    sc_rmb = 0.0
    guard_count = 0
    guard_rmb = 0.0
    gift_counter: Counter = Counter()
    sc_texts: List[str] = []
    for s in sessions:
        w = s.get("watch_user")
        if not isinstance(w, dict):
            continue
        has = True
        if not name:
            name = w.get("name") or ""
        danmu += int(w.get("danmu_count") or 0)
        gift_rmb += float(w.get("gift_rmb") or 0)
        sc_count += int(w.get("sc_count") or 0)
        sc_rmb += float(w.get("sc_rmb") or 0)
        guard_count += int(w.get("guard_count") or 0)
        guard_rmb += float(w.get("guard_rmb") or 0)
        for g in (w.get("gifts") or []):
            if isinstance(g, dict) and g.get("name"):
                gift_counter[g["name"]] += int(g.get("num") or 1)
        for t in (w.get("sc_texts") or []):
            if t and len(sc_texts) < 10:
                sc_texts.append(t)
    if not has:
        return None
    top_gifts = gift_counter.most_common(3)
    return {
        "name": name,
        "danmu_count": danmu,
        "gift_rmb": round(gift_rmb, 2),
        "sc_count": sc_count,
        "sc_rmb": round(sc_rmb, 2),
        "guard_count": guard_count,
        "guard_rmb": round(guard_rmb, 2),
        "total_rmb": round(gift_rmb + sc_rmb + guard_rmb, 2),
        "top_gifts": top_gifts,   # [(name, num), ...]
        "sc_texts": sc_texts,
    }


def render_watch_summary_lines(agg: dict, period_word: str = "本周") -> List[str]:
    """把 aggregate_watch_user 的结果渲染成飞书卡片正文若干行。无活动返回 []。"""
    if not agg:
        return []
    total_rmb = agg["total_rmb"]
    if not (agg["danmu_count"] or total_rmb or agg["guard_count"]):
        return []
    name = agg["name"] or "你"
    lines: List[str] = []
    lines.append(f"🌟 **{name}** {period_word}数据")
    parts: List[str] = []
    if agg["danmu_count"]:
        parts.append(f"弹幕 {agg['danmu_count']} 条")
    if total_rmb > 0:
        parts.append(f"打赏 ¥{total_rmb:.0f}")
    if agg["guard_count"]:
        parts.append(f"上舰 {agg['guard_count']}")
    if parts:
        lines.append(" · ".join(parts))
    if agg["top_gifts"]:
        gifts_str = "、".join(f"{n}×{c}" for n, c in agg["top_gifts"])
        lines.append(f"最常送：{gifts_str}")
    if agg["sc_texts"]:
        t = agg["sc_texts"][0]
        t = (t[:12] + "…") if len(t) > 12 else t
        lines.append(f"代表SC：「{t}」")
    return lines


def analyze_pattern(sessions: List[dict]) -> List[str]:
    """开播规律分析：最常开播星期 / 时段、平均开播与下播时刻。返回若干描述行。"""
    if not sessions:
        return []
    lines: List[str] = []
    # 最常开播星期
    wd_counter: Counter = Counter()
    hour_counter: Counter = Counter()
    start_minutes: List[int] = []
    end_minutes: List[int] = []
    for s in sessions:
        wd = s.get("weekday")
        if isinstance(wd, int) and 0 <= wd < 7:
            wd_counter[wd] += 1
        st = s.get("start_ts")
        et = s.get("end_ts")
        try:
            if st:
                sdt = datetime.fromtimestamp(st)
                hour_counter[sdt.hour] += 1
                start_minutes.append(sdt.hour * 60 + sdt.minute)
            if et:
                edt = datetime.fromtimestamp(et)
                end_minutes.append(edt.hour * 60 + edt.minute)
        except (OSError, ValueError, OverflowError):
            continue
    if wd_counter:
        top_wd = wd_counter.most_common(1)[0]
        lines.append(f"**最常开播**: {WEEKDAY_CN[top_wd[0]]}（{top_wd[1]} 次）")
    if hour_counter:
        top_hour = hour_counter.most_common(1)[0]
        lines.append(f"**高频时段**: {top_hour[0]:02d}:00 前后（{top_hour[1]} 次）")
    if start_minutes:
        avg_s = int(sum(start_minutes) / len(start_minutes))
        lines.append(f"**平均开播**: {avg_s // 60:02d}:{avg_s % 60:02d}")
    if end_minutes:
        avg_e = int(sum(end_minutes) / len(end_minutes))
        lines.append(f"**平均下播**: {avg_e // 60:02d}:{avg_e % 60:02d}")
    return lines


def active_days_and_streak(sessions: List[dict]) -> Tuple[int, int]:
    """返回 (活跃天数, 最长连续开播天数)。按会话的 date 字段（开播当天）去重计算。"""
    days = set()
    for s in sessions:
        d = s.get("date")
        if d:
            days.add(d)
    if not days:
        return 0, 0
    parsed = sorted(datetime.strptime(d, "%Y-%m-%d").date() for d in days)
    longest = cur = 1
    for i in range(1, len(parsed)):
        if (parsed[i] - parsed[i - 1]).days == 1:
            cur += 1
            longest = max(longest, cur)
        else:
            cur = 1
    return len(days), longest


class WeeklySummary:
    """读取会话记录，构造"上一自然周"的每场直播明细周报（飞书卡片正文）。

    一周定义：周一 00:00 ~ 下周一 00:00。默认在周一推送上一周（即刚结束的那一周）。
    若指定 now 落在某周内，prev_week_range 返回它所属周的"前一周"区间。
    内容按房间分组，逐场列开播日期/星期/起止/时长/标题/峰值人气，
    每房间附场次与累计时长小计；明细过多按房间截断。
    """

    MAX_CONTENT = 3400  # 略低于飞书卡片 3500 上限，留余量给标题/截断提示

    def __init__(self, recorder: SessionRecorder, logger: Optional[logging.Logger] = None):
        self._recorder = recorder
        self._logger = logger or logging.getLogger(__name__)

    @staticmethod
    def prev_week_range(now: Optional[datetime] = None) -> Tuple[float, float, str]:
        """返回 (上周一00:00 的 epoch, 本周一00:00 的 epoch, 区间标签)。"""
        now = now or datetime.now()
        today_midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
        # 本周一 00:00
        this_monday = today_midnight - timedelta(days=now.weekday())
        last_monday = this_monday - timedelta(days=7)
        start_ts = last_monday.timestamp()
        end_ts = this_monday.timestamp()
        last_sunday = this_monday - timedelta(days=1)
        label = f"{last_monday.strftime('%Y-%m-%d')} ~ {last_sunday.strftime('%Y-%m-%d')}"
        return start_ts, end_ts, label

    def build_content(self, now: Optional[datetime] = None) -> Optional[Tuple[str, str]]:
        """构造周报标题与正文。无任何会话则返回 None（不发空报）。"""
        start_ts, end_ts, label = self.prev_week_range(now)
        sessions = self._recorder.load_range(start_ts, end_ts)
        if not sessions:
            return None

        # 按房间分组
        by_room: Dict[int, List[dict]] = {}
        for s in sessions:
            rid = s.get("room_id")
            by_room.setdefault(rid, []).append(s)

        total_count = len(sessions)
        total_secs = sum(int(s.get("duration_sec") or 0) for s in sessions)

        lines: List[str] = []
        lines.append(f"**统计周期**: {label}")
        lines.append(f"**总场次**: {total_count} 场 | **累计时长**: {format_duration(total_secs)}")
        active, streak = active_days_and_streak(sessions)
        lines.append(f"**活跃天数**: {active} 天 | **最长连播**: {streak} 天")
        agg = aggregate_sessions(sessions)
        if agg["total_rmb"] > 0 or agg["danmu_count"] > 0:
            lines.append(
                f"**打赏流水**: ¥{agg['total_rmb']:.0f} | **弹幕**: {agg['danmu_count']} 条 | "
                f"**SC**: {agg['sc_count']} | **上舰**: {agg['guard_count']}"
            )
        pattern = analyze_pattern(sessions)
        if pattern:
            lines.append(" · ".join(p.replace("**", "") for p in pattern))
        lines.append("")

        for rid in sorted(by_room.keys(), key=lambda x: (x is None, x)):
            room_sessions = by_room[rid]
            room_secs = sum(int(s.get("duration_sec") or 0) for s in room_sessions)
            room_title = next((s.get("title") for s in room_sessions if s.get("title")), "")
            lines.append(f"━━ **房间 {rid}**{('  ' + room_title) if room_title else ''}")
            lines.append(
                f"本周 {len(room_sessions)} 场 · 累计 {format_duration(room_secs)} · "
                f"场均 {format_duration(room_secs / len(room_sessions))}"
            )
            shown = room_sessions[:WEEKLY_MAX_SESSIONS_PER_ROOM]
            for s in shown:
                lines.append(self._format_session_line(s))
            if len(room_sessions) > len(shown):
                lines.append(f"  …等共 {len(room_sessions)} 场（已省略 {len(room_sessions) - len(shown)} 场）")
            lines.append("")

        # 盯人用户小节（仅当该区间有 watch_user 记录才追加）
        watch_lines = render_watch_summary_lines(
            aggregate_watch_user(sessions) or {}, period_word="本周")
        if watch_lines:
            lines.extend(watch_lines)
            lines.append("")

        content = "\n".join(lines).rstrip()
        if len(content) > self.MAX_CONTENT:
            content = content[:self.MAX_CONTENT].rstrip() + "\n…（内容过长已截断）"
        title = f"📊 直播周报 · {label}"
        return title, content

    @staticmethod
    def _format_session_line(s: dict) -> str:
        start_ts = s.get("start_ts")
        end_ts = s.get("end_ts")
        wd = s.get("weekday")
        wd_cn = WEEKDAY_CN[wd] if isinstance(wd, int) and 0 <= wd < 7 else ""
        date = s.get("date", "")
        try:
            start_hm = datetime.fromtimestamp(start_ts).strftime("%H:%M") if start_ts else "??:??"
        except (OSError, ValueError, OverflowError):
            start_hm = "??:??"
        try:
            end_hm = datetime.fromtimestamp(end_ts).strftime("%H:%M") if end_ts else "??:??"
        except (OSError, ValueError, OverflowError):
            end_hm = "??:??"
        dur = format_duration(s.get("duration_sec") or 0)
        peak = int(s.get("peak_online") or 0)
        title = (s.get("title") or "").strip()
        # 标题截断，避免单行过长
        if len(title) > 24:
            title = title[:24] + "…"
        peak_part = f" · 峰值{peak}" if peak > 0 else ""
        title_part = f" · {title}" if title else ""
        return f"  • {date}({wd_cn}) {start_hm}-{end_hm} · {dur}{peak_part}{title_part}"


class PeriodSummary:
    """月报 / 年报构造器。kind='month' 总结上一自然月，kind='year' 总结上一自然年。

    复用 sessions.jsonl 与公共聚合函数：含总场次/累计时长/场均/最长一场/峰值/活跃天数/
    最长连播，以及开播规律分析。月报附每房间小计 + 当期最长 3 场；年报附逐月分布。
    """

    MAX_CONTENT = 3400

    def __init__(self, recorder: SessionRecorder, kind: str = "month",
                 logger: Optional[logging.Logger] = None):
        if kind not in ("month", "year"):
            raise ValueError("kind 必须是 'month' 或 'year'")
        self._recorder = recorder
        self._kind = kind
        self._logger = logger or logging.getLogger(__name__)

    @staticmethod
    def prev_month_range(now: Optional[datetime] = None) -> Tuple[float, float, str]:
        now = now or datetime.now()
        first_this = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        # 上月最后一天 = 本月一号 - 1 天，再取其月初
        last_month_end = first_this - timedelta(days=1)
        first_prev = last_month_end.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        label = first_prev.strftime("%Y年%m月")
        return first_prev.timestamp(), first_this.timestamp(), label

    @staticmethod
    def prev_year_range(now: Optional[datetime] = None) -> Tuple[float, float, str]:
        now = now or datetime.now()
        first_this_year = now.replace(month=1, day=1, hour=0, minute=0, second=0, microsecond=0)
        first_prev_year = first_this_year.replace(year=first_this_year.year - 1)
        label = f"{first_prev_year.year}年"
        return first_prev_year.timestamp(), first_this_year.timestamp(), label

    def _range(self, now: Optional[datetime]) -> Tuple[float, float, str]:
        return self.prev_month_range(now) if self._kind == "month" else self.prev_year_range(now)

    def build_content(self, now: Optional[datetime] = None) -> Optional[Tuple[str, str]]:
        start_ts, end_ts, label = self._range(now)
        sessions = self._recorder.load_range(start_ts, end_ts)
        if not sessions:
            return None

        agg = aggregate_sessions(sessions)
        active, streak = active_days_and_streak(sessions)
        emoji = "🗓️" if self._kind == "month" else "🎍"
        period_word = "月报" if self._kind == "month" else "年报"

        lines: List[str] = []
        lines.append(f"**统计周期**: {label}")
        lines.append(
            f"**总场次**: {agg['count']} 场 | **累计时长**: {format_duration(agg['total_sec'])} | "
            f"**场均**: {format_duration(agg['avg_sec'])}"
        )
        lines.append(f"**活跃天数**: {active} 天 | **最长连播**: {streak} 天 | **峰值人气**: {agg['peak_online']}")
        if agg["total_rmb"] > 0 or agg["danmu_count"] > 0:
            lines.append(
                f"**打赏流水**: ¥{agg['total_rmb']:.0f} | **弹幕**: {agg['danmu_count']} 条 | "
                f"**SC**: {agg['sc_count']} | **上舰**: {agg['guard_count']}"
            )
        if agg["longest"]:
            lg = agg["longest"]
            lines.append(
                f"**最长一场**: {lg.get('date','')} · {format_duration(lg.get('duration_sec') or 0)}"
                f"{(' · ' + (lg.get('title') or '')) if lg.get('title') else ''}"
            )
        pattern = analyze_pattern(sessions)
        if pattern:
            lines.append("")
            lines.append("📈 **开播规律**")
            lines.extend(pattern)
        lines.append("")

        if self._kind == "month":
            self._append_room_breakdown(lines, sessions)
        else:
            self._append_monthly_breakdown(lines, sessions)

        # 盯人用户小节（月报/年报共用，仅当该区间有 watch_user 记录才追加）
        watch_agg = aggregate_watch_user(sessions)
        if watch_agg:
            wperiod = "本月" if self._kind == "month" else "本年"
            watch_lines = render_watch_summary_lines(watch_agg, period_word=wperiod)
            if watch_lines:
                lines.append("")
                lines.extend(watch_lines)

        content = "\n".join(lines).rstrip()
        if len(content) > self.MAX_CONTENT:
            content = content[:self.MAX_CONTENT].rstrip() + "\n…（内容过长已截断）"
        title = f"{emoji} 直播{period_word} · {label}"
        return title, content

    @staticmethod
    def _append_room_breakdown(lines: List[str], sessions: List[dict]):
        by_room: Dict[int, List[dict]] = {}
        for s in sessions:
            by_room.setdefault(s.get("room_id"), []).append(s)
        for rid in sorted(by_room.keys(), key=lambda x: (x is None, x)):
            rs = by_room[rid]
            a = aggregate_sessions(rs)
            rtitle = next((s.get("title") for s in rs if s.get("title")), "")
            lines.append(f"━━ **房间 {rid}**{('  ' + rtitle) if rtitle else ''}")
            lines.append(
                f"{a['count']} 场 · 累计 {format_duration(a['total_sec'])} · "
                f"场均 {format_duration(a['avg_sec'])} · 峰值 {a['peak_online']}"
            )
        # 当期最长 3 场
        top = sorted(sessions, key=lambda s: int(s.get("duration_sec") or 0), reverse=True)[:3]
        if top:
            lines.append("")
            lines.append("🏆 **最长的几场**")
            for s in top:
                wd = s.get("weekday")
                wd_cn = WEEKDAY_CN[wd] if isinstance(wd, int) and 0 <= wd < 7 else ""
                t = (s.get("title") or "").strip()
                if len(t) > 20:
                    t = t[:20] + "…"
                lines.append(
                    f"  • {s.get('date','')}({wd_cn}) · {format_duration(s.get('duration_sec') or 0)}"
                    f"{(' · ' + t) if t else ''}"
                )

    @staticmethod
    def _append_monthly_breakdown(lines: List[str], sessions: List[dict]):
        month_count: Counter = Counter()
        month_secs: Dict[int, int] = {}
        for s in sessions:
            st = s.get("start_ts")
            try:
                mon = datetime.fromtimestamp(st).month if st else None
            except (OSError, ValueError, OverflowError):
                mon = None
            if mon is None:
                continue
            month_count[mon] += 1
            month_secs[mon] = month_secs.get(mon, 0) + int(s.get("duration_sec") or 0)
        lines.append("📅 **逐月分布**")
        for mon in range(1, 13):
            if month_count.get(mon):
                lines.append(
                    f"  • {mon:>2} 月: {month_count[mon]} 场 · {format_duration(month_secs.get(mon, 0))}"
                )
        if month_secs:
            busiest = max(month_secs.items(), key=lambda kv: kv[1])
            lines.append("")
            lines.append(f"🔥 **最活跃月份**: {busiest[0]} 月（累计 {format_duration(busiest[1])}）")


# ═══════════════════════════════════════════════
#  4.6 弹幕长连接（关键词报警 / 礼物·SC·上舰统计）
# ═══════════════════════════════════════════════
#
#  整体软依赖：websocket-client 缺失则 DanmakuManager.available=False，
#  所有入口降级为 no-op，主监控流程零影响。
#  协议：优先 protover=2(zlib，标准库)，服务器强推 protover=3 时用 brotli 兜底。

class BiliWBI:
    """B 站 wbi 签名：从 nav 接口取 img_key/sub_key，按官方混淆表生成 w_rid。

    getDanmInfo 现在要求 wbi 签名，否则可能 412。key 会缓存（当天有效），
    取不到时返回 None，调用方据此降级（不签名直接试，或用默认 host）。
    """
    NAV_URL = "https://api.bilibili.com/x/web-interface/nav"
    MIXIN_TAB = [
        46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35, 27, 43, 5, 49,
        33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13, 37, 48, 7, 16, 24, 55, 40,
        61, 26, 17, 0, 1, 60, 51, 30, 4, 22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11,
        36, 20, 34, 44, 52,
    ]

    def __init__(self, client: "SimpleHTTPClient", logger: Optional[logging.Logger] = None):
        self._client = client
        self._logger = logger or logging.getLogger(__name__)
        self._mixin_key: Optional[str] = None
        self._fetched_date: str = ""

    def _get_mixin_key(self) -> Optional[str]:
        today = datetime.now().strftime("%Y-%m-%d")
        if self._mixin_key and self._fetched_date == today:
            return self._mixin_key
        try:
            data = self._client.get_json(self.NAV_URL, retries=1)
            wbi = (data.get("data") or {}).get("wbi_img") or {}
            img = os.path.basename(wbi.get("img_url", "")).split(".")[0]
            sub = os.path.basename(wbi.get("sub_url", "")).split(".")[0]
            if not img or not sub:
                return None
            raw = img + sub
            mixin = "".join(raw[i] for i in self.MIXIN_TAB if i < len(raw))[:32]
            self._mixin_key = mixin
            self._fetched_date = today
            return mixin
        except Exception as e:
            self._logger.debug(f"取 wbi key 失败: {e}")
            return None

    def sign(self, params: dict) -> dict:
        """对参数做 wbi 签名，返回带 wts/w_rid 的新 dict；拿不到 key 时原样返回。"""
        mixin = self._get_mixin_key()
        if not mixin:
            return dict(params)
        signed = dict(params)
        signed["wts"] = int(time.time())
        items = sorted(signed.items())
        query = urllib.parse.urlencode(items)
        w_rid = hashlib.md5((query + mixin).encode("utf-8")).hexdigest()
        signed["w_rid"] = w_rid
        return signed


def _danmaku_encode(operation: int, body: bytes = b"") -> bytes:
    """封装 B 站直播数据包：16 字节头 + body。
    头: [总长4][头长2=16][协议版本2][操作码4][序列号4=1]。auth/heartbeat 用 protover=1。
    """
    header = struct.pack(">IHHII", 16 + len(body), 16, 1, operation, 1)
    return header + body


def _danmaku_decode(data: bytes) -> List[Tuple[int, bytes]]:
    """拆包 B 站推送，返回 [(操作码, body), ...]。
    protover=2(zlib)/3(brotli) 的包体是压缩后的"多个子包"，解压后递归再拆。
    """
    out: List[Tuple[int, bytes]] = []
    offset = 0
    n = len(data)
    while offset + 16 <= n:
        try:
            total_len, header_len, protover, operation, _seq = struct.unpack(
                ">IHHII", data[offset:offset + 16])
        except struct.error:
            break
        if total_len < 16 or offset + total_len > n:
            break
        body = data[offset + header_len:offset + total_len]
        if protover == 2:
            try:
                out.extend(_danmaku_decode(zlib.decompress(body)))
            except Exception:
                pass
        elif protover == 3:
            if _HAS_BROTLI:
                try:
                    out.extend(_danmaku_decode(_brotli.decompress(body)))
                except Exception:
                    pass
        else:
            out.append((operation, body))
        offset += total_len
    return out


# 大航海等级→名称。GUARD_BUY 的 guard_level: 1=总督 2=提督 3=舰长。
GUARD_LEVEL_NAME = {1: "总督", 2: "提督", 3: "舰长"}
# 盯人样本/明细封顶，避免单场爆量撑爆 sessions.jsonl 与飞书卡片。
WATCH_DANMU_SAMPLE_CAP = 20
WATCH_SC_TEXT_CAP = 10
WATCH_GIFT_ITEM_CAP = 30


@dataclass
class DanmakuStats:
    """单场直播的弹幕/打赏聚合。所有金额以金瓜子累计，导出时再折算人民币。"""
    danmu_count: int = 0
    gift_count: int = 0
    gift_coins: int = 0          # 礼物金瓜子总额（仅金瓜子，银瓜子=免费不计）
    sc_count: int = 0
    sc_coins: int = 0            # SC 金额（RMB×1000，统一成金瓜子口径）
    guard_count: int = 0
    guard_coins: int = 0         # 上舰金额（金瓜子口径）
    _users: set = field(default_factory=set)
    _gifters: Counter = field(default_factory=Counter)  # uid→累计金瓜子，用于 Top 打赏
    # —— 盯人子跟踪器（watch_uid 指定的单个用户的本场明细）——
    # 仅在事件 uid==watch_uid 时累计；用于"单独总结我"的发言/礼物。
    # 显示名 _watch_name 从首个匹配事件捕获，无需单独配置。
    watch_uid: int = 0
    _watch_name: str = ""
    _watch_danmu: int = 0
    _watch_danmu_samples: List[str] = field(default_factory=list)
    _watch_gifts: List[dict] = field(default_factory=list)   # {name,num,rmb}
    _watch_gift_rmb: float = 0.0
    _watch_sc_count: int = 0
    _watch_sc_rmb: float = 0.0
    _watch_sc_texts: List[str] = field(default_factory=list)
    _watch_guard_count: int = 0
    _watch_guard_rmb: float = 0.0
    _watch_guard_level: int = 0

    def _add_user(self, uid: int, uname: str = ""):
        # 匿名连接时 B站把 uid 屏蔽为 0、用户名打码（如"リ***"）。
        # 优先用 uid 去重；uid=0 时退而用打码用户名（粗略但好过全算一个人）。
        key = uid if uid else (f"n:{uname}" if uname else None)
        if key is not None:
            self._users.add(key)

    def _is_watch(self, uid: int, uname: str = "") -> bool:
        """命中盯人用户则顺便缓存其 uname，返回 True。uid=0(被屏蔽)永不命中。"""
        if self.watch_uid and uid and uid == self.watch_uid:
            if uname and not self._watch_name:
                self._watch_name = uname
            return True
        return False

    def on_danmu(self, uid: int, text: str, uname: str = ""):
        self.danmu_count += 1
        self._add_user(uid, uname)
        if self._is_watch(uid, uname):
            self._watch_danmu += 1
            if text and len(self._watch_danmu_samples) < WATCH_DANMU_SAMPLE_CAP:
                self._watch_danmu_samples.append(text)

    def on_gift(self, uid: int, uname: str, coin_type: str, total_coin: int, num: int, gift_name: str = ""):
        # 仅统计付费礼物（gold）。免费的银瓜子礼物（silver）不计入流水。
        if coin_type == "gold" and total_coin > 0:
            self.gift_count += num
            self.gift_coins += total_coin
            if uname:
                self._gifters[uname] += total_coin
        self._add_user(uid, uname)
        if self._is_watch(uid, uname) and coin_type == "gold" and total_coin > 0:
            rmb = total_coin / GOLD_PER_RMB
            self._watch_gift_rmb += rmb
            if len(self._watch_gifts) < WATCH_GIFT_ITEM_CAP:
                self._watch_gifts.append({"name": gift_name, "num": num, "rmb": round(rmb, 2)})

    def on_super_chat(self, uid: int, uname: str, price_rmb: int, text: str = ""):
        # SC 的 price 字段是人民币元。统一折成金瓜子口径累计。
        self.sc_count += 1
        coins = int(price_rmb) * GOLD_PER_RMB
        self.sc_coins += coins
        if uname:
            self._gifters[uname] += coins
        self._add_user(uid, uname)
        if self._is_watch(uid, uname):
            self._watch_sc_count += 1
            self._watch_sc_rmb += price_rmb
            if text and len(self._watch_sc_texts) < WATCH_SC_TEXT_CAP:
                self._watch_sc_texts.append(text)

    def on_guard(self, uid: int, uname: str, total_coin: int, num: int, guard_level: int = 0):
        # 上舰 GUARD_BUY 的 price 是金瓜子；total_coin 已是总额。
        self.guard_count += num
        self.guard_coins += total_coin
        if uname:
            self._gifters[uname] += total_coin
        self._add_user(uid, uname)
        if self._is_watch(uid, uname):
            self._watch_guard_count += num
            self._watch_guard_rmb += total_coin / GOLD_PER_RMB
            if guard_level:
                self._watch_guard_level = guard_level

    @property
    def total_coins(self) -> int:
        return self.gift_coins + self.sc_coins + self.guard_coins

    @property
    def total_rmb(self) -> float:
        return self.total_coins / GOLD_PER_RMB

    def top_gifter(self) -> Optional[Tuple[str, int]]:
        return self._gifters.most_common(1)[0] if self._gifters else None

    def watch_session_fields(self) -> Optional[dict]:
        """盯人用户的本场明细；未配置 watch_uid 返回 None。"""
        if not self.watch_uid:
            return None
        total_rmb = self._watch_gift_rmb + self._watch_sc_rmb + self._watch_guard_rmb
        active = bool(self._watch_danmu or total_rmb)
        return {
            "uid": self.watch_uid,
            "name": self._watch_name or str(self.watch_uid),
            "danmu_count": self._watch_danmu,
            "danmu_samples": list(self._watch_danmu_samples),
            "gift_rmb": round(self._watch_gift_rmb, 2),
            "gifts": list(self._watch_gifts),
            "sc_count": self._watch_sc_count,
            "sc_rmb": round(self._watch_sc_rmb, 2),
            "sc_texts": list(self._watch_sc_texts),
            "guard_count": self._watch_guard_count,
            "guard_rmb": round(self._watch_guard_rmb, 2),
            "guard_level": self._watch_guard_level,
            "total_rmb": round(total_rmb, 2),
            "active": active,
        }

    def watch_stop_line(self) -> str:
        """渲染下播飞书通知里盯人用户的一行；无活动返回 ""。"""
        w = self.watch_session_fields()
        if not w or not w["active"]:
            return ""
        parts: List[str] = []
        if w["danmu_count"]:
            parts.append(f"弹幕 {w['danmu_count']} 条")
        if w["gift_rmb"] > 0 or w["gifts"]:
            names = [f"{g['name'] or '?'}×{g['num']}" for g in w["gifts"] if g.get("name")]
            name_str = "、".join(names[:3]) + ("等" if len(names) > 3 else "")
            parts.append(f"礼物 ¥{w['gift_rmb']:.0f}" + (f"（{name_str}）" if name_str else ""))
        if w["sc_count"]:
            t = w["sc_texts"][0] if w["sc_texts"] else ""
            t = (t[:10] + "…") if len(t) > 10 else t
            parts.append(f"SC ¥{w['sc_rmb']:.0f}×{w['sc_count']}" + (f"「{t}」" if t else ""))
        if w["guard_count"]:
            lvl = GUARD_LEVEL_NAME.get(w["guard_level"], "上舰")
            parts.append(f"{lvl}×{w['guard_count']}")
        if not parts:
            return ""
        return f"🌟 {w['name']} 本场：" + " | ".join(parts)

    def to_session_fields(self) -> dict:
        """导出到会话记录的字段（写进 sessions.jsonl，供报表聚合）。"""
        top = self.top_gifter()
        fields = {
            "danmu_count": self.danmu_count,
            "unique_users": len(self._users),
            "gift_coins": self.gift_coins,
            "sc_count": self.sc_count,
            "sc_coins": self.sc_coins,
            "guard_count": self.guard_count,
            "total_rmb": round(self.total_rmb, 2),
            "top_gifter": (top[0] if top else ""),
            "top_gifter_rmb": round(top[1] / GOLD_PER_RMB, 2) if top else 0,
        }
        w = self.watch_session_fields()
        if w is not None:
            fields["watch_user"] = w
        return fields


# 弹幕包操作码
_OP_HEARTBEAT = 2
_OP_HEARTBEAT_REPLY = 3   # 人气值
_OP_SEND_MSG = 5          # 业务消息（弹幕/礼物/SC/上舰等 notify）
_OP_AUTH = 7
_OP_AUTH_REPLY = 8

DANMAKU_DEFAULT_HOST = "broadcastlv.chat.bilibili.com"


class DanmakuClient:
    """单房间弹幕长连接。后台线程跑 WebSocketApp + 心跳，断线自动重连。

    事件经 on_event(kind, payload) 回调上抛（kind: 'danmu'/'gift'/'sc'/'guard'），
    由上层（DanmakuManager）负责喂给 stats、触发关键词/大额报警。
    所有网络/解析异常都被吞掉并记日志，绝不抛到上层影响监控。
    """
    GET_DANMINFO_URL = "https://api.live.bilibili.com/room/v1/Danmu/getConf"

    def __init__(self, room_id: int, real_room_id: int, cookie: str,
                 wbi: "BiliWBI", on_event, logger: Optional[logging.Logger] = None):
        self._room_id = room_id
        self._real_room_id = real_room_id
        self._cookie = cookie
        self._wbi = wbi   # 保留以备将来切回 wbi 接口；getConf 当前无需签名
        self._on_event = on_event
        self._logger = logger or logging.getLogger(__name__)
        self._ws = None
        self._thread: Optional[threading.Thread] = None
        self._hb_thread: Optional[threading.Thread] = None
        self._running = False
        self._token = ""
        self._uid = self._parse_uid_from_cookie(cookie)
        self._connected_at = 0.0

    @staticmethod
    def _parse_uid_from_cookie(cookie: str) -> int:
        m = re.search(r"DedeUserID=(\d+)", cookie or "")
        return int(m.group(1)) if m else 0

    def _fetch_conf(self) -> Tuple[str, List[dict]]:
        """取 token 和 host 列表（getConf 接口，无需 wbi 签名）。
        失败返回 ('', [默认host])，调用方仍可尝试连接。"""
        try:
            params = {"room_id": self._real_room_id, "platform": "pc", "player": "web"}
            data = self._client_get(params)
            d = data.get("data") or {}
            token = d.get("token", "")
            # getConf 用 host_server_list；每项含 host/wss_port/ws_port
            hosts = d.get("host_server_list") or d.get("host_list") or []
            if hosts:
                return token, hosts
        except Exception as e:
            self._logger.debug(f"[{self._room_id}] getConf 失败，用默认 host: {e}")
        return "", [{"host": DANMAKU_DEFAULT_HOST, "wss_port": 443}]

    def _client_get(self, params: dict) -> dict:
        url = f"{self.GET_DANMINFO_URL}?{urllib.parse.urlencode(params)}"
        headers = {
            "User-Agent": "Mozilla/5.0",
            "Referer": f"https://live.bilibili.com/{self._room_id}",
        }
        if self._cookie:
            headers["Cookie"] = self._cookie
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=10) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, name=f"danmaku-{self._room_id}", daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        try:
            if self._ws:
                self._ws.close()
        except Exception:
            pass
        current = threading.current_thread()
        for thread, timeout in ((self._thread, 3), (self._hb_thread, 2)):
            if thread and thread is not current and thread.is_alive():
                thread.join(timeout=timeout)

    def _run(self):
        """连接循环：断线后指数退避重连，直到 stop()。"""
        backoff = 2
        while self._running:
            try:
                token, hosts = self._fetch_conf()
                host = hosts[0]
                url = f"wss://{host['host']}:{host.get('wss_port', 443)}/sub"
                self._token = token
                self._ws = _ws_client.WebSocketApp(
                    url,
                    on_open=self._on_open,
                    on_message=self._on_message,
                    on_error=lambda ws, e: self._logger.debug(f"[{self._room_id}] ws错误: {e}"),
                    on_close=self._on_close,
                )
                # run_forever 阻塞直到连接关闭
                self._ws.run_forever(ping_interval=0)
                if self._connected_at and time.time() - self._connected_at >= 30:
                    backoff = 2
            except Exception as e:
                self._logger.debug(f"[{self._room_id}] 弹幕连接异常: {e}")
            if not self._running:
                break
            time.sleep(backoff)
            backoff = min(60, backoff * 2)  # 指数退避，封顶 60s

    def _on_open(self, ws):
        self._connected_at = time.time()
        try:
            ws.sock.settimeout(None)
        except (AttributeError, OSError):
            pass
        # 发送认证包：protover=2 请求 zlib 压缩（标准库可解）。
        auth = {
            "uid": self._uid, "roomid": self._real_room_id,
            "protover": 2, "platform": "web", "type": 2,
        }
        if getattr(self, "_token", ""):
            auth["key"] = self._token
        try:
            ws.send(_danmaku_encode(_OP_AUTH, json.dumps(auth).encode("utf-8")),
                    opcode=_ws_client.ABNF.OPCODE_BINARY)
        except Exception as e:
            self._logger.debug(f"[{self._room_id}] 发认证包失败: {e}")
            return
        self._logger.info(f"[{self._room_id}] 弹幕连接已建立")
        # 心跳线程：每 25s 发一次，避免 30s 超时被踢
        self._hb_thread = threading.Thread(target=self._heartbeat_loop, args=(ws,),
                                           name=f"danmaku-hb-{self._room_id}", daemon=True)
        self._hb_thread.start()

    def _heartbeat_loop(self, ws):
        while self._running:
            try:
                ws.send(_danmaku_encode(_OP_HEARTBEAT), opcode=_ws_client.ABNF.OPCODE_BINARY)
            except Exception:
                return
            for _ in range(DANMAKU_HEARTBEAT_INTERVAL):
                if not self._running:
                    return
                time.sleep(1)

    def _on_message(self, ws, message):
        # 必须吞掉所有异常：websocket-client 在 on_message 抛异常时会断开连接，
        # 单条坏帧不应拖垮整条长连接。
        try:
            if isinstance(message, str):
                message = message.encode("utf-8")
            self._handle_packets(_danmaku_decode(message))
        except Exception as e:
            self._logger.debug(f"[{self._room_id}] 处理消息帧异常（已忽略）: {e}")

    def _handle_packets(self, packets):
        for op, body in packets:
            if op == _OP_SEND_MSG:
                self._dispatch(body)
            elif op == _OP_AUTH_REPLY:
                self._auth_reply(body)

    def _on_close(self, ws, *args):
        self._logger.debug(f"[{self._room_id}] ws关闭")

    def _auth_reply(self, body):
        pass

    def _dispatch(self, body: bytes):
        """解析一条业务消息 JSON，按 cmd 抽取关键字段，回调上抛。"""
        try:
            msg = json.loads(body.decode("utf-8", "replace"))
        except (json.JSONDecodeError, ValueError):
            return
        cmd = msg.get("cmd", "")
        try:
            if cmd == "DANMU_MSG":
                info = msg.get("info") or []
                text = info[1] if len(info) > 1 else ""
                user = info[2] if len(info) > 2 else []
                uid = user[0] if user else 0
                uname = user[1] if len(user) > 1 else ""
                self._emit("danmu", {"uid": uid, "uname": uname, "text": text})
            elif cmd == "SEND_GIFT":
                d = msg.get("data") or {}
                self._emit("gift", {
                    "uid": d.get("uid", 0), "uname": d.get("uname", ""),
                    "gift_name": d.get("giftName", ""), "num": d.get("num", 1),
                    "coin_type": d.get("coin_type", ""),
                    "total_coin": d.get("total_coin", 0),
                    "event_id": d.get("tid") or d.get("rnd"),
                    "event_ts": d.get("timestamp") or d.get("send_master"),
                })
            elif cmd.startswith("SUPER_CHAT_MESSAGE"):
                d = msg.get("data") or {}
                self._emit("sc", {
                    "uid": d.get("uid", 0),
                    "uname": (d.get("user_info") or {}).get("uname", ""),
                    "price": d.get("price", 0), "text": d.get("message", ""),
                    "event_id": d.get("id"), "event_ts": d.get("ts"),
                })
            elif cmd == "GUARD_BUY":
                d = msg.get("data") or {}
                self._emit("guard", {
                    "uid": d.get("uid", 0), "uname": d.get("username", ""),
                    "num": d.get("num", 1), "total_coin": d.get("price", 0) * d.get("num", 1),
                    "level": d.get("guard_level", 0),
                    "event_id": d.get("id"), "event_ts": d.get("start_time"),
                })
        except Exception as e:
            self._logger.debug(f"[{self._room_id}] 解析 {cmd} 失败: {e}")

    def _emit(self, kind: str, payload: dict):
        try:
            self._on_event(self._room_id, kind, payload)
        except Exception as e:
            self._logger.debug(f"[{self._room_id}] 事件回调异常: {e}")


class LiveEventObserver(DanmakuClient):
    """Observe one room without invoking alerts, danmaku tracking or recording."""
    def __init__(self, room_id, real_room_id, trace, logger, on_live_hint=None):
        super().__init__(room_id, real_room_id, "", None, None, logger)
        self.on_live_hint = on_live_hint
        self.trace = trace
        self.event = f"bili-shadow:{room_id}"
        self.received_frames = 0
        self.heartbeats = 0
        self.business_messages = 0
        self.empty_frames = 0
        self.last_received = None
        self.last_sample = None

    def _handle_packets(self, packets):
        self.received_frames += 1
        self.last_received = time.monotonic()
        if not packets:
            self.empty_frames += 1
        self.heartbeats += sum(op == _OP_HEARTBEAT_REPLY for op, _ in packets)
        super()._handle_packets(packets)

    def sample(self):
        now = time.monotonic()
        if self.last_sample is None or now - self.last_sample >= 300:
            self.last_sample = now
            last = self.last_received
            self.trace.mark(self.event, "websocket_sample", frames=self.received_frames,
                            heartbeat_replies=self.heartbeats, messages=self.business_messages,
                            empty_frames=self.empty_frames, room=self._real_room_id,
                            idle_seconds=None if last is None else round(now - last))

    def _dispatch(self, body):
        self.business_messages += 1
        cmd = str(json.loads(body).get("cmd") or "").partition(":")[0]
        if cmd in ("LIVE", "PREPARING"):
            self.trace.mark(self.event, "websocket_hint", state=cmd)
            if cmd == "LIVE" and self.on_live_hint:
                self.on_live_hint()

    def _auth_reply(self, body):
        self.trace.mark(self.event, "websocket_auth", accepted=json.loads(body).get("code") == 0)

    def _on_close(self, ws, *args):
        self.trace.mark(self.event, "websocket_disconnected")


class DanmakuManager:
    """统筹各房间弹幕连接：开播 start、下播 stop（返回本场 stats）。

    软依赖：websocket-client 缺失时 available=False，start/stop 全为 no-op。
    事件入口 _handle_event 负责：喂 stats、关键词报警、大额打赏实时推送、可选原始落盘。
    """

    def __init__(self, enabled: bool, notifier: "FeishuNotifier", http_client,
                 cookie: str = "", keywords: Optional[List[str]] = None,
                 keyword_alert: bool = True, big_gift_threshold: int = DEFAULT_BIG_GIFT_THRESHOLD,
                 raw_log: bool = False, watch_uid: int = 0,
                 burst_detector: Optional["BurstDetector"] = None,
                 logger: Optional[logging.Logger] = None):
        self._logger = logger or logging.getLogger(__name__)
        self._enabled = enabled
        self._notifier = notifier
        self._cookie = cookie
        self._keywords = [k.strip() for k in (keywords or []) if k.strip()]
        self._keyword_alert = keyword_alert
        self._big_gift_threshold = big_gift_threshold
        self._raw_log = raw_log
        self._watch_uid = watch_uid or 0
        self._burst = burst_detector
        self._wbi = BiliWBI(http_client, self._logger) if http_client else None
        self._clients: Dict[int, DanmakuClient] = {}
        self._stats: Dict[int, DanmakuStats] = {}
        self._lock = threading.Lock()
        self._raw_logger: Optional[logging.Logger] = None
        if not _HAS_WEBSOCKET and enabled:
            self._logger.warning(f"弹幕功能已开启但不可用：{_DANMAKU_IMPORT_ERROR}")
        if enabled and self._watch_uid:
            self._logger.info(f"盯人已启用：跟踪 uid={self._watch_uid} 的发言/礼物")

    @property
    def available(self) -> bool:
        return bool(self._enabled and _HAS_WEBSOCKET and self._wbi is not None)

    def start(self, room_id: int, real_room_id: int):
        if not self.available:
            return
        with self._lock:
            if room_id in self._clients:
                return
            stats = DanmakuStats(watch_uid=self._watch_uid)
            client = DanmakuClient(room_id, real_room_id, self._cookie, self._wbi,
                                   self._handle_event, self._logger)
            self._stats[room_id] = stats
            self._clients[room_id] = client
        client.start()
        self._logger.info(f"[{room_id}] 弹幕统计已启动（真实房间号 {real_room_id}）")

    def stop(self, room_id: int) -> Optional[DanmakuStats]:
        """停止该房间连接并返回本场统计（无则 None）。"""
        with self._lock:
            client = self._clients.get(room_id)
        if client:
            client.stop()
        with self._lock:
            self._clients.pop(room_id, None)
            stats = self._stats.pop(room_id, None)
        if self._burst:
            self._burst.reset(room_id)
        return stats

    def stop_all(self):
        with self._lock:
            clients = list(self._clients.values())
        for c in clients:
            c.stop()
        with self._lock:
            self._clients.clear()
            self._stats.clear()

    def _handle_event(self, room_id: int, kind: str, payload: dict):
        # stats 与 stop() 共用同一把锁；stop 会先等连接线程退出，再取最终快照。
        with self._lock:
            stats = self._stats.get(room_id)
            if stats is None:
                return
            if kind == "danmu":
                stats.on_danmu(payload.get("uid", 0), payload.get("text", ""), payload.get("uname", ""))
            elif kind == "gift":
                stats.on_gift(payload.get("uid", 0), payload.get("uname", ""),
                              payload.get("coin_type", ""), payload.get("total_coin", 0),
                              payload.get("num", 1), payload.get("gift_name", ""))
            elif kind == "sc":
                stats.on_super_chat(payload.get("uid", 0), payload.get("uname", ""),
                                    payload.get("price", 0), payload.get("text", ""))
            elif kind == "guard":
                stats.on_guard(payload.get("uid", 0), payload.get("uname", ""),
                               payload.get("total_coin", 0), payload.get("num", 1),
                               payload.get("level", 0))

        room_url = f"https://live.bilibili.com/{room_id}"
        if kind == "danmu":
            self._raw(room_id, f"弹幕 {payload.get('uname','')}: {payload.get('text','')}")
            self._check_keyword(room_id, payload, room_url)
            if self._burst:
                self._burst.on_danmu(room_id)
        elif kind == "gift":
            self._check_big_gift(room_id, payload, room_url)
        elif kind == "sc":
            self._alert_big(room_id, "🌟 醒目留言 SC",
                            f"**{payload.get('uname','')}** ¥{payload.get('price',0)}\n"
                            f"「{payload.get('text','')}」", room_url,
                            f"sc_{room_id}_{self._event_dedup_suffix(payload)}")
            if self._burst:
                self._burst.on_sc(room_id, int(payload.get("price", 0) or 0),
                                  (payload.get("text", "") or "")[:10])
        elif kind == "guard":
            self._alert_big(room_id, "🛡️ 新上舰",
                            f"**{payload.get('uname','')}** 开通了大航海 ×{payload.get('num',1)}",
                            room_url, f"guard_{room_id}_{self._event_dedup_suffix(payload)}")

    @staticmethod
    def _event_dedup_suffix(payload: dict) -> str:
        identity = payload.get("event_id") or payload.get("event_ts")
        if identity not in (None, "", 0):
            return str(identity)
        stable = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return hashlib.sha256(stable.encode("utf-8")).hexdigest()[:16]

    def _check_keyword(self, room_id: int, payload: dict, room_url: str):
        if not (self._keyword_alert and self._keywords):
            return
        text = payload.get("text", "") or ""
        hit = next((k for k in self._keywords if k in text), None)
        if not hit:
            return
        # 去重粒度为"房间+关键词"，窗口用 FeishuNotifier 全局 DEDUP_SECONDS(5 分钟)：
        # 同一关键词 5 分钟内只报一次，高频刷词不会刷屏。
        self._notifier.send_alert(
            title="🔔 弹幕关键词命中",
            content=(f"**房间号**: {room_id}\n**关键词**: {hit}\n"
                     f"**{payload.get('uname','')}**: {text}\n"
                     f"**链接**: [打开直播间]({room_url})"),
            dedup_key=f"kw_{room_id}_{hit}",
        )

    def _check_big_gift(self, room_id: int, payload: dict, room_url: str):
        if payload.get("coin_type") != "gold":
            return
        coin = payload.get("total_coin", 0)
        if coin < self._big_gift_threshold:
            return
        self._alert_big(
            room_id, "🎁 大额礼物",
            f"**{payload.get('uname','')}** 送出 {payload.get('gift_name','')} ×{payload.get('num',1)}"
            f"（¥{coin / GOLD_PER_RMB:.0f}）", room_url,
            f"biggift_{room_id}_{self._event_dedup_suffix(payload)}")

    def _alert_big(self, room_id: int, title: str, body: str, room_url: str, dedup_key: str):
        self._notifier.send_alert(
            title=title,
            content=f"**房间号**: {room_id}\n{body}\n**链接**: [打开直播间]({room_url})",
            dedup_key=dedup_key,
        )

    def _raw(self, room_id: int, line: str):
        if not self._raw_log:
            return
        if self._raw_logger is None:
            self._raw_logger = logging.getLogger("DanmakuRaw")
            self._raw_logger.setLevel(logging.INFO)
            try:
                h = logging.handlers.RotatingFileHandler(
                    DANMAKU_LOG_FILE, encoding="utf-8", maxBytes=10 * 1024 * 1024, backupCount=3)
                h.setFormatter(logging.Formatter("[%(asctime)s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S"))
                self._raw_logger.addHandler(h)
                self._raw_logger.propagate = False
            except IOError:
                self._raw_log = False
                return
        self._raw_logger.info(f"[{room_id}] {line}")


# ═══════════════════════════════════════════════
#  4.7 回放录制（环形缓冲 + 条件触发切片）
# ═══════════════════════════════════════════════
#
# NVIDIA ShadowPlay 式回放：开播时 ffmpeg 以 segment 模式持续录制，保留最近
# N 分钟滚动覆盖；弹幕/SC 猛增时把当前缓冲段 concat 成一个 flv 存到 clips/。
# 整体软依赖：ffmpeg 不在 PATH 则 available=False，所有入口降级 no-op，
# 主监控流程零影响（同弹幕模块降级哲学）。
# 依赖 danmaku_enabled（猛增检测靠弹幕长连接）+ ffmpeg（已确认本机有 8.1）。

# 回放相关默认值
DEFAULT_REPLAY_BUFFER_MINUTES = 5
DEFAULT_REPLAY_CLIP_DIR = str(DATA_DIR / "clips")
DEFAULT_REPLAY_CLIP_RETENTION_DAYS = 30
DEFAULT_SC_TRIGGER_COOLDOWN = 60      # SC 触发切片冷却（秒）
DEFAULT_DANMU_BURST_THRESHOLD = 10    # 60秒滑动窗口弹幕数阈值（小直播间口径）
DEFAULT_DANMU_BURST_COOLDOWN = 120    # 弹幕触发切片冷却（秒）
DEFAULT_DANMU_BURST_WINDOW = 60       # 滑动窗口长度（秒）
MIN_DISK_FREE_FOR_CLIP = 1024 * 1024 * 1024  # 切片前剩余空间下限 1GB

# 整场录制相关默认值
DEFAULT_RECORD_DIR = str(DATA_DIR / "recordings")
MIN_DISK_FREE_FOR_RECORD = 1024 * 1024 * 1024  # 整场录制前剩余空间下限 1GB
DEFAULT_RECORD_STALL_SECONDS = 180  # 进程存活但文件连续不增长，视为假活并续录


def _safe_recording_name(value: str, fallback: str = "直播") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', '_', str(value or '')).strip(' ._')
    cleaned = re.sub(r'\s+', ' ', cleaned)
    return (cleaned[:80] or fallback).strip()


def _media_tool(name: str) -> Optional[str]:
    """Resolve installed media tools even when a scheduled task has a stale PATH."""
    import shutil
    found = shutil.which(name)
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA", "")
    if local:
        candidate = os.path.join(local, "Microsoft", "WinGet", "Links", name + ".exe")
        if os.path.isfile(candidate):
            # Child packagers also invoke media tools. Repair only this monitor's
            # inherited PATH, not the Windows/user environment.
            directory = os.path.dirname(candidate)
            os.environ['PATH'] = directory + os.pathsep + os.environ.get('PATH', '')
            return candidate
    return None


def _ffmpeg_available() -> bool:
    """Check the resolved executable; never flash a console during probing."""
    try:
        executable = _media_tool("ffmpeg")
        if not executable:
            return False
        r = subprocess.run([executable, "-version"], capture_output=True, timeout=5, check=False,
                           creationflags=(subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0))
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


class ReplayRecorder:
    """单房间回放录制器：ffmpeg 环形缓冲 + 触发切片。

    开播时 start() 起一个 ffmpeg 子进程，-f segment 模式写 N 个 60s 片段、
    segment_wrap 滚动覆盖（环形缓冲）。trigger_clip() 把当前缓冲段 concat
    成一个 flv 存到 clips/。下播 stop() kill ffmpeg、清缓冲。

    所有网络/进程异常都被吞掉只记日志，绝不向上抛影响主监控。
    """

    def __init__(self, enabled: bool = False, buffer_minutes: int = DEFAULT_REPLAY_BUFFER_MINUTES,
                 clip_dir: str = DEFAULT_REPLAY_CLIP_DIR, cookie: str = "",
                 retention_days: int = DEFAULT_REPLAY_CLIP_RETENTION_DAYS,
                 logger: Optional[logging.Logger] = None):
        self._enabled = enabled and _ffmpeg_available()
        self._buffer_minutes = max(1, int(buffer_minutes))
        self._clip_dir = clip_dir
        self._cookie = cookie.strip()
        self._retention_days = max(1, int(retention_days))
        self._logger = logger or logging.getLogger(__name__)
        # room_id → {"proc": Popen, "buf_dir": Path, "url": str}
        self._recs: Dict[int, dict] = {}
        self._lock = threading.Lock()
        if enabled and not _ffmpeg_available():
            self._logger.warning("回放录制已开启但 ffmpeg 不在 PATH，功能降级为 no-op")
        if self._enabled:
            self._cleanup_old_clips()
            self._logger.info(f"回放录制就绪：缓冲 {self._buffer_minutes} 分钟，切片目录 {self._clip_dir}")

    @property
    def available(self) -> bool:
        return bool(self._enabled)

    def is_running(self, room_id: int) -> bool:
        """返回该房间的 ffmpeg 是否仍在运行。"""
        with self._lock:
            rec = self._recs.get(room_id)
            return bool(rec and rec["proc"].poll() is None)

    @staticmethod
    def _disk_free(path: str) -> int:
        try:
            usage = os.statvfs(path) if platform.system() != "Windows" else None
            if usage:
                return usage.f_bavail * usage.f_frsize
            # Windows: shutil.disk_usage
            import shutil
            return shutil.disk_usage(path).free
        except OSError:
            return -1

    def start(self, room_id: int, stream_url: str, fetch_url_fn=None) -> bool:
        """为房间启动环形缓冲录制。stream_url 为空时尝试 fetch_url_fn(room_id) 取。

        返回是否真正启动。已在录 / 未启用 / 取不到流地址 → 返回 False。
        """
        if not self._enabled:
            return False
        # 先检查已有进程，避免健康巡检每轮都重新请求流地址。
        with self._lock:
            existing = self._recs.get(room_id)
            if existing and existing["proc"].poll() is None:
                return True
            if existing:
                exit_code = existing["proc"].poll()
                self._recs.pop(room_id, None)
                self._clean_dir(existing["buf_dir"])
                self._logger.warning(f"[{room_id}] 回放 ffmpeg 已退出(rc={exit_code})，准备自动恢复")
        if not stream_url:
            if fetch_url_fn and not stream_url:
                stream_url = fetch_url_fn(room_id) or ""
            if not stream_url:
                self._logger.debug(f"[{room_id}] 回放：取不到流地址，录制未启动")
                return False
        with self._lock:
            buf_dir = Path(self._clip_dir) / "replay_buffer" / str(room_id)
            try:
                buf_dir.mkdir(parents=True, exist_ok=True)
            except OSError as e:
                self._logger.warning(f"[{room_id}] 回放：建缓冲目录失败: {e}")
                return False
            free = self._disk_free(str(Path(self._clip_dir)))
            if 0 <= free < MIN_DISK_FREE_FOR_CLIP:
                self._logger.warning(
                    f"[{room_id}] 回放：磁盘剩余 {free//1024//1024}MB < 1GB，拒绝启动录制"
                )
                return False
            # 清缓冲目录残留（上次崩溃可能留下旧 segment）
            self._clean_dir(buf_dir)
            # ffmpeg 参数：
            #  -y 覆盖 | -headers 注入 Cookie/Referer（B站拉流要带，否则可能 403）
            #  -f segment -segment_time 60 -segment_wrap N -reset 1 滚动覆盖
            #  -c copy 直接转封装不重编码（省 CPU）
            wrap = self._buffer_minutes
            seg_pattern = str(buf_dir / "seg_%03d.flv")
            args = [_media_tool("ffmpeg"), "-y",
                    "-headers", self._stream_headers(room_id),
                    "-i", stream_url,
                    "-c", "copy",
                    "-f", "segment", "-segment_time", "60",
                    "-segment_wrap", str(wrap), "-reset", "1",
                    "-strftime", "0",
                    seg_pattern]
            try:
                proc = subprocess.Popen(
                    # ffmpeg stderr is continuous; an unread PIPE can block the recorder.
                    args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=(subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0),
                )
            except OSError as e:
                self._logger.warning(f"[{room_id}] 回放：启动 ffmpeg 失败: {e}")
                return False
            self._recs[room_id] = {"proc": proc, "buf_dir": buf_dir, "url": stream_url}
        self._logger.info(f"[{room_id}] 回放录制已启动（缓冲 {self._buffer_minutes} 分钟）")
        return True

    def _stream_headers(self, room_id: int) -> str:
        """ffmpeg -headers 需要的 HTTP 头（每行一个，CRLF 结尾）。"""
        lines = ["User-Agent: Mozilla/5.0", f"Referer: https://live.bilibili.com/{room_id}"]
        cookie = self._cookie_provider() if getattr(self, '_cookie_provider', None) else self._cookie
        if cookie:
            lines.append(f"Cookie: {cookie}")
        return "\r\n".join(lines) + "\r\n"

    @staticmethod
    def _clean_dir(d: Path):
        for f in d.glob("seg_*.flv"):
            try:
                f.unlink()
            except OSError:
                pass

    @staticmethod
    def _ordered_completed_segments(buf_dir: Path, recorder_running: bool) -> List[Path]:
        """按实际写入时间排序环形片段，并排除 ffmpeg 当前仍在写的最新片段。"""
        stamped = []
        for segment in buf_dir.glob("seg_*.flv"):
            try:
                stamped.append((segment.stat().st_mtime_ns, segment))
            except OSError:
                continue
        stamped.sort(key=lambda item: item[0])
        if recorder_running and stamped:
            stamped.pop()  # 最新 mtime 的片段仍可能未写完，交给下一次触发处理
        return [segment for _, segment in stamped]

    def trigger_clip(self, room_id: int, reason: str) -> Optional[str]:
        """把当前缓冲段 concat 成一个 flv 存到 clips/，返回保存路径。

        reason 会出现在文件名/日志里便于回溯。缓冲不足 5 个段时拼现有段
        （刚开播不满 5 分钟也照样切，有几秒拼几秒）。磁盘空间不足跳过并告警。
        """
        if not self._enabled:
            return None
        self._cleanup_old_clips()
        with self._lock:
            rec = self._recs.get(room_id)
        if not rec:
            return None
        buf_dir = rec["buf_dir"]
        # segment_wrap 会循环覆盖编号，文件名不代表时间顺序；按 mtime 排序。
        # ffmpeg 仍运行时排除最新片段，避免 concat 读到半截文件。
        segs = self._ordered_completed_segments(buf_dir, rec["proc"].poll() is None)
        if not segs:
            self._logger.debug(f"[{room_id}] 回放：缓冲目录无片段，无法切片")
            return None
        # 磁盘空间检查
        free = self._disk_free(str(Path(self._clip_dir).parent))
        if 0 <= free < MIN_DISK_FREE_FOR_CLIP:
            self._logger.warning(f"[{room_id}] 回放：磁盘剩余 {free//1024//1024}MB < 1GB，跳过切片")
            return None
        # 切片文件名：房间_日期_时间_原因简述.flv
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_reason = re.sub(r"[^\w\u4e00-\u9fff]+", "_", reason)[:30].strip("_") or "clip"
        clip_name = f"{room_id}_{ts}_{safe_reason}.flv"
        clip_dir = Path(self._clip_dir)
        try:
            clip_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self._logger.warning(f"[{room_id}] 回放：建切片目录失败: {e}")
            return None
        clip_path = clip_dir / clip_name
        # concat demuxer：写一个临时 list 文件，ffmpeg -f concat -i list -c copy out
        list_path = clip_dir / f".{clip_name}.list"
        try:
            with open(list_path, "w", encoding="utf-8") as f:
                for s in segs:
                    # concat demuxer 要求路径转义单引号
                    p = str(s).replace("'", r"'\''")
                    f.write(f"file '{p}'\n")
            # 合成：-c copy 不重编码
            args = [_media_tool("ffmpeg"), "-y", "-f", "concat", "-safe", "0",
                    "-i", str(list_path), "-c", "copy", str(clip_path)]
            r = subprocess.run(args, capture_output=True, timeout=120, check=False,
                               creationflags=(subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0))
            if r.returncode != 0:
                err = r.stderr.decode("utf-8", "replace")[-500:] if r.stderr else ""
                self._logger.warning(f"[{room_id}] 回放：切片合成失败: {err}")
                return None
            size = clip_path.stat().st_size if clip_path.exists() else 0
            if size == 0:
                self._logger.warning(f"[{room_id}] 回放：切片为空，已丢弃")
                clip_path.unlink(missing_ok=True)
                return None
            self._logger.info(f"[{room_id}] 回放切片已保存：{clip_path} ({size//1024}KB) 触发：{reason}")
            return str(clip_path)
        except Exception as e:
            self._logger.warning(f"[{room_id}] 回放：切片异常: {e}")
            clip_path.unlink(missing_ok=True)
            return None
        finally:
            list_path.unlink(missing_ok=True)

    def _cleanup_old_clips(self):
        cutoff = time.time() - self._retention_days * 86400
        removed = 0
        for clip in Path(self._clip_dir).glob("*.flv"):
            try:
                if clip.stat().st_mtime < cutoff:
                    clip.unlink()
                    removed += 1
            except OSError:
                continue
        if removed:
            self._logger.info(f"回放切片清理：删除 {removed} 个超过 {self._retention_days} 天的文件")

    def stop(self, room_id: int):
        """停止该房间录制并清缓冲。"""
        with self._lock:
            rec = self._recs.pop(room_id, None)
        if not rec:
            return
        self._kill_proc(rec["proc"])
        self._clean_dir(rec["buf_dir"])
        try:
            rec["buf_dir"].rmdir()
        except OSError:
            pass
        self._logger.info(f"[{room_id}] 回放录制已停止")

    def stop_all(self):
        with self._lock:
            recs = list(self._recs.items())
            self._recs.clear()
        for rid, rec in recs:
            self._kill_proc(rec["proc"])
            self._clean_dir(rec["buf_dir"])
            try:
                rec["buf_dir"].rmdir()
            except OSError:
                pass

    @staticmethod
    def _kill_proc(proc: subprocess.Popen):
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
            except OSError:
                pass


class FullRecorder:
    """单房间整场录制器：开播时 ffmpeg 连续拉流写单文件，下播时停止。

    与 ReplayRecorder（环形缓冲、滚动覆盖、只留最近N分钟）不同，本类把整场直播
    从开播到下播完整录成 recordings/ 下的文件，永久保留（不自动删除），仅在磁盘
    剩余不足 1GB 时拒绝启动新录制做保护。若 ffmpeg 中途因流地址过期/网络异常退出，
    每轮存活巡检会用新流地址拉起，产生同场的下一个分段文件（房间_日期_时间.flv）。

    所有网络/进程异常都被吞掉只记日志，绝不向上抛影响主监控（同 ReplayRecorder）。
    注意：若同时启用回放录制(replay)与整场录制，会各起一个 ffmpeg 拉同一路流，
    占用双份带宽。
    """
    _package_lock = threading.Lock()

    def __init__(self, enabled: bool = False, record_dir: str = DEFAULT_RECORD_DIR,
                 cookie: str = "", logger: Optional[logging.Logger] = None,
                 stall_seconds: int = DEFAULT_RECORD_STALL_SECONDS, on_package_problem=None):
        self._requested_enabled = enabled
        self._enabled = enabled and _ffmpeg_available()
        self._last_tool_probe = time.monotonic()
        self._record_dir = record_dir
        self._cookie = cookie.strip()
        self._stall_seconds = max(30, int(stall_seconds or DEFAULT_RECORD_STALL_SECONDS))
        self._logger = logger or logging.getLogger(__name__)
        # room_id → 当前录制分段；同一场重连产生的多个分段由 _sessions 归组。
        self._recs: Dict[int, dict] = {}
        self._sessions: Dict[int, dict] = {}
        self._lock = threading.Lock()
        self._package_queue_lock = threading.Lock()
        self._package_queue = {}
        self._package_running = False
        self._space_blocked = False
        self._disk_snapshot = {}
        self._disk_history = deque(maxlen=25)
        self._on_package_problem = on_package_problem
        if enabled and not self._enabled:
            self._logger.warning("整场录制工具不可用，将提醒并定期重新检测 FFmpeg")
        if self._enabled:
            self._logger.info(f"整场录制就绪：保存目录 {self._record_dir}")
            self._recover_recent_packages()

    @property
    def available(self) -> bool:
        if self._requested_enabled and not self._enabled and time.monotonic() - self._last_tool_probe >= 60:
            self._last_tool_probe = time.monotonic()
            self._enabled = _ffmpeg_available()
            if self._enabled:
                self._logger.info("FFmpeg 已恢复，整场录制重新可用")
                self._recover_recent_packages()
        return bool(self._enabled)

    def is_running(self, room_id: int) -> bool:
        """返回该房间的 ffmpeg 是否仍在运行。"""
        with self._lock:
            rec = self._recs.get(room_id)
            return bool(rec and rec["proc"].poll() is None)

    def capture_flags(self, room_id: int) -> tuple[bool, bool]:
        """Return (has media, writer waiting for first media). Both states protect the writer."""
        with self._lock:
            rec = self._recs.get(room_id)
            if not rec or rec["proc"].poll() is not None:
                return False, False
            ready = bool(rec.get("media_confirmed") or (rec.get("progress") or {}).get("media_us", 0) > 0)
            return ready, not ready

    def awaiting_end_check(self, room_id: int, last_live_ts: float) -> bool:
        # Natural end-of-stream often precedes the next room poll. Retry promptly
        # but do not call a normal end a failed launch unless LIVE was reconfirmed.
        with self._lock:
            session = self._sessions.get(room_id) or {}
            return any((s.get("last_media_ts") or 0) > last_live_ts for s in reversed(session.get("segments", ())))

    def sample_storage(self) -> dict:
        """Sample the recording volume once per tick, including active session source sizes."""
        directory = Path(self._record_dir)
        free = self._disk_free(str(directory if directory.exists() else directory.parent))
        with self._lock:
            active = tuple(sorted(s["session_id"] for s in self._sessions.values()))
            paths = [part["path"] for session in self._sessions.values() for part in session["segments"]
                     if part.get("path") and (part.get("integrity") or {}).get("byte_size", 1)]
        total = 0
        for name in paths:
            try:
                total += Path(name).stat().st_size
            except OSError:
                continue
        if free >= 0:
            # Only a truly critical level interrupts a writer. Avoid oscillating around the floor.
            threshold = MIN_DISK_FREE_FOR_RECORD * (2 if self._space_blocked else 1)
            self._space_blocked = free < threshold
        reserve = 10 * 1024**3 + total
        estimates = self._estimate_storage(active, total, free, time.monotonic())
        self._disk_snapshot = dict(free_bytes=free, source_bytes=total, package_reserve_bytes=reserve,
                                   **estimates,
                                   low=0 <= free < max(reserve, 12 * 1024**3),
                                   blocked=self._space_blocked)
        return self._disk_snapshot

    def _estimate_storage(self, sessions, total, free, now):
        # Account for simultaneous writers on this volume. Never stop a recorder
        # on a projection: a temporary export or another application can skew it.
        history = self._disk_history
        if not sessions or free < 0:
            history.clear()
            return {}
        if history and (history[-1][1] != sessions or total < history[-1][2] or
                        now - history[-1][0] > 60):
            history.clear()
        history.append((now, sessions, total, free))
        start, _, original, available = history[0]
        elapsed = now - start
        if elapsed < 30 or total <= original:
            return {}
        source_rate = (total - original) / elapsed
        volume_rate = max(source_rate, (available - free) / elapsed)
        # The MP4 still to be written grows by roughly one byte per new source byte.
        return dict(sample_seconds=round(elapsed), source_bytes_per_sec=round(source_rate),
                    volume_bytes_per_sec=round(volume_rate),
                    capture_seconds_left=max(0, int((free - MIN_DISK_FREE_FOR_RECORD) / volume_rate)),
                    package_seconds_left=max(0, int((free - 10 * 1024**3 - total) /
                                                    (volume_rate + source_rate))))

    def needs_attention(self, room_id: int) -> bool:
        """Nonblocking check. Only the room's serial capture job may stop, probe or replace a writer."""
        with self._lock:
            rec = self._recs.get(room_id)
            return (not rec or rec["proc"].poll() is not None or self._space_blocked
                    or self._sample_is_stalled(rec))

    def is_healthy(self, room_id: int) -> bool:
        """Return whether the recorder is alive and still producing bytes.

        Unlike ``is_running`` this is the periodic supervision path. A live
        but stalled FFmpeg is detached from the active map, stopped and its
        segment is finalized so the caller can immediately fetch a fresh URL.
        """
        with self._lock:
            rec = self._recs.get(room_id)
            if not rec:
                return False
            ended = rec["proc"].poll() is not None
            if not ended and not self._space_blocked and not self._sample_is_stalled(rec):
                return True
            reason = "ffmpeg_exit" if ended else ("disk_low" if self._space_blocked else "stalled")
        if not ended:
            self._logger.warning("[%s] 录制停止并保留分段：%s", room_id, reason)
            self._stop_capture_proc(rec["proc"])
            if rec["proc"].poll() is None:
                self._logger.error("[%s] 旧写入进程尚未结束，拒绝重复起录", room_id)
                return True
        with self._lock:
            if self._recs.get(room_id) is not rec:
                return True
            self._recs.pop(room_id, None)
        self._finalize_segment(room_id, rec, reason, rec["proc"].poll())
        return False

    @staticmethod
    def _disk_free(path: str) -> int:
        try:
            import shutil
            return shutil.disk_usage(path).free
        except OSError:
            return -1

    def _stream_headers(self, room_id: int) -> str:
        """ffmpeg -headers 需要的 HTTP 头（每行一个，CRLF 结尾）。"""
        lines = ["User-Agent: Mozilla/5.0", f"Referer: https://live.bilibili.com/{room_id}"]
        cookie = self._cookie_provider() if getattr(self, '_cookie_provider', None) else self._cookie
        if cookie:
            lines.append(f"Cookie: {cookie}")
        return "\r\n".join(lines) + "\r\n"

    @staticmethod
    def _iso_now() -> str:
        return datetime.now().astimezone().isoformat(timespec="seconds")

    def _manifest_path(self, session_id: str) -> Path:
        return Path(self._record_dir) / ".sessions" / f"{session_id}.json"

    def _write_manifest(self, session: dict) -> bool:
        """原子保存单场录制清单；失败只记录，不影响监控主流程。"""
        path = self._manifest_path(session["session_id"])
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".json.tmp")
            with tmp.open("w", encoding="utf-8") as f:
                json.dump(session, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, path)
            return True
        except OSError as e:
            self._logger.warning(f"[{session.get('room_id')}] 写录制清单失败 {path}: {e}")
            return False

    def _recover_recent_packages(self) -> None:
        """Recover durable pending jobs regardless of their age."""
        manifest_dir = Path(self._record_dir) / ".sessions"
        if not manifest_dir.exists():
            return
        recovered = 0
        for path in sorted(manifest_dir.glob("*.json"), key=lambda item: item.stat().st_mtime):
            try:
                session = json.loads(path.read_text(encoding="utf-8"))
                if session.get("status") == "recording":
                    # FullRecorder is created only after the process-wide lock
                    # is held, so a recording manifest from a previous process
                    # cannot still have a legitimate owner.  Close every open
                    # segment before deciding whether it is recent enough to
                    # package automatically.
                    newest_mtime = 0.0
                    for item in session.get("segments") or []:
                        segment_path = Path(str(item.get("path") or ""))
                        try:
                            newest_mtime = max(newest_mtime, segment_path.stat().st_mtime)
                        except OSError:
                            pass
                        if not item.get("ended_at"):
                            item["ended_at"] = self._iso_now()
                        item["exit_reason"] = item.get("exit_reason") or "monitor_interrupted"
                        if not item.get("integrity"):
                            item["integrity"] = self._probe_file(str(segment_path))
                    ended_ts = newest_mtime or path.stat().st_mtime
                    session["ended_at"] = datetime.fromtimestamp(ended_ts).astimezone().isoformat(timespec="seconds")
                    session["status"] = "interrupted"
                    session["package"] = {"status": "pending", "output_path": None, "error": None}
                    self._write_manifest(session)
                    self._logger.warning(
                        f"[{session.get('room_id', 0)}] 发现上次异常中断的录制会话，已封存并进入恢复队列"
                    )
                if session.get("status") not in ("completed", "interrupted"):
                    continue
                package = session.get("package") or {}
                package_status = package.get("status")
                # "failed" is deliberately terminal so an older recording the
                # user chose to handle manually is not touched on startup.
                # pending/packaging/retry_pending mean a restart interrupted a
                # recoverable job and should be resumed from the source FLV.
                if package_status in ("completed", "partial", "failed") and not package.get("notice_pending"):
                    continue
                self._enqueue_package(session)
                recovered += 1
            except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
                self._logger.debug(f"恢复录制打包时跳过无效清单 {path}: {exc}")
        if recovered:
            self._logger.info(f"发现 {recovered} 场录像尚未打包，已恢复待办队列")

    def _enqueue_package(self, session: dict) -> None:
        with self._package_queue_lock:
            self._package_queue.setdefault(session["session_id"], session)
        self.retry_packages()

    def retry_packages(self) -> None:
        with self._package_queue_lock:
            if self._package_running:
                return
            now = time.time()
            session = next((item for item in self._package_queue.values()
                            if (item.get("package") or {}).get("next_retry_at", 0) <= now), None)
            if session is None:
                return
            self._package_running = True
        try:
            threading.Thread(target=self._run_package_job, args=(session,), daemon=True,
                             name="bili-package").start()
        except RuntimeError:
            with self._package_queue_lock:
                self._package_running = False
            raise

    def _run_package_job(self, session: dict) -> None:
        try:
            self._package_session(session)
        finally:
            with self._package_queue_lock:
                self._package_running = False

    def _package_failed(self, session: dict, detail: str) -> None:
        package = session["package"]
        waiting_space = detail.startswith("打包空间不足")
        if waiting_space:
            package["attempts"] = max(0, package.get("attempts", 1) - 1)
        attempts = package.get("attempts", 1)
        retry = waiting_space or attempts < 3
        package.update(status="retry_pending" if retry else "failed", error=detail,
                       next_retry_at=time.time() + (300 if waiting_space else 60 * 5 ** max(0, attempts - 1)) if retry else 0)
        self._logger.warning("[%s] 录像打包未完成，原片保留：%s", session.get("room_id"), detail)

    def _ensure_session(self, room_id: int, *, title: str = "", streamer_name: str = "",
                        cover_url: str = "") -> dict:
        session = self._sessions.get(room_id)
        if session:
            if title and not session.get("title"):
                session["title"] = title
            if streamer_name and not session.get("streamer_name"):
                session["streamer_name"] = streamer_name
            if cover_url and not session.get("cover_url"):
                session["cover_url"] = cover_url
            return session
        session_id = f"{room_id}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"
        session = {
            "schema_version": 1,
            "session_id": session_id,
            "room_id": room_id,
            "title": title or "",
            "streamer_name": streamer_name or "",
            "cover_url": cover_url or "",
            "cover_path": None,
            "started_at": self._iso_now(),
            "ended_at": None,
            "status": "recording",
            "segments": [],
        }
        self._sessions[room_id] = session
        self._write_manifest(session)
        return session

    def _capture_cover(self, session: dict) -> None:
        cover_url = str(session.get("cover_url") or "").strip()
        if not cover_url or session.get("cover_path") or session.get("cover_pending"):
            return
        session_id = str(session["session_id"])
        room_id = int(session["room_id"])
        session["cover_pending"] = True
        self._write_manifest(session)

        def completed(path: Optional[str]) -> None:
            with self._lock:
                current = self._sessions.get(room_id)
                target = current if current and current.get("session_id") == session_id else session
                target.pop("cover_pending", None)
                if path:
                    target["cover_path"] = path
                    self._logger.info(f"[{room_id}] 直播封面已保存：{path}")
                else:
                    target["cover_error"] = "empty_or_non_image_response"
                    self._logger.debug(f"[{room_id}] 直播封面未能保存")
                self._write_manifest(target)

        def failed(exc: Exception) -> None:
            with self._lock:
                current = self._sessions.get(room_id)
                target = current if current and current.get("session_id") == session_id else session
                target.pop("cover_pending", None)
                target["cover_error"] = str(exc)[:300]
                self._write_manifest(target)
            self._logger.debug(f"[{room_id}] 下载直播封面失败: {exc}")

        cover_base = Path(self._record_dir) / f"{session_id}_封面"
        download_cover_async(
            cover_url,
            cover_base,
            referer=f"https://live.bilibili.com/{room_id}",
            cookie=self._cookie,
            on_complete=completed,
            on_error=failed,
        )

    def _sample_is_stalled(self, rec: dict, now_ts: Optional[float] = None) -> bool:
        """采样文件增长；返回进程是否已连续不产出达到阈值。"""
        now_ts = time.time() if now_ts is None else now_ts
        try:
            size = Path(rec["path"]).stat().st_size
        except OSError:
            size = 0
        last_size = int(rec.get("last_size", -1))
        media_ts = (rec.get("progress") or {}).get("last_media_ts", 0)
        if media_ts > rec.get("last_growth_ts", 0):
            rec["last_growth_ts"] = media_ts
        if size > last_size:
            rec["last_size"] = size
            rec["last_growth_ts"] = now_ts
            return False
        rec.setdefault("last_size", size)
        rec.setdefault("last_growth_ts", now_ts)
        return now_ts - float(rec["last_growth_ts"]) >= self._stall_seconds

    def _probe_file(self, path: str) -> dict:
        """用 ffprobe 做轻量验收；未安装时明确降级为 unavailable。"""
        import shutil
        ffprobe = _media_tool("ffprobe")
        file_path = Path(path)
        try:
            byte_size = file_path.stat().st_size
        except OSError:
            byte_size = 0
        result = {
            "status": "unavailable" if not ffprobe else "invalid",
            "byte_size": byte_size,
            "duration_sec": 0.0,
            "has_video": False,
            "has_audio": False,
            "streams": [],
        }
        if not ffprobe:
            return result
        try:
            proc = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries",
                 "format=duration:stream=codec_type,codec_name", "-of", "json", path],
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=20, creationflags=(subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0),
            )
            payload = json.loads(proc.stdout or "{}") if proc.returncode == 0 else {}
            streams = payload.get("streams") or []
            result["streams"] = [
                {"codec_type": str(s.get("codec_type") or ""),
                 "codec_name": str(s.get("codec_name") or "")}
                for s in streams
            ]
            result["has_video"] = any(s.get("codec_type") == "video" for s in streams)
            result["has_audio"] = any(s.get("codec_type") == "audio" for s in streams)
            try:
                result["duration_sec"] = round(float((payload.get("format") or {}).get("duration") or 0), 3)
            except (TypeError, ValueError):
                pass
            if proc.returncode == 0 and byte_size > 0 and (result["has_video"] or result["has_audio"]):
                result["status"] = "ok"
            else:
                result["error"] = (proc.stderr or "ffprobe did not find playable streams")[-500:]
        except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as e:
            result["error"] = str(e)
        return result

    def _finalize_segment(self, room_id: int, rec: dict, reason: str,
                          exit_code: Optional[int] = None) -> None:
        control = getattr(rec.get("proc"), "stdin", None)
        if control is not None:
            try:
                control.close()
            except OSError:
                pass  # Child may already have closed its end.
        diagnostics = rec.pop("stderr", None)
        error_kind = None
        if diagnostics is not None:
            try:
                end = diagnostics.seek(0, os.SEEK_END)
                diagnostics.seek(max(0, end - 4096))
                tail = diagnostics.read().lower()
                if b"404" in tail and (b"http" in tail or b"not found" in tail):
                    error_kind = "http_404"
                elif b"timed out" in tail:
                    error_kind = "timeout"
                elif b"no space left" in tail:
                    error_kind = "disk_full"
                elif tail.strip():
                    error_kind = "ffmpeg_error"
            except OSError:
                self._logger.debug("[%s] 无法读取 FFmpeg 诊断", room_id)
            finally:
                diagnostics.close()
        session = self._sessions.get(room_id)
        if not session:
            return
        segment = next((s for s in reversed(session["segments"])
                        if s.get("path") == rec.get("path")), None)
        if segment is None:
            return
        segment["ended_at"] = self._iso_now()
        segment["exit_reason"] = reason
        segment["exit_code"] = exit_code
        if error_kind:
            segment["ffmpeg_error_kind"] = error_kind
            self._logger.info("[%s] 录制分段 FFmpeg 诊断：%s (rc=%s)", room_id, error_kind, exit_code)
        segment.update(rec.get("progress") or {})
        segment["integrity"] = self._probe_file(rec["path"])
        if rec.get("trace"):
            integrity = segment["integrity"]
            rec["trace"].mark(rec["trace_event"], "media_validated", attempt=rec["trace_attempt"],
                              result=integrity["status"], positive_duration=integrity.get("duration_sec", 0) > 0)
        self._write_manifest(session)
        integrity = segment["integrity"]
        if integrity.get("status") not in ("ok", "unavailable"):
            self._logger.warning(f"[{room_id}] 录制分段验收异常：{rec['path']}")

    def _close_session(self, room_id: int, status: str = "completed") -> None:
        with self._lock:
            session = self._sessions.pop(room_id, None)
        if not session:
            return
        session["ended_at"] = self._iso_now()
        session["status"] = status
        session["package"] = {"status": "pending", "output_path": None, "error": None}
        self._write_manifest(session)
        if self._enabled:
            self._enqueue_package(session)

    def _package_session(self, session: dict) -> None:
        with self._package_lock:
            package = session.setdefault("package", {})
            if package.get("status") not in ("failed", "completed", "partial"):
                # A previous monitor loop may have finished while this job
                # waited for the same in-process packaging worker.
                manifest = self._manifest_path(session["session_id"])
                try:
                    disk_package = json.loads(manifest.read_text(encoding="utf-8")).get("package") or {}
                    if disk_package.get("status") in ("failed", "completed", "partial"):
                        package.update(disk_package)
                except (OSError, ValueError, AttributeError):
                    pass
            if package.get("status") not in ("failed", "completed", "partial"):
                try:
                    self._package_session_locked(session)
                except Exception as exc:
                    self._package_failed(session, f"{type(exc).__name__}: {exc}")
                    self._logger.exception("自动打包异常，源文件保留")
            terminal = package.get("status") in ("failed", "completed", "partial")
            needs_notice = package.get("status") in ("retry_pending", "failed", "partial")
            package["notice_pending"] = bool(needs_notice and self._on_package_problem
                                             and package.get("problem_notified") != package.get("status"))
            saved = self._write_manifest(session)
            if package["notice_pending"]:
                try:
                    if self._on_package_problem(session):
                        package["problem_notified"] = package["status"]
                except Exception:
                    self._logger.exception("录像打包提醒入队失败")
                if package.get("problem_notified") == package.get("status"):
                    package["notice_pending"] = False
                    saved = self._write_manifest(session)
            if terminal and saved and not package["notice_pending"]:
                with self._package_queue_lock:
                    self._package_queue.pop(session["session_id"], None)
            elif terminal:
                package["next_retry_at"] = time.time() + 60

    def _package_session_locked(self, session: dict) -> None:
        """Create one covered, tagged MP4 from every valid reconnect segment in a session."""
        room_id = int(session.get("room_id") or 0)
        package = session.setdefault("package", {})
        package.update({
            "status": "packaging",
            "output_path": None,
            "error": None,
            "attempts": int(package.get("attempts") or 0) + 1,
        })
        self._write_manifest(session)

        segments = []
        skipped = []
        accepted_attempts = []
        attempts = session.get("segments") or []
        for index, item in enumerate(attempts):
            raw_path = item.get("path")
            path = Path(str(raw_path)) if raw_path else None
            integrity = item.get("integrity") or {}
            if path and path.is_file() and path.stat().st_size > 0 and integrity.get("status") in ("ok", "unavailable"):
                segments.append(path)
                accepted_attempts.append(item)
            elif (index == len(attempts) - 1 and segments and session.get("status") == "completed"
                  and integrity.get("byte_size") == 0 and (not path or not path.exists() or path.stat().st_size == 0)
                  and item.get("exit_reason") == "stream_ended"
                  and (item.get("exit_code") in (0, -875574520, 3419392776)
                       or item.get("ffmpeg_error_kind") == "http_404")):
                package["empty_end_attempt"] = str(raw_path or "")
            else:
                skipped.append(str(raw_path or "未知分段"))
        package["missing_segments"] = skipped
        if not segments:
            package.update({"status": "failed", "error": "没有可用录制分段"})
            self._write_manifest(session)
            self._logger.warning(f"[{room_id}] 自动打包失败：没有可用录制分段")
            return

        deadline = time.time() + 10
        while session.get("cover_pending") and time.time() < deadline:
            time.sleep(0.2)
        cover_path = resolve_cover(session.get("cover_path"))

        streamer = _safe_recording_name(session.get("streamer_name"), f"房间{room_id}")
        title = _safe_recording_name(session.get("title"), "直播")
        session_id = str(session.get("session_id") or f"{room_id}_{int(time.time())}")
        timestamp = session_id.split(f"{room_id}_", 1)[-1].rsplit('_', 1)[0]
        reasons = {s.get("exit_reason") for s in attempts}
        disk_stop = "disk_low" in reasons
        # Joining decodable files cannot prove seamless coverage across a lost
        # stream. A final clean EOF without any later media is a normal end.
        reconnected = any(s.get("exit_reason") == "ffmpeg_exit" for s in accepted_attempts[:-1])
        # A non-zero exit on the last usable segment can lose the tail even
        # when the remaining media decodes. Ignore an empty end probe above.
        abnormal_end = accepted_attempts[-1].get("exit_code") not in (None, 0)
        interrupted = session.get("status") == "interrupted" or reconnected or abnormal_end or bool(
            reasons & {"monitor_shutdown", "monitor_interrupted", "stalled"})
        label = ("缺段_部分录像" if skipped else
                 "中断_部分录像" if disk_stop or interrupted else "完整")
        base = f"{streamer}_{title}_{timestamp}"
        output = Path(self._record_dir) / f"{base}_{label}.mp4"
        trimmed_output = output.with_name(f"{base}_裁尾恢复_部分录像.mp4")
        if output.exists() or trimmed_output.exists():
            output = output.with_name(f"{output.stem}_{session_id[-6:]}{output.suffix}")
            trimmed_output = trimmed_output.with_stem(f"{trimmed_output.stem}_{session_id[-6:]}")

        ok, detail = merge_segments_to_mp4(
            segments,
            output,
            title=str(session.get("title") or ""),
            artist=str(session.get("streamer_name") or ""),
            cover_path=cover_path,
            partial_output_path=trimmed_output,
            reserve_bytes=10 * 1024 ** 3,
        )
        if ok:
            trimmed = Path(detail) == trimmed_output
            package.update({
                "status": "partial" if skipped or trimmed or disk_stop or interrupted else "completed",
                "output_path": detail,
                "cover_path": str(cover_path) if cover_path else None,
                "segment_count": len(segments),
                "error": ("低磁盘保护曾中断录制" if disk_stop else None)
                or ("含小范围裁尾，原片已保留" if trimmed else None)
                or (f"缺少或无效的分段共 {len(skipped)} 个" if skipped else None)
                or ("断流后已续录，无法确认分段之间连续" if reconnected else None)
                or ("FFmpeg 异常退出，结尾可能缺失，原片已保留" if abnormal_end else None)
                or ("录制曾中断，覆盖时间可能不完整" if interrupted else None),
            })
            self._logger.info(
                f"[{room_id}] 本场录像已自动打包：{detail}"
                + (f"，已嵌入封面 {cover_path}" if cover_path else "，本场未取得可用封面")
            )
        else:
            package["segment_count"] = len(segments)
            self._package_failed(session, detail)

    def start(self, room_id: int, stream_url: str = "", fetch_url_fn=None, *,
              title: str = "", streamer_name: str = "", cover_url: str = "",
              history: int = 0, fallback_fetch_url_fn=None, trace=None, event: str = "",
              cancelled: Optional[threading.Event] = None) -> bool:
        """为房间启动整场录制。stream_url 为空时尝试 fetch_url_fn(room_id) 取。

        返回是否真正启动。已在录 / 未启用 / 取不到流地址 / 磁盘不足 → 返回 False。
        """
        if not self._enabled:
            return False
        if cancelled is not None and cancelled.is_set():
            return False
        if self.is_healthy(room_id):
            return True
        if not stream_url and fetch_url_fn:
            stream_url = fetch_url_fn(room_id) or ""
        if cancelled is not None and cancelled.is_set():
            return False
        if trace and event:
            trace.mark(event, "stream_resolved", available=bool(stream_url), protocol=media_protocol(stream_url))
        if not stream_url:
            self._logger.debug(f"[{room_id}] 整场录制：取不到流地址，未启动")
            return False
        record_dir = Path(self._record_dir)
        try:
            record_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            self._logger.warning(f"[{room_id}] 整场录制：建保存目录失败: {e}")
            return False
        free = self._disk_free(str(record_dir))
        if self._space_blocked or 0 <= free < MIN_DISK_FREE_FOR_RECORD:
            self._logger.warning(
                f"[{room_id}] 整场录制：磁盘剩余 {free//1024//1024}MB < 1GB，拒绝启动录制"
            )
            return False
        ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        out_path = record_dir / f"{room_id}_{ts}.flv"
        # ffmpeg 参数：
        #  -y 覆盖 | -headers 注入 Cookie/Referer（B站拉流要带，否则可能 403）
        #  -c copy 直接转封装不重编码（省 CPU）；单文件连续写，不做 segment_wrap。
        args = [_media_tool("ffmpeg"), "-y", "-loglevel", "error",
                "-rw_timeout", "15000000",
                "-headers", self._stream_headers(room_id),
                "-i", stream_url,
                "-c", "copy",
                # A stalled HTTP read can prevent q from being handled before
                # Windows terminates FFmpeg. Flush complete FLV packets to the OS
                # instead of leaving the file at an arbitrary AVIO buffer boundary.
                "-flush_packets", "1",
                str(out_path)]
        args = with_hls_history(args, history)
        historical = "-live_start_index" in args
        traced = bool(trace and event)
        allow_fallback = historical and fallback_fetch_url_fn is not None
        ready = threading.Event()
        progress = {}
        attempt = ts
        args[1:1] = ["-progress", "pipe:1"]
        with self._lock:
            # Resolving the URL can take seconds. A concurrent request may
            # already have installed a writer while we were outside the lock.
            if (room_id in self._recs or self._space_blocked
                    or (cancelled is not None and cancelled.is_set())):
                return False
            diagnostics = None
            try:
                try:
                    diagnostics = tempfile.TemporaryFile(dir=record_dir)
                except OSError:
                    self._logger.warning("[%s] 无法创建 FFmpeg 诊断缓冲，继续尝试录制", room_id)
                proc = subprocess.Popen(
                    args, stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=diagnostics or subprocess.DEVNULL,
                    creationflags=(subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0),
                )
            except OSError as e:
                if diagnostics is not None:
                    diagnostics.close()
                self._logger.warning(f"[{room_id}] 整场录制：启动 ffmpeg 失败: {e}")
                if traced:
                    trace.mark(event, "ffmpeg_spawn_failed", attempt=attempt)
                return False
            if traced:
                trace.mark(event, "ffmpeg_started", attempt=attempt, protocol=media_protocol(stream_url),
                           history_segments=history if historical else 0)
            watch_muxed_media(proc.stdout, trace, event, attempt, ready=ready, progress=progress)
            session = self._ensure_session(
                room_id, title=title, streamer_name=streamer_name, cover_url=cover_url
            )
            started_ts = time.time()
            rec = {
                "proc": proc,
                "path": str(out_path),
                "session_id": session["session_id"],
                "last_size": -1,
                "last_growth_ts": started_ts,
                "stderr": diagnostics,
                "trace": trace,
                "trace_event": event,
                "trace_attempt": attempt,
                "progress": progress,
            }
            self._recs[room_id] = rec
            session["segments"].append({
                "path": str(out_path),
                "started_at": self._iso_now(),
                "ended_at": None,
                "exit_reason": None,
                "exit_code": None,
                "integrity": None,
            })
            self._write_manifest(session)
            self._capture_cover(session)
        # A launched FFmpeg can exit on its first HTTP request. Only acknowledge media,
        # never Popen success. This wait is on the room worker, not the polling thread.
        deadline = time.monotonic() + (10 if allow_fallback else 18)
        while proc.poll() is None and time.monotonic() < deadline:
            if cancelled is not None and cancelled.is_set():
                return False  # stop() or stop_all() owns finalization after joining this worker
            if ready.wait(0.15):
                break
        timed_out = proc.poll() is None and not ready.is_set()
        def has_media():
            try:
                # A bare FLV header does not qualify. Support progress-pipe failures
                # without killing a writer whose output is already substantial.
                return ready.is_set() or out_path.stat().st_size >= 65536
            except OSError:
                return ready.is_set()
        if proc.poll() is not None and not ready.is_set():
            ready.wait(0.12)  # allow the final progress record to drain on a short stream
        if has_media():
            rec["media_confirmed"] = True
            self._logger.info("[%s] 整场录制已写入媒体：%s", room_id, out_path)
            return True
        if timed_out:
            self._stop_capture_proc(proc)
        if proc.poll() is None:
            return False  # keep ownership if Windows did not finish stopping it
        with self._lock:
            if self._recs.get(room_id) is not rec:
                return False
            del self._recs[room_id]
        reason = "startup_timeout" if timed_out else "ffmpeg_exit"
        self._finalize_segment(room_id, rec, reason, proc.poll())
        if traced:
            trace.mark(event, "capture_start_incomplete", attempt=attempt, reason=reason)
        if allow_fallback and not (cancelled is not None and cancelled.is_set()):
            if traced:
                trace.mark(event, "hls_history_fallback", attempt=attempt, reason=reason)
            return self.start(room_id, fetch_url_fn=fallback_fetch_url_fn, title=title,
                              streamer_name=streamer_name, cover_url=cover_url, trace=trace, event=event, cancelled=cancelled)
        return False

    def stop(self, room_id: int):
        """停止该房间录制（文件保留）。"""
        with self._lock:
            rec = self._recs.get(room_id)
        if not rec:
            self._close_session(room_id)
            return
        self._stop_capture_proc(rec["proc"])
        if rec["proc"].poll() is None:
            self._logger.error("[%s] 写入进程尚未退出，保留当前分段，不提前收尾", room_id)
            return
        with self._lock:
            if self._recs.get(room_id) is not rec:
                return
            del self._recs[room_id]
        self._finalize_segment(room_id, rec, "stream_ended", rec["proc"].poll())
        self._close_session(room_id)
        self._logger.info(f"[{room_id}] 整场录制已停止：{rec['path']}")

    def stop_all(self):
        with self._lock:
            recs = list(self._recs.items())
        for rid, rec in recs:
            self._stop_capture_proc(rec["proc"])
            if rec["proc"].poll() is None:
                self._logger.error("[%s] 写入进程未退出，跳过打包并保留现场", rid)
                continue
            with self._lock:
                if self._recs.get(rid) is not rec:
                    continue
                del self._recs[rid]
            self._finalize_segment(rid, rec, "monitor_shutdown", rec["proc"].poll())
            self._close_session(rid, status="interrupted")

    @classmethod
    def _stop_capture_proc(cls, proc: subprocess.Popen):
        if proc.poll() is not None:
            return
        # Windows terminate() skips FLV trailer and buffered packets.
        try:
            proc.stdin.write(b"q\n")
            proc.stdin.flush()
            proc.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired, ValueError, AttributeError):
            cls._kill_proc(proc)

    @staticmethod
    def _kill_proc(proc: subprocess.Popen):
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    pass  # The caller checks poll() before detaching any writer.
            except OSError:
                pass


class BurstDetector:
    """弹幕/SC 猛增检测，触发回放切片。

    挂在 DanmakuManager._handle_event 上，每条事件喂数据：
    - SC：每条触发（带冷却），冷却内不重复
    - 弹幕：60 秒滑动窗口计数 ≥ 阈值触发（带冷却）
    触发时调 on_burst 回调（上层用它调 ReplayRecorder.trigger_clip + 发飞书）。
    线程安全：弹幕长连接后台线程与主线程都会调，加锁保护共享状态。
    """

    def __init__(self, sc_trigger: bool = True, sc_cooldown: int = DEFAULT_SC_TRIGGER_COOLDOWN,
                 danmu_burst: bool = True, danmu_threshold: int = DEFAULT_DANMU_BURST_THRESHOLD,
                 danmu_cooldown: int = DEFAULT_DANMU_BURST_COOLDOWN,
                 danmu_window: int = DEFAULT_DANMU_BURST_WINDOW,
                 on_burst=None, logger: Optional[logging.Logger] = None):
        self._sc_trigger = sc_trigger
        self._sc_cooldown = sc_cooldown
        self._danmu_burst = danmu_burst
        self._danmu_threshold = max(1, danmu_threshold)
        self._danmu_cooldown = danmu_cooldown
        self._danmu_window = danmu_window
        self._on_burst = on_burst  # callback(room_id, reason)
        self._logger = logger or logging.getLogger(__name__)
        self._lock = threading.Lock()
        self._danmu_times: Dict[int, List[float]] = {}   # room_id → [epoch,...]
        self._sc_last_trigger: Dict[int, float] = {}     # room_id → epoch
        self._danmu_last_trigger: Dict[int, float] = {}  # room_id → epoch

    def on_sc(self, room_id: int, price: int, uname: str = ""):
        if not self._sc_trigger:
            return
        now = time.time()
        with self._lock:
            last = self._sc_last_trigger.get(room_id, 0)
            if now - last < self._sc_cooldown:
                return
            self._sc_last_trigger[room_id] = now
        reason = f"SC ¥{price}" + (f"「{uname}」" if uname else "")
        self._fire(room_id, reason)

    def on_danmu(self, room_id: int):
        if not self._danmu_burst:
            return
        now = time.time()
        with self._lock:
            times = self._danmu_times.setdefault(room_id, [])
            times.append(now)
            # 清理窗口外
            cutoff = now - self._danmu_window
            while times and times[0] < cutoff:
                times.pop(0)
            count = len(times)
            if count < self._danmu_threshold:
                return
            # 达阈值，且冷却外才触发
            last = self._danmu_last_trigger.get(room_id, 0)
            if now - last < self._danmu_cooldown:
                return
            self._danmu_last_trigger[room_id] = now
            # 触发后清空窗口，避免持续高位每条都触发（冷却已兜底，双保险）
            times.clear()
        self._fire(room_id, f"弹幕爆发 {count}条/{self._danmu_window}秒")

    def _fire(self, room_id: int, reason: str):
        if not self._on_burst:
            return
        try:
            self._on_burst(room_id, reason)
        except Exception as e:
            self._logger.debug(f"回放触发回调异常: {e}")

    def reset(self, room_id: int):
        """下播时清该房间的窗口/冷却状态。"""
        with self._lock:
            self._danmu_times.pop(room_id, None)
            self._sc_last_trigger.pop(room_id, None)
            self._danmu_last_trigger.pop(room_id, None)


# ═══════════════════════════════════════════════
#  5. 直播间自动打开保护
# ═══════════════════════════════════════════════

class LiveRoomOpenDetector:
    BROWSER_PROCESS_NAMES = ("chrome", "msedge", "firefox", "brave")

    def __init__(self, logger: Optional[logging.Logger] = None):
        self._logger = logger or logging.getLogger(__name__)

    @staticmethod
    def _candidate_ids(room_id: int, status: Optional[LiveStatus]) -> List[str]:
        ids = {str(room_id)}
        if status and status.room_id:
            ids.add(str(status.room_id))
        return sorted(ids)

    @staticmethod
    def _chromium_user_data_dirs() -> List[Path]:
        local = os.environ.get("LOCALAPPDATA")
        if not local:
            return []
        base = Path(local)
        return [
            base / "Google" / "Chrome" / "User Data",
            base / "Microsoft" / "Edge" / "User Data",
            base / "BraveSoftware" / "Brave-Browser" / "User Data",
        ]

    def _session_files(self) -> List[Path]:
        files: List[Path] = []
        for user_data in self._chromium_user_data_dirs():
            if not user_data.exists():
                continue
            try:
                profiles = [
                    p for p in user_data.iterdir()
                    if p.is_dir() and (p.name == "Default" or p.name.startswith("Profile "))
                ]
            except OSError as e:
                # Chromium 运行时可能锁定 User Data，枚举失败降级为 debug。
                self._logger.debug(f"枚举 {user_data} profile 失败: {e}")
                continue
            for profile in profiles:
                sessions = profile / "Sessions"
                if not sessions.exists():
                    continue
                try:
                    files.extend(
                        p for p in sessions.iterdir()
                        if p.is_file() and (p.name.startswith("Session_") or p.name.startswith("Tabs_"))
                    )
                except OSError as e:
                    self._logger.debug(f"枚举 {sessions} 失败: {e}")
                    continue
        return files

    def _is_open_in_chromium_sessions(self, room_id: int, status: Optional[LiveStatus]) -> bool:
        patterns = [
            f"live.bilibili.com/{candidate}".encode("utf-8")
            for candidate in self._candidate_ids(room_id, status)
        ]
        session_files = self._session_files()
        now = time.time()
        stale_threshold = 600  # 10 分钟：只认最近更新的 session 文件，避免残留误判
        for file_path in session_files:
            try:
                # 跳过长时间未更新的 session 文件（浏览器残留）
                if now - file_path.stat().st_mtime > stale_threshold:
                    continue
                data = file_path.read_bytes()
                if any(pattern in data for pattern in patterns):
                    return True
            except OSError as e:
                # 浏览器运行中锁定文件属正常，降级为 debug，不刷屏。
                self._logger.debug(f"读取 session 文件失败 {file_path}: {e}")
                continue
        if not session_files:
            self._logger.debug("未找到任何 Chromium session 文件，跳过 session 检测")
        return False

    def _window_titles(self) -> List[str]:
        if platform.system() != "Windows":
            return []
        command = (
            "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
        "Get-Process chrome,msedge,firefox,brave -ErrorAction SilentlyContinue | "
            "Where-Object { $_.MainWindowTitle } | "
            "Select-Object -ExpandProperty MainWindowTitle"
        )
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-Command", command],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=3,
                check=False,
                creationflags=(subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0),
            )
            if result.returncode == 0:
                return [line.strip() for line in result.stdout.splitlines() if line.strip()]
        except (OSError, subprocess.SubprocessError):
            pass
        return []

    def _is_open_by_window_title(self, room_id: int, status: Optional[LiveStatus]) -> bool:
        titles = self._window_titles()
        if not titles:
            return False
        # 1. 匹配直播间标题（如"主播昵称-杂谈"出现在窗口标题里）
        if status and len(status.title.strip()) >= 4:
            title = status.title.strip()
            if any(title in wt for wt in titles):
                return True
        # 2. 兜底：匹配房间 URL（有些浏览器窗口标题含 live.bilibili.com/{id}）
        for candidate in self._candidate_ids(room_id, status):
            url_pattern = f"live.bilibili.com/{candidate}"
            if any(re.search(re.escape(url_pattern) + r"(?=$|[/?#\s\]）)])", wt) for wt in titles):
                return True
        return False

    def is_live_room_open(self, room_id: int, status: Optional[LiveStatus]) -> bool:
        # Fresh Edge snapshots cover background tabs that window titles cannot see.
        wanted = set(self._candidate_ids(room_id, status))
        try:
            for path in (Path(DATA_DIR) / "edge_tabs").glob("*.json"):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if (0 <= time.time() - float(data["updated_at"]) <= 45
                            and wanted.intersection(data["rooms"])):
                        self._logger.info(f"[{room_id}] Edge 扩展确认直播间已打开，跳过新标签页")
                        return True
                except (OSError, ValueError, TypeError, KeyError):
                    continue
        except OSError:
            pass
        return (
            self._is_open_in_chromium_sessions(room_id, status)
            or self._is_open_by_window_title(room_id, status)
        )


class AutoOpenManager:
    DEDUP_SECONDS = 30 * 60

    def __init__(
        self,
        enabled: bool,
        delay_seconds: int,
        logger: Optional[logging.Logger] = None,
        detector: Optional[LiveRoomOpenDetector] = None,
    ):
        self._enabled = enabled
        self._delay_seconds = delay_seconds
        self._logger = logger or logging.getLogger(__name__)
        self._detector = detector or LiveRoomOpenDetector(self._logger)
        self._timers: Dict[int, threading.Timer] = {}
        self._lock = threading.Lock()
        self._state_file = Path(AUTO_OPEN_STATE_FILE)
        self._last_opened_at: Dict[int, float] = self._load_open_state()

    def _load_open_state(self) -> Dict[int, float]:
        try:
            raw = json.loads(self._state_file.read_text(encoding="utf-8"))
            now = time.time()
            return {
                int(room_id): float(opened_at)
                for room_id, opened_at in (raw.get("last_opened_at") or {}).items()
                if now - float(opened_at) < 7 * 24 * 3600
            }
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return {}

    def _save_open_state_locked(self):
        try:
            tmp = self._state_file.with_suffix(self._state_file.suffix + ".tmp")
            tmp.write_text(
                json.dumps(
                    {"last_opened_at": {str(k): v for k, v in self._last_opened_at.items()}},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            os.replace(tmp, self._state_file)
        except OSError as e:
            self._logger.warning(f"保存自动打开防重状态失败: {e}")

    def _recently_opened(self, room_id: int) -> bool:
        with self._lock:
            opened_at = self._last_opened_at.get(room_id, 0.0)
        elapsed = time.time() - opened_at
        if 0 <= elapsed < self.DEDUP_SECONDS:
            remain = max(1, int((self.DEDUP_SECONDS - elapsed) / 60) + 1)
            self._logger.info(f"[{room_id}] 近 30 分钟已自动打开过，跳过重复打开（约 {remain} 分钟后解除）")
            return True
        return False

    def _mark_opened(self, room_id: int):
        with self._lock:
            self._last_opened_at[room_id] = time.time()
            self._save_open_state_locked()

    def schedule(self, room_id: int, status: Optional[LiveStatus]):
        if not self._enabled:
            return

        with self._lock:
            if room_id in self._timers:
                self._timers[room_id].cancel()
            timer = threading.Timer(
                self._delay_seconds,
                self._open_if_needed,
                args=(room_id, status),
            )
            timer.daemon = True
            self._timers[room_id] = timer
            timer.start()
        self._logger.info(f"已安排 {self._delay_seconds}s 后检查是否需要自动打开直播间")

    def cancel(self, room_id: Optional[int] = None):
        with self._lock:
            if room_id is None:
                timers = list(self._timers.values())
                self._timers.clear()
            else:
                timer = self._timers.pop(room_id, None)
                timers = [timer] if timer else []
            for timer in timers:
                timer.cancel()

    # Microsoft Edge 可执行路径：优先用户安装版，其次系统版。用于强制用 Edge 打开直播间，
    # 不依赖系统默认浏览器设置（webbrowser.open 会走默认浏览器，可能是 Chrome/Firefox）。
    EDGE_EXE_PATHS = [
        os.path.join(os.environ.get("ProgramFiles(x86)", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("ProgramFiles", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "Edge", "Application", "msedge.exe"),
    ]

    @classmethod
    def _find_edge(cls) -> Optional[str]:
        """返回第一个存在的 msedge.exe 路径，找不到返回 None。"""
        for p in cls.EDGE_EXE_PATHS:
            if p and os.path.isfile(p):
                return p
        return None

    @staticmethod
    def _foreground_blocking_game() -> Optional[str]:
        if platform.system() != "Windows":
            return None
        try:
            import csv
            import ctypes
            pid = ctypes.c_ulong()
            hwnd = ctypes.windll.user32.GetForegroundWindow()
            ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            output = subprocess.check_output(
                ["tasklist.exe", "/FI", f"PID eq {pid.value}", "/FO", "CSV", "/NH"],
                encoding="mbcs", errors="ignore", creationflags=subprocess.CREATE_NO_WINDOW, timeout=3,
            )
            exe = next(csv.reader([output])).pop(0).lower()
            if exe == "cs2.exe":
                return exe
            if exe == "valorant-win64-shipping.exe":
                cn_tasks = subprocess.check_output(
                    ["tasklist.exe", "/FO", "CSV", "/NH"], encoding="mbcs",
                    errors="ignore", creationflags=subprocess.CREATE_NO_WINDOW, timeout=3,
                ).lower()
                if "aclos-launcher.exe" in cn_tasks or "aclosgameproxy.exe" in cn_tasks:
                    return exe
            return None
        except Exception:
            return None

    def _open_if_needed(self, room_id: int, status: Optional[LiveStatus]):
        url = f"https://live.bilibili.com/{room_id}"
        try:
            if self._recently_opened(room_id):
                return
            game = self._foreground_blocking_game()
            if game:
                self._logger.info(f"前台正在运行 {game}，跳过自动打开直播间")
                return
            already_open = self._detector.is_live_room_open(room_id, status)
            if already_open:
                return
            edge = self._find_edge()
            if edge:
                # 强制用 Edge 打开，但复用现有窗口，避免每次开播堆出一个新窗口。
                # 注意：msedge.exe 是 GUI 程序，不能加 CREATE_NO_WINDOW（那会阻止
                # 它创建窗口，导致进程启动了但窗口不显示）。GUI 程序默认不弹控制台，
                # 所以这里不设 creationflags。
                subprocess.Popen([edge, "--new-tab", url])
                self._mark_opened(room_id)
                self._logger.info(f"已用 Edge 打开直播间: {url}")
            else:
                # Edge 找不到时回退到默认浏览器（不阻断功能）
                self._logger.warning("未找到 msedge.exe，回退到默认浏览器打开直播间")
                webbrowser.open(url, new=2)
                self._mark_opened(room_id)
        except Exception as e:
            self._logger.error(f"自动打开直播间失败: {e}", exc_info=True)
            self._logger.debug(f"异常详情: {type(e).__name__}: {e}")
        finally:
            with self._lock:
                self._timers.pop(room_id, None)


# ═══════════════════════════════════════════════
#  6. 进程锁
# ═══════════════════════════════════════════════

class ProcessLock:
    def __init__(self, lock_path: str, logger: Optional[logging.Logger] = None):
        self._lock_path = lock_path
        self._lock = CrossPlatformFileLock(lock_path)
        self._logger = logger or logging.getLogger(__name__)

    def __enter__(self) -> "ProcessLock":
        if not self._lock.acquire(blocking=False):
            # 拿不到锁：可能是真有实例在跑，也可能是孤儿锁（上次崩溃残留）。
            # 检查锁文件里记录的 PID 是否还活着；死了就清理孤儿锁后重试一次。
            if self._try_reclaim_stale_lock():
                self._logger.info(f"检测到并清理了孤儿锁（上次进程异常退出），重新获取锁成功")
                return self
            raise LockAcquisitionError(
                f"另一个实例正在运行（锁文件: {self._lock_path}）"
            )
        self._write_lock_owner()
        self._logger.debug(f"进程锁已获取: {self._lock_path}")
        return self

    def _write_lock_owner(self):
        """拿到锁后写入当前 PID + 时间，供后续孤儿锁检测使用。

        必须用锁持有的同一 fd 写（write_content）：Windows 下 os.open 默认不共享，
        另起 fd 的 open("w") 会 PermissionError，导致 owner 永远写不进去、
        孤儿锁检测形同虚设。
        """
        try:
            payload = json.dumps({"pid": os.getpid(), "started_at": time.time()}).encode("utf-8")
            self._lock.write_content(payload)
        except Exception:
            pass  # 写失败不影响运行，只是放弃孤儿锁检测能力

    def _read_lock_owner(self) -> Optional[int]:
        """读取锁文件里记录的 PID。读不出返回 None。

        优先用锁持有的同一 fd 读（持锁状态下外部 open 会被拒）；
        若还未持锁（acquire 前），退回到普通文件读取。
        """
        # 已持锁：用同一 fd 读
        raw = self._lock.read_content()
        if raw is None:
            # 未持锁（acquire 前的判定阶段）：普通文件读
            try:
                with open(self._lock_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    return int(data.get("pid", 0)) or None
            except (json.JSONDecodeError, IOError, ValueError, TypeError, FileNotFoundError):
                return None
        try:
            data = json.loads(raw.decode("utf-8", "replace"))
            return int(data.get("pid", 0)) or None
        except (json.JSONDecodeError, ValueError, TypeError):
            return None

    def _try_reclaim_stale_lock(self) -> bool:
        """尝试回收孤儿锁。成功返回 True（已重新拿到锁）。"""
        # 注意：此处 acquire 已失败，self._lock 没有持有锁（fd 已被 acquire 失败路径关闭），
        # 因此 _read_lock_owner 会走普通文件读分支。
        owner_pid = self._read_lock_owner()
        if owner_pid is None:
            # 锁文件不可读，无法判断，保守起见不回收
            return False
        if is_pid_alive(owner_pid):
            # 持有锁的进程还活着，确实有实例在跑
            return False
        # 持有者已死 → 孤儿锁。先释放我们当前持有的 fd（acquire 失败时仍占着 fd），
        # 删除残留锁文件，再重新 acquire。
        self._logger.warning(
            f"锁文件指向的进程 PID={owner_pid} 已不存在，判定为孤儿锁，尝试回收"
        )
        self._lock.release()
        try:
            if os.path.exists(self._lock_path):
                os.remove(self._lock_path)
        except OSError as e:
            self._logger.warning(f"删除孤儿锁文件失败: {e}")
            return False
        if self._lock.acquire(blocking=False):
            self._write_lock_owner()
            return True
        return False

    def __exit__(self, exc_type, exc_val, exc_tb) -> bool:
        self._lock.cleanup()
        self._logger.debug("进程锁已释放并清理")
        return False


# ═══════════════════════════════════════════════
#  7. 冷却管理器
# ═══════════════════════════════════════════════

class CooldownManager:
    def __init__(self, cooldown_file: str, logger: Optional[logging.Logger] = None):
        self._file = cooldown_file
        self._logger = logger or logging.getLogger(__name__)
        self._lock = threading.Lock()

    def _read_state(self) -> dict:
        try:
            with open(self._file, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError, FileNotFoundError):
            pass
        return {}

    def _write_state(self, state: dict):
        atomic_write_json(self._file, state, self._logger)

    def is_cooling_down(self) -> Tuple[bool, float]:
        with self._lock:
            state = self._read_state()
            until = state.get("cooldown_until", 0)
            remaining = until - time.time()
            return (True, remaining) if remaining > 0 else (False, 0.0)

    def trigger_cooldown(self, seconds: int, reason: str = ""):
        with self._lock:
            self._next_probe = time.monotonic() + min(60, seconds)
            until = time.time() + seconds
            state = {
                "cooldown_until": until,
                "triggered_at": datetime.now().isoformat(),
                "duration_seconds": seconds,
                "reason": reason,
            }
            self._write_state(state)
            self._logger.warning(
                f"全局冷却已触发: {seconds}秒 | 原因: {reason} | "
                f"解除时间: {datetime.fromtimestamp(until).isoformat()}"
            )

    def clear_cooldown(self):
        with self._lock:
            self._write_state({})
            self._logger.info("全局冷却已清除")

    def allow_probe(self, interval=60):
        """多房间共享一个低频恢复探针，不能每个房间同时冲击风控接口。"""
        with self._lock:
            now = time.monotonic()
            if now < getattr(self, "_next_probe", 0):
                return False
            self._next_probe = now + interval
            return True


# ═══════════════════════════════════════════════
#  7.5 本地通知模块（不依赖网络，断网也能弹窗）
# ═══════════════════════════════════════════════

class LocalNotifier:
    """Windows 本地通知：Toast 弹窗，不依赖网络。
    优先级：BurntToast 模块 > 原生 Windows.UI.Notifications > MessageBoxW 兜底。
    每个去重 key 在 DEDUP_SECONDS 内只弹一次，避免网络持续断开时反复弹窗骚扰。

    性能要点：
    - _detect_method 结果落盘缓存，避免每次启动都同步拉起两次 PowerShell（冷启动约 2s）。
    - notify() 把 PowerShell/MessageBox 调用丢到后台线程，主监控循环不被阻塞
      （实测单次弹窗约 1.3s，同步执行会拖慢检查间隔）。
    """
    DEDUP_SECONDS = 300  # 5 分钟内同一 key 不重复弹
    METHOD_CACHE_FILE = str(DATA_DIR / "notifier_method.json")
    METHOD_CACHE_TTL = 86400  # 缓存有效期 24h，过期重探
    # 降级链：按优先级依次尝试，任一成功即停。运行时失败实时降级并更新缓存。
    _METHOD_CHAIN = ("burnttoast", "native_toast", "messagebox")

    def __init__(self, logger: Optional[logging.Logger] = None, enabled: bool = True):
        self._logger = logger or logging.getLogger(__name__)
        self._enabled = enabled and platform.system() == "Windows"
        self._last_shown: Dict[str, float] = {}
        self._dedup_lock = threading.Lock()
        self._method: Optional[str] = self._detect_method()

    @property
    def method_name(self) -> str:
        return self._method if self._enabled and self._method else "disabled"

    @staticmethod
    def _load_cached_method() -> Optional[str]:
        """读缓存的方法名。过期或不可读返回 None。"""
        try:
            with open(LocalNotifier.METHOD_CACHE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if time.time() - float(data.get("ts", 0)) < LocalNotifier.METHOD_CACHE_TTL:
                return data.get("method")
        except (json.JSONDecodeError, IOError, ValueError, TypeError):
            pass
        return None

    @staticmethod
    def _save_cached_method(method: str):
        try:
            atomic_write_json(LocalNotifier.METHOD_CACHE_FILE,
                              {"method": method, "ts": time.time()}, None)
        except Exception:
            pass  # 缓存写失败不影响功能，下次重探即可

    def _detect_method(self) -> Optional[str]:
        """探测可用的通知方式，结果落盘缓存。

        缓存策略：命中缓存且为最高优先级（burnttoast）直接用；命中缓存但不是
        burnttoast（如 native_toast/messagebox）则仍重探一次 BurntToast——
        因为用户可能在我们缓存之后才装上 BurntToast，不应错过最佳通知方式。
        """
        if not self._enabled:
            return None
        cached = self._load_cached_method()
        if cached == "burnttoast":
            self._logger.debug(f"本地通知方式(缓存): {cached}")
            return cached
        # 缓存不是 burnttoast（或没缓存）：重探 BurntToast，可能用户后来装了
        _cflags = subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Get-Module -ListAvailable -Name BurntToast | Select-Object -First 1 -ExpandProperty Name"],
                capture_output=True, text=True, timeout=4, check=False,
                creationflags=_cflags,
            )
            if r.returncode == 0 and "BurntToast" in r.stdout:
                self._logger.debug("本地通知方式: BurntToast（重探命中，覆盖旧缓存）")
                self._save_cached_method("burnttoast")
                return "burnttoast"
        except (OSError, subprocess.SubprocessError):
            pass
        # 缓存仍有效（native_toast/messagebox）就沿用，省掉第二次 PowerShell 冷启动
        if cached:
            self._logger.debug(f"本地通知方式(缓存): {cached}")
            return cached
        # 无缓存：探测原生 Toast
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null; echo OK"],
                capture_output=True, text=True, timeout=4, check=False,
                creationflags=_cflags,
            )
            if r.returncode == 0 and "OK" in r.stdout:
                self._logger.debug("本地通知方式: 原生 Toast")
                self._save_cached_method("native_toast")
                return "native_toast"
        except (OSError, subprocess.SubprocessError):
            pass
        # 兜底：MessageBoxW
        self._logger.debug("本地通知方式: MessageBoxW（兜底）")
        self._save_cached_method("messagebox")
        return "messagebox"

    def _should_dedup(self, key: str) -> bool:
        if not key:
            return False
        with self._dedup_lock:
            now = time.time()
            last = self._last_shown.get(key, 0)
            return now - last < self.DEDUP_SECONDS

    def _mark_shown(self, key: str):
        if key:
            with self._dedup_lock:
                now = time.time()
                self._last_shown[key] = now
                # 清理过期 key
                expired = [k for k, v in self._last_shown.items() if now - v > self.DEDUP_SECONDS * 2]
                for k in expired:
                    self._last_shown.pop(k, None)

    def notify(self, title: str, message: str, dedup_key: str = "",
               critical: bool = False) -> bool:
        """弹出本地通知。返回是否"被接受"（已去重则返回 False）。

        异步执行：实际弹窗丢到后台守护线程，不阻塞调用方（主监控循环）。
        因此返回 True 仅表示"已安排弹出"，不代表弹窗已显示完成。

        critical=True 用于"网络断开/监控崩溃"等最关键事件：在 Toast 之外
        额外弹一个 MessageBoxW 对话框。Toast 可能被专注助手/通知权限静默，
        但 MessageBoxW 是阻塞式弹框、TOPMOST+SETFOREGROUND，几乎不可能被
        吞掉，确保关键事件一定被看见。MessageBoxW 在 daemon 线程里跑，阻塞
        不影响主监控循环（对话框会一直等到用户点确定才消失，正好强制确认）。
        """
        if not self._enabled or not self._method:
            return False
        # 原子 check+mark：与 FeishuNotifier/NtfyNotifier 一致，避免并发线程同时过冷却。
        if dedup_key:
            with self._dedup_lock:
                now = time.time()
                if now - self._last_shown.get(dedup_key, 0) < self.DEDUP_SECONDS:
                    return False
                self._last_shown[dedup_key] = now
                # 顺手清理过期 key
                expired = [k for k, v in self._last_shown.items()
                           if now - v > self.DEDUP_SECONDS * 2]
                for k in expired:
                    self._last_shown.pop(k, None)
        method = self._method
        threading.Thread(
            target=self._dispatch,
            args=(method, title, message, critical),
            daemon=True,
        ).start()
        return True

    def _dispatch(self, method: str, title: str, message: str,
                  critical: bool = False):
        """后台线程执行弹窗。失败时按降级链实时降级，并更新缓存。

        不再只调一种方式：BurntToast 失败 → 原生 Toast → MessageBoxW，
        任一成功即停。降级后更新缓存，下次启动直接用成功的方式。

        critical=True 时，Toast 成功后再额外弹一个 MessageBoxW——Toast 可能被
        专注助手/通知权限静默，MessageBoxW 强制弹框保证关键事件被看见。
        """
        # 构造本次降级链：从当前 method 开始，后续按 _METHOD_CHAIN 顺序补齐。
        chain = list(self._METHOD_CHAIN)
        try:
            start_idx = chain.index(method)
        except ValueError:
            start_idx = 0
        chain = chain[start_idx:]
        toast_ok = False
        success_method = None
        for m in chain:
            try:
                if m == "burnttoast":
                    ok = self._notify_burnttoast(title, message)
                elif m == "native_toast":
                    ok = self._notify_native(title, message)
                else:
                    ok = self._notify_messagebox(title, message)
                if ok:
                    # 成功且与缓存记录不同 → 更新缓存
                    if m != self._method:
                        self._method = m
                        self._save_cached_method(m)
                        self._logger.info(f"本地通知降级至 {m}（原 {method} 失败），已更新缓存")
                    toast_ok = True
                    success_method = m
                    break
            except Exception as e:
                self._logger.debug(f"本地通知 {m} 异常: {e}")
                continue
        if not toast_ok:
            self._logger.warning(f"本地通知所有方式均失败（{chain}）")
        # 关键事件：Toast 成功后再补一个 MessageBoxW（Toast 可能被专注助手/通知权限静默，
        # MessageBoxW 强制弹框保证看见）。若降级链已用 MessageBoxW 则不重复弹。
        if critical and toast_ok and success_method != "messagebox":
            try:
                self._notify_messagebox(title, message)
            except Exception as e:
                self._logger.debug(f"critical MessageBoxW 补充失败: {e}")

    def _notify_burnttoast(self, title: str, message: str) -> bool:
        """通过 BurntToast 模块弹 Toast。成功返回 True。"""
        ps = (
            "New-BurntToastNotification -Text @($env:MONITORSUITE_TOAST_TITLE,$env:MONITORSUITE_TOAST_BODY)"
        )
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True, timeout=8, check=False,
                env={**os.environ, "MONITORSUITE_TOAST_TITLE": title, "MONITORSUITE_TOAST_BODY": message},
                creationflags=(subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0),
            )
            if r.returncode != 0:
                self._logger.debug(f"BurntToast 失败 rc={r.returncode}: {r.stderr.decode('utf-8','replace')[:200]}")
                return False
            return True
        except (OSError, subprocess.SubprocessError) as e:
            self._logger.debug(f"BurntToast 异常: {e}")
            return False

    def _notify_native(self, title: str, message: str) -> bool:
        """通过原生 WinRT Toast API 弹 Toast。成功返回 True。"""
        ps = (
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null;"
            "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null;"
            f"$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
            f"$nodes = $xml.GetElementsByTagName('text'); $nodes.Item(0).AppendChild($xml.createTextNode($env:MONITORSUITE_TOAST_TITLE)) | Out-Null; $nodes.Item(1).AppendChild($xml.createTextNode($env:MONITORSUITE_TOAST_BODY)) | Out-Null;"
            f"$toast = [Windows.UI.Notifications.ToastNotification]::new($xml);"
            f"[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}}\\WindowsPowerShell\\v1.0\\powershell.exe').Show($toast)"
        )
        try:
            r = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps],
                capture_output=True, timeout=8, check=False,
                env={**os.environ, "MONITORSUITE_TOAST_TITLE": title, "MONITORSUITE_TOAST_BODY": message},
                creationflags=(subprocess.CREATE_NO_WINDOW if platform.system() == "Windows" else 0),
            )
            if r.returncode != 0:
                self._logger.debug(f"原生Toast失败 rc={r.returncode}: {r.stderr.decode('utf-8','replace')[:200]}")
                return False
            return True
        except (OSError, subprocess.SubprocessError) as e:
            self._logger.debug(f"原生Toast异常: {e}")
            return False

    def _notify_messagebox(self, title: str, message: str) -> bool:
        """兜底：MessageBoxW（阻塞式对话框）。已在后台 _dispatch 线程内调用，无需再开线程。"""
        try:
            import ctypes
            # MB_ICONWARNING (0x30) | MB_TOPMOST (0x40000) | MB_SETFOREGROUND (0x10000)
            ctypes.windll.user32.MessageBoxW(0, message, title, 0x30 | 0x40000 | 0x10000)
            return True
        except Exception as e:
            self._logger.debug(f"MessageBoxW异常: {e}")
            return False


# ═══════════════════════════════════════════════
#  7.5 电话 / 响铃通知（叫醒通道）
# ═══════════════════════════════════════════════
#
# 两个互补的「叫醒」通道，弥补飞书/本地通知在「人不在桌前、手机静音」时的盲区：
# • NtfyNotifier：往 ntfy.sh 发 priority=5 推送 → 手机 Tasker 触发循环响铃绕过静音。
#   零成本、零注册、纯标准库。Android 最佳（Tasker 能绕静音）。
# • PhoneNotifier：调 Twilio Calls API 真打电话给手机（TTS 播报）。
#   兜底，手机没电/没网/B 没叫醒时仍能响。需 Twilio 账号 + 海外信用卡。
# 两者都是软依赖：未配置 no-op，失败只 debug 日志，不影响主监控。
# 死机场景（进程已挂）走 Cloudflare Worker 复用同一套凭证（见配置指南）。

# 叫醒通道默认冷却：每房间 1 小时一次，防闪断重开/状态抖动刷屏打爆电话。
DEFAULT_PHONE_COOLDOWN = 3600
DEFAULT_NTFY_SERVER = "https://ntfy.sh"


def _close_http_error(error):
    """HTTPError owns an open response even when urlopen never returns."""
    if isinstance(error, urllib.error.HTTPError):
        try:
            error.close()
        except OSError:
            pass


class NtfyNotifier:
    """ntfy.sh 推送通知（叫醒通道 B）。

    开播时往 ntfy.sh 的指定 topic POST 一条 priority=5（最高级，Android 强制送达）
    的消息。配合手机端 ntfy app + Tasker，可实现「收到该 topic 推送 → 循环响铃 +
    绕过静音」，等同闹钟叫醒。

    设计：
    - 零成本、免注册：ntfy.sh 公共服务，topic 即频道名，自选随机串防他人订阅。
    - priority=5 在 Android 上会绕过勿扰/静音强制送达（Tasker 再做响铃）。
    - 异步发送（守护线程），网络异常不阻塞主循环。
    - 带每房间冷却（默认 1h），防闪断重开刷屏。
    - 未配置 topic → no-op。
    """

    def __init__(self, enabled: bool = False, topic: str = "",
                 server: str = DEFAULT_NTFY_SERVER, cooldown: int = DEFAULT_PHONE_COOLDOWN,
                 logger: Optional[logging.Logger] = None):
        self._enabled = enabled and bool(topic)
        self._topic = topic.strip()
        self._server = server.rstrip("/")
        self._cooldown = max(0, cooldown)
        self._logger = logger or logging.getLogger(__name__)
        self._last_sent: Dict[int, float] = {}
        self._lock = threading.Lock()

    @property
    def is_configured(self) -> bool:
        return self._enabled

    def notify(self, room_id: int, title: str, message: str, *, trace=None, event="") -> bool:
        """发一条 priority=5 推送。冷却内返回 False，未配置返回 False。"""
        if not self._enabled or not self._topic:
            return False
        # 原子 check+mark：与 FeishuNotifier 一致，避免并发线程同时过冷却检查重复发送。
        with self._lock:
            now = time.time()
            if now - self._last_sent.get(room_id, 0) < self._cooldown:
                return False
            self._last_sent[room_id] = now
        url = f"{self._server}/{self._topic}"
        threading.Thread(target=self._worker, args=(url, title, message, room_id, now),
                         kwargs=dict(trace=trace, event=event) if trace else {}, daemon=True).start()
        return True

    def _worker(self, url: str, title: str, message: str,
                room_id: Optional[int] = None, sent_at: Optional[float] = None, *, trace=None, event=""):
        try:
            if trace:
                trace.mark(event, "notification_attempt", channel="ntfy")
            req = urllib.request.Request(
                url, data=message.encode("utf-8"),
                headers={
                    "Title": "Bili Live",           # HTTP header 只能安全使用 latin-1/ASCII
                    "Priority": "5",                 # 最高级，Android 强制送达/响铃
                    "Tags": "rotating_light,bell",   # 图标提示
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                resp.read()
            if trace:
                trace.mark(event, "notification_remote_ack", channel="ntfy")
        except Exception as e:
            _close_http_error(e)
            if trace:
                trace.mark(event, "notification_failed", channel="ntfy")
            if room_id is not None:
                with self._lock:
                    if self._last_sent.get(room_id) == sent_at:
                        self._last_sent.pop(room_id, None)
            self._logger.warning(f"ntfy 推送失败，已解除冷却可重试: {type(e).__name__}: {e}")


class PhoneNotifier:
    """Twilio 真电话通知（叫醒通道 D，兜底）。

    开播时调 Twilio Calls API 给你手机打一个真实电话，TTS 播报固定话术
    （话术由 TwiML Bin 提供，如"B站直播间已开播，请查看飞书"）。

    设计：
    - urllib + HTTP Basic Auth（AccountSID:AuthToken），零新依赖。
    - Twiml 参数指向一个 TwiML Bin URL（你在 Twilio 控制台建），告诉 Twilio 说什么。
    - 异步发送（守护线程），网络异常不阻塞主循环。
    - 带每房间冷却（默认 1h），防刷屏打爆电话费。
    - 未配置 → no-op。
    - Twilio 打中国手机大多数能通，偶尔被运营商拦（小概率）。
    """

    TWILIO_CALLS_URL = "https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls.json"

    def __init__(self, enabled: bool = False, account_sid: str = "", auth_token: str = "",
                 from_number: str = "", to_number: str = "", twiml_url: str = "",
                 cooldown: int = DEFAULT_PHONE_COOLDOWN,
                 logger: Optional[logging.Logger] = None):
        has_creds = bool(account_sid and auth_token and from_number and to_number and twiml_url)
        self._enabled = enabled and has_creds
        self._sid = account_sid.strip()
        self._token = auth_token.strip()
        self._from = from_number.strip()
        self._to = to_number.strip()
        self._twiml_url = twiml_url.strip()
        self._cooldown = max(0, cooldown)
        self._logger = logger or logging.getLogger(__name__)
        self._last_sent: Dict[int, float] = {}
        self._lock = threading.Lock()
        if enabled and not has_creds:
            self._logger.warning("电话通知已开启但 Twilio 凭证不全，降级为 no-op")

    @property
    def is_configured(self) -> bool:
        return self._enabled

    def call(self, room_id: int) -> bool:
        """打一个电话。冷却内返回 False，未配置返回 False。"""
        if not self._enabled:
            return False
        # 原子 check+mark：与 FeishuNotifier 一致，避免并发线程同时过冷却检查重复拨号。
        with self._lock:
            now = time.time()
            if now - self._last_sent.get(room_id, 0) < self._cooldown:
                return False
            self._last_sent[room_id] = now
        threading.Thread(
            target=self._worker, args=(room_id, now), daemon=True
        ).start()
        return True

    def _worker(self, room_id: int, sent_at: Optional[float] = None):
        try:
            url = self.TWILIO_CALLS_URL.format(sid=self._sid)
            # 优先用 TwiML Bin URL（话术可自定）；Twilio 规定 Twiml/Url 二选一，这里用 Url。
            body = urllib.parse.urlencode({
                "To": self._to, "From": self._from, "Url": self._twiml_url,
            })
            req = urllib.request.Request(
                url, data=body.encode("utf-8"),
                headers={
                    "Authorization": "Basic " + base64.b64encode(
                        f"{self._sid}:{self._token}".encode("utf-8")).decode("utf-8"),
                    "Content-Type": "application/x-www-form-urlencoded",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                resp.read()
            self._logger.info(f"[{room_id}] 电话通知已拨出（Twilio）")
        except Exception as e:
            _close_http_error(e)
            with self._lock:
                if sent_at is not None and self._last_sent.get(room_id) == sent_at:
                    self._last_sent.pop(room_id, None)
            self._logger.warning(f"电话通知失败，已解除冷却可重试: {type(e).__name__}: {e}")


# ═══════════════════════════════════════════════
#  8. 飞书报警模块
# ═══════════════════════════════════════════════

class FeishuNotifier:
    TOKEN_URL = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal"
    MSG_URL = "https://open.feishu.cn/open-apis/im/v1/messages"
    URGENT_APP_URL = "https://open.feishu.cn/open-apis/im/v1/messages/{message_id}/urgent_app"
    DEDUP_SECONDS = 300
    MAX_TITLE_LEN = 80
    MAX_CONTENT_LEN = 3500

    def __init__(
        self,
        app_id: str = "",
        app_secret: str = "",
        webhook_url: str = "",
        webhook_secret: str = "",
        chat_id: str = "",
        mention_open_ids: Optional[List[str]] = None,
        logger: Optional[logging.Logger] = None,
    ):
        self._app_id = app_id
        self._app_secret = app_secret
        self._webhook_url = webhook_url
        self._webhook_secret = webhook_secret
        self._chat_id = chat_id
        # app 模式下用于 @提醒 和 加急 的 open_id 列表；为空则不 @、不加急。
        self._mention_open_ids = [str(x).strip() for x in (mention_open_ids or []) if str(x).strip()]
        self._logger = logger or logging.getLogger(__name__)

        # 明确发送模式：webhook 与 app 两种都配了时，告警并默认走 webhook（二选一语义）。
        has_webhook = bool(self._webhook_url)
        has_app = bool(self._app_id and self._app_secret and self._chat_id)
        if has_webhook and has_app:
            self._logger.warning(
                "同时配置了飞书 Webhook 与应用（app_id/secret/chat_id），"
                "将默认使用 Webhook；如需走应用模式，请清空 FEISHU_WEBHOOK_URL。"
            )
        self._mode = "webhook" if has_webhook else ("app" if has_app else "none")
        if has_app and self._chat_id.startswith("ou_"):
            self._logger.warning(
                "feishu.chat_id 看起来是 open_id (ou_...) 而非群 chat_id (oc_...)，"
                "App 模式发消息会失败；请把 ou_ 填到 mention_open_ids，chat_id 填 oc_ 开头的群 ID"
            )

        self._token: Optional[str] = None
        self._token_expires: float = 0
        self._token_lock = threading.Lock()
        self._last_alerts: Dict[str, float] = {}
        self._alert_lock = threading.Lock()

    @property
    def is_configured(self) -> bool:
        return self._mode != "none"

    def _should_dedup(self, key: str) -> bool:
        with self._alert_lock:
            now = time.time()
            last = self._last_alerts.get(key, 0)
            return now - last < self.DEDUP_SECONDS

    def _mark_sent(self, key: str):
        if not key:
            return
        with self._alert_lock:
            now = time.time()
            self._last_alerts[key] = now
            expired = [k for k, v in self._last_alerts.items() if now - v > self.DEDUP_SECONDS * 2]
            for k in expired:
                self._last_alerts.pop(k, None)

    def reset_dedup(self, key: str):
        with self._alert_lock:
            self._last_alerts.pop(key, None)

    def send_alert(self, title: str, content: str, dedup_key: str = "") -> bool:
        if not self.is_configured:
            self._logger.warning("飞书未配置，跳过发送")
            return False

        # 原子去重：锁内 check 并立即预占标记，避免 check-then-act 竞态
        # （并发线程同时通过 _should_dedup → 都去发 → 重复发送）。
        # 发送失败再 reset_dedup 回滚，保证下次能重试。
        if dedup_key:
            with self._alert_lock:
                now = time.time()
                last = self._last_alerts.get(dedup_key, 0)
                if now - last < self.DEDUP_SECONDS:
                    self._logger.debug(f"跳过重复通知: {dedup_key}")
                    return False
                # 预占：先标记，让其他并发线程看到"已在处理"
                self._last_alerts[dedup_key] = now

        try:
            if self._mode == "webhook":
                self._send_webhook(title, content)
            elif self._mode == "app":
                self._send_card(title, content)
            else:
                # 非预期模式：回滚预占
                self.reset_dedup(dedup_key)
                return False
            # 成功：标记保留（_mark_sent 已在预占时完成，这里无需重复）
            return True
        except FeishuError as e:
            self._logger.error(f"飞书发送失败: {e}")
            self.reset_dedup(dedup_key)  # 回滚，允许后续重试
            return False
        except Exception as e:
            self._logger.error(f"飞书发送异常: {e}", exc_info=True)
            self.reset_dedup(dedup_key)  # 回滚，允许后续重试
            return False

    def _gen_sign(self, timestamp: int) -> str:
        # 飞书自定义机器人加签算法（官方规定）：
        #   key = timestamp + "\n" + secret
        #   message = 空字符串
        #   sign = base64( HMAC-SHA256(key, message=b"") )
        # 旧实现把 key/message 写反（key=secret、message=timestamp\nsecret），导致配了
        # webhook_secret 时所有带签名请求都会被飞书以签名校验失败拒绝。
        string_to_sign = f"{timestamp}\n{self._webhook_secret}"
        hmac_code = hmac.new(
            string_to_sign.encode("utf-8"),
            b"",
            digestmod=hashlib.sha256,
        ).digest()
        return base64.b64encode(hmac_code).decode("utf-8")

    def _send_webhook(self, title: str, content: str):
        payload: Dict = {
            "msg_type": "interactive",
            "card": {
                "header": {"title": {"tag": "plain_text", "content": title[:self.MAX_TITLE_LEN]}},
                "elements": [{"tag": "markdown", "content": content[:self.MAX_CONTENT_LEN]}],
            },
        }
        if self._webhook_secret:
            ts = int(time.time())
            payload["timestamp"] = str(ts)
            payload["sign"] = self._gen_sign(ts)

        req = urllib.request.Request(
            self._webhook_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                result = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise FeishuError(f"Webhook失败: {self._format_http_error(e)}") from e
        if not self._is_success_response(result):
            raise FeishuError(f"Webhook失败: {self._response_message(result)}")

    def _is_success_response(self, resp: dict) -> bool:
        code = resp.get("code", resp.get("StatusCode"))
        return code == 0

    def _response_message(self, resp: dict) -> str:
        return resp.get("msg") or resp.get("message") or resp.get("StatusMessage") or str(resp)

    @staticmethod
    def _format_http_error(e: urllib.error.HTTPError) -> str:
        """读取 HTTPError 响应 body，便于排查飞书 400 等错误。"""
        try:
            raw = e.read().decode("utf-8", errors="replace")
        except Exception:
            return f"HTTP {e.code} {e.reason}"
        finally:
            _close_http_error(e)
        try:
            parsed = json.loads(raw)
            msg = parsed.get("msg") or parsed.get("message") or raw[:500]
            code = parsed.get("code", parsed.get("StatusCode"))
            return f"HTTP {e.code}: {msg} (api_code={code})"
        except json.JSONDecodeError:
            return f"HTTP {e.code}: {raw[:500]}"

    def _get_token(self) -> str:
        with self._token_lock:
            now = time.time()
            if self._token and now < self._token_expires:
                return self._token

            payload = {"app_id": self._app_id, "app_secret": self._app_secret}
            req = urllib.request.Request(
                self.TOKEN_URL,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    result = json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as e:
                raise FeishuError(f"获取token失败: {self._format_http_error(e)}") from e
            if result.get("code") != 0:
                raise FeishuError(f"获取token失败: {result}")
            self._token = result["tenant_access_token"]
            self._token_expires = now + result.get("expire", 7200) - 300
            return self._token

    def _send_card(self, title: str, content: str):
        token = self._get_token()
        # 用标准 interactive 消息卡片 schema（旧版 schema，支持 action 按钮），
        # 不依赖任何 template_id。旧实现用空 template_id 会被飞书拒绝。
        # 从 content 里提取直播间链接；提取不到（如"网络已恢复"通知）则不加按钮，
        # 避免按钮指向一个无关的硬编码房间。
        room_url_match = re.search(r'\[打开直播间\]\((https?://[^)]+)\)', content)
        room_url = room_url_match.group(1) if room_url_match else None

        # @提醒前缀：配置了 open_id 才加；否则正文不带 @。
        mention_prefix = ""
        if self._mention_open_ids:
            mention_prefix = "".join(f"<at id={oid}></at> " for oid in self._mention_open_ids)

        elements: List[Dict] = [
            {"tag": "div", "text": {"tag": "lark_md", "content": mention_prefix + content[:self.MAX_CONTENT_LEN]}},
        ]
        # 仅在成功提取到房间链接时才加"立即进入房间"按钮
        if room_url:
            elements.append({"tag": "action", "actions": [
                {"tag": "button", "text": {"tag": "plain_text", "content": "立即进入房间"},
                 "type": "primary", "url": room_url}
            ]})

        card = {
            "config": {"wide_screen_mode": True},
            "header": {"template": "red", "title": {"tag": "plain_text", "content": title[:self.MAX_TITLE_LEN]}},
            "elements": elements,
        }
        payload = {
            "receive_id": self._chat_id,
            "msg_type": "interactive",
            "content": json.dumps(card, ensure_ascii=False),
        }
        req = urllib.request.Request(
            f"{self.MSG_URL}?receive_id_type=chat_id",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {token}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                result = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            raise FeishuError(f"发送飞书消息失败: {self._format_http_error(e)}") from e
        if not self._is_success_response(result):
            raise FeishuError(f"发送飞书消息失败: {self._response_message(result)}")
        # 发送加急（强提醒），让消息在飞书客户端以加急形式展示
        # 正确端点: PATCH /open-apis/im/v1/messages/{message_id}/urgent_app?user_id_type=open_id
        # 未配置 mention_open_ids 时跳过加急（没有目标用户）。
        if not self._mention_open_ids:
            return
        try:
            message_id = result.get("data", {}).get("message_id")
            if message_id:
                urgent_url = (
                    self.URGENT_APP_URL.format(message_id=message_id)
                    + "?user_id_type=open_id"
                )
                urgent_req = urllib.request.Request(
                    urgent_url,
                    data=json.dumps({"user_id_list": self._mention_open_ids}).encode("utf-8"),
                    headers={
                        "Content-Type": "application/json",
                        "Authorization": f"Bearer {token}",
                    },
                    method="PATCH",
                )
                try:
                    with urllib.request.urlopen(urgent_req, timeout=10) as urgent_resp:
                        urgent_result = json.loads(urgent_resp.read().decode("utf-8"))
                except urllib.error.HTTPError as e:
                    self._logger.warning(
                        f"加急失败(不影响消息发送): {self._format_http_error(e)}"
                    )
                else:
                    if not self._is_success_response(urgent_result):
                        self._logger.warning(f"加急失败(不影响消息发送): {self._response_message(urgent_result)}")
                    else:
                        # 加急成功也可能有无效 open_id（飞书仍返回 code:0），单独提示便于排查
                        invalid = urgent_result.get("data", {}).get("invalid_user_id_list") or []
                        if invalid:
                            self._logger.warning(f"加急部分 open_id 无效: {invalid}")
        except Exception as e:
            # 加急失败不影响主消息发送
            self._logger.warning(f"加急异常(不影响消息发送): {e}")


class ReliableNotifier:
    """为飞书通知增加本地持久化重试，避免短时断网造成永久漏报。"""

    MAX_PENDING = 100
    MAX_AGE_SECONDS = 7 * 86400

    def __init__(self, notifier: FeishuNotifier, outbox_file: str = NOTIFICATION_OUTBOX_FILE,
                 logger: Optional[logging.Logger] = None, fallback_file: str = "",
                 relay_notify=None):
        self._notifier = notifier
        self._outbox_file = outbox_file
        self._fallback_file = fallback_file or NOTIFICATION_FALLBACK_FILE
        self._logger = logger or logging.getLogger(__name__)
        self._relay_notify = relay_notify
        self._lock = threading.Lock()
        self._pending: Dict[str, dict] = {}
        self._load()

    @property
    def is_configured(self) -> bool:
        return self._notifier.is_configured

    @property
    def pending_count(self) -> int:
        with self._lock:
            return len(self._pending)

    def reset_dedup(self, key: str):
        self._notifier.reset_dedup(key)

    @staticmethod
    def _message_id(title: str, content: str, dedup_key: str) -> str:
        raw = "\0".join((title, content, dedup_key)).encode("utf-8", errors="replace")
        return hashlib.sha256(raw).hexdigest()

    def _load(self):
        fallback_loaded = False
        try:
            with open(self._outbox_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            now = time.time()
            items = data.get("pending", []) if isinstance(data, dict) else []
            for item in items:
                if not isinstance(item, dict) or not item.get("id"):
                    continue
                if now - float(item.get("created_at", now)) > self.MAX_AGE_SECONDS:
                    continue
                self._pending[item["id"]] = item
            if self._pending:
                self._logger.warning(f"恢复 {len(self._pending)} 条待重试飞书通知")
        except (FileNotFoundError, json.JSONDecodeError, IOError, TypeError, ValueError):
            self._pending = {}
        try:
            with open(self._fallback_file, "r", encoding="utf-8") as f:
                for line in f:
                    item = json.loads(line)
                    if isinstance(item, dict) and item.get("id"):
                        self._pending[item["id"]] = item
            if self._pending:
                self._logger.warning(f"从备用队列恢复 {len(self._pending)} 条飞书通知")
                fallback_loaded = True
        except (FileNotFoundError, json.JSONDecodeError, IOError, TypeError, ValueError):
            pass
        if self._coalesce_pending_locked() or fallback_loaded:
            self._persist_locked()

    def _coalesce_pending_locked(self) -> bool:
        """按非空 dedup_key 收拢重复待发项，保留最新一条。"""
        by_key: Dict[str, List[Tuple[str, dict]]] = {}
        for mid, item in list(self._pending.items()):
            dk = str(item.get("dedup_key") or "")
            if dk:
                by_key.setdefault(dk, []).append((mid, item))
        removed = False
        for entries in by_key.values():
            if len(entries) <= 1:
                continue
            entries.sort(key=lambda pair: float(pair[1].get("created_at", 0)))
            for mid, _ in entries[:-1]:
                self._pending.pop(mid, None)
                removed = True
        return removed

    def _has_pending_dedup_key(self, dedup_key: str) -> bool:
        if not dedup_key:
            return False
        with self._lock:
            return any(item.get("dedup_key") == dedup_key for item in self._pending.values())

    def cancel_pending(self, dedup_key: str) -> int:
        """撤销尚未发出的同 dedup_key 过期通知，返回移除条数。"""
        if not dedup_key:
            return 0
        with self._lock:
            stale_ids = [mid for mid, item in self._pending.items() if item.get("dedup_key") == dedup_key]
            if not stale_ids:
                return 0
            for mid in stale_ids:
                self._pending.pop(mid, None)
            self._persist_locked()
            return len(stale_ids)

    def _persist_locked(self) -> bool:
        payload = {
            "pending": sorted(self._pending.values(), key=lambda x: x.get("created_at", 0)),
            "updated_at": datetime.now().isoformat(),
        }
        ok = atomic_write_json(self._outbox_file, payload, self._logger)
        if ok:
            try:
                os.remove(self._fallback_file)
            except FileNotFoundError:
                pass
            except OSError as e:
                self._logger.warning(f"清理飞书备用队列失败: {e}")
        return ok

    def _append_fallback_locked(self, item: dict) -> bool:
        try:
            Path(self._fallback_file).parent.mkdir(parents=True, exist_ok=True)
            with open(self._fallback_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
            return True
        except OSError as e:
            self._logger.critical(f"飞书主队列和备用队列均写入失败: {e}")
            return False

    def _enqueue(self, title: str, content: str, dedup_key: str) -> bool:
        now = time.time()
        message_id = self._message_id(title, content, dedup_key)
        with self._lock:
            existing = self._pending.get(message_id)
            if existing:
                existing["next_attempt"] = min(float(existing.get("next_attempt", now)), now + 30)
            else:
                replaced_next = None
                if dedup_key:
                    same_key_ids = [
                        mid for mid, item in self._pending.items()
                        if item.get("dedup_key") == dedup_key
                    ]
                    for mid in same_key_ids:
                        prev = self._pending.pop(mid, None)
                        if prev is not None:
                            prev_next = float(prev.get("next_attempt", now + 30))
                            replaced_next = prev_next if replaced_next is None else min(replaced_next, prev_next)
                if len(self._pending) >= self.MAX_PENDING:
                    oldest = min(self._pending.values(), key=lambda x: x.get("created_at", 0))
                    self._pending.pop(oldest["id"], None)
                    self._logger.error("飞书待发队列已满，丢弃最旧的一条通知")
                next_attempt = min(replaced_next, now + 30) if replaced_next is not None else now + 30
                self._pending[message_id] = {
                    "id": message_id,
                    "title": title,
                    "content": content,
                    "dedup_key": dedup_key,
                    "created_at": now,
                    "attempts": 0,
                    "next_attempt": next_attempt,
                }
            persisted = self._persist_locked()
            if not persisted:
                persisted = self._append_fallback_locked(self._pending[message_id])
        self._logger.warning(f"飞书通知已进入待发队列（当前 {self.pending_count} 条）")
        return persisted

    def live_channels(self):
        channels = ["feishu"] if self.is_configured else []
        if self._relay_notify:
            channels.append("robin")
        return channels

    def deliver_live(self, item):
        if item["channel"] == "robin":
            kind = item.get("kind", "start")
            if kind == "end":
                return True  # Ordinary ends do not create a Robin wake-up.
            stamp = item.get("occurred_at")
            if not stamp:  # Start queued by an earlier version.
                stamp = datetime.fromtimestamp(float(item["event_id"].rsplit(":", 1)[1])).astimezone().isoformat()
            return deliver_live_event(item["title"], item["content"], item["event_id"],
                                      {"missed": "live_end", "recording_error": "recording_error"}.get(kind, "live_start"), stamp)
        return self._notifier.send_alert(item["title"], item["content"])

    def _remove(self, message_id: str):
        with self._lock:
            if self._pending.pop(message_id, None) is not None:
                self._persist_locked()

    def send_alert(self, title: str, content: str, dedup_key: str = "") -> bool:
        def publish_robin():
            if dedup_key.startswith("record_start_failed:"):
                self._relay_notify(title, content, "bilibili-live", event_type="recording_error")
            else:
                self._relay_notify(title, content, "bilibili-live")

        if not self.is_configured:
            if self._relay_notify:
                publish_robin()
            return self._notifier.send_alert(title, content, dedup_key)
        # 已成功发送过的去重消息不应被误判为失败后入队。
        if dedup_key and self._notifier._should_dedup(dedup_key):
            self._logger.debug(f"跳过重复通知: {dedup_key}")
            return False
        # Robin 是独立可靠通道，只在业务事件第一次进入时排队。飞书重试或同一
        # dedup_key 已在待发队列里时，不再重复生成 Robin 事件，避免跨分钟重复提醒。
        if dedup_key.startswith("target_probe_failed:"):
            # A changing failure count is still the same incident. Do not send
            # ahead of its backoff, or reset its attempt count on each poll.
            with self._lock:
                pending = next((p for p in self._pending.values() if p.get("dedup_key") == dedup_key), None)
                if pending is not None:
                    pending.update(title=title, content=content)
                    return self._persist_locked() or self._append_fallback_locked(pending)
        already_pending = self._has_pending_dedup_key(dedup_key)
        if self._relay_notify and not already_pending:
            publish_robin()
        message_id = self._message_id(title, content, dedup_key)
        if self._notifier.send_alert(title, content, dedup_key):
            self._remove(message_id)
            if dedup_key:
                self.cancel_pending(dedup_key)
            return True
        # True 表示消息已送达或已可靠写入待发队列；调用方可以安全推进业务状态。
        return self._enqueue(title, content, dedup_key)

    def retry_pending(self, max_items: int = 3) -> int:
        """重试到期通知，返回仍在队列中的条数。"""
        now = time.time()
        with self._lock:
            due = [dict(item) for item in self._pending.values()
                   if float(item.get("next_attempt", 0)) <= now]
        due.sort(key=lambda x: x.get("created_at", 0))
        for item in due[:max_items]:
            key = str(item.get("dedup_key") or "")
            retry_key = key if key.startswith("target_probe_failed:") else ""
            if self._notifier.send_alert(item["title"], item["content"], dedup_key=retry_key):
                self._remove(item["id"])
                self._logger.info("一条待发飞书通知重试成功")
                continue
            with self._lock:
                current = self._pending.get(item["id"])
                if not current:
                    continue
                attempts = int(current.get("attempts", 0)) + 1
                current["attempts"] = attempts
                current["next_attempt"] = now + min(3600, 30 * (2 ** min(attempts, 7)))
                self._persist_locked()
        return self.pending_count


class DryRunNotifier:
    """Notification surface used by --once; records intent without side effects."""

    def __init__(self, logger):
        self._logger = logger

    @property
    def is_configured(self):
        return True

    def send_alert(self, title: str, content: str, dedup_key: str = "") -> bool:
        self._logger.info(f"[dry-run] 跳过通知: {title}")
        return True

    def reset_dedup(self, key: str):
        return None

    def retry_pending(self, max_items: int = 3) -> int:
        return 0

    def cancel_pending(self, dedup_key: str) -> int:
        return 0


# ═══════════════════════════════════════════════
#  9. HTTP 客户端（优化版）
# ═══════════════════════════════════════════════

class SimpleHTTPClient:
    """优化：简化 User-Agent 配置，使用动态版本号；支持 Cookie 注入；退避重试加上限。"""
    COMMON_HEADERS = {
        "Referer": "https://live.bilibili.com/",
        "Origin": "https://live.bilibili.com",
        "Accept": "application/json",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Accept-Encoding": "identity",
        "Connection": "close",
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-site",
    }
    # 退避重试上限：0.5 * 2**attempt 不会超过这个秒数
    MAX_BACKOFF_SECONDS = 8.0

    @staticmethod
    def _generate_browser_profiles() -> List[Dict[str, str]]:
        """动态生成浏览器配置，减少硬编码"""
        profiles = []
        chrome_versions = [128, 129, 130, 131, 132, 133, 134]
        platforms = [
            ("Windows NT 10.0; Win64; x64", "Windows"),
            ("Macintosh; Intel Mac OS X 14_7", "macOS"),
            ("X11; Linux x86_64", "Linux"),
        ]

        for ver in chrome_versions:
            for platform_str, platform_name in platforms:
                profiles.append({
                    "User-Agent": f"Mozilla/5.0 ({platform_str}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{ver}.0.0.0 Safari/537.36",
                    "Sec-CH-UA": f'"Chromium";v="{ver}", "Google Chrome";v="{ver}", "Not=A?Brand";v="24"',
                    "Sec-CH-UA-Platform": f'"{platform_name}"',
                    "Sec-CH-UA-Mobile": "?0",
                })
                if ver == 134 and platform_name == "Windows":
                    profiles.append({
                        "User-Agent": f"Mozilla/5.0 ({platform_str}) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/{ver}.0.0.0 Safari/537.36 Edg/{ver}.0.0.0",
                        "Sec-CH-UA": f'"Chromium";v="{ver}", "Microsoft Edge";v="{ver}", "Not=A?Brand";v="24"',
                        "Sec-CH-UA-Platform": f'"{platform_name}"',
                        "Sec-CH-UA-Mobile": "?0",
                    })
        return profiles

    def __init__(self, timeout: int = 10, logger: Optional[logging.Logger] = None, cookie: str = ""):
        self._timeout = timeout
        self._logger = logger or logging.getLogger(__name__)
        self._browser_profiles = self._generate_browser_profiles()
        # B 站对无 Cookie 请求风控较严；传入 buvid3/SEEDATA/bili_jct 等可显著降低被拦截概率。
        self._cookie = cookie.strip()

    def _build_headers(self, cookie_override: Optional[str] = None) -> dict:
        headers = dict(self.COMMON_HEADERS)
        headers.update(random.choice(self._browser_profiles))
        cookie = cookie_override if cookie_override is not None else self._cookie
        if cookie:
            headers["Cookie"] = cookie
        return headers

    def get_json(self, url: str, params: Optional[dict] = None, retries: int = 2, timeout: Optional[int] = None, cookie: Optional[str] = None) -> dict:
        full_url = f"{url}?{urllib.parse.urlencode(params)}" if params else url
        actual_timeout = timeout if timeout is not None else self._timeout
        last_error = None

        for attempt in range(retries + 1):
            try:
                req = urllib.request.Request(full_url, headers=self._build_headers(cookie))
                with urllib.request.urlopen(req, timeout=actual_timeout) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError:
                raise
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, UnicodeDecodeError) as e:
                last_error = e
                if attempt < retries:
                    backoff = min(self.MAX_BACKOFF_SECONDS, 0.5 * (2 ** attempt))
                    time.sleep(backoff)

        raise urllib.error.URLError(f"所有重试均失败: {last_error}")


# ═══════════════════════════════════════════════
#  10. 直播检查器
# ═══════════════════════════════════════════════

class LiveChecker:
    # authoritative=True 的接口直接用于判断开播；
    # authoritative=False 的接口仅作为交叉验证 / 降级，不单独决定开播。
    API_ENDPOINTS = [
        {"name": "room_info_v2", "url": "https://api.live.bilibili.com/room/v1/Room/get_info", "params_key": "room_id", "authoritative": True},
        {"name": "room_init", "url": "https://api.live.bilibili.com/room/v1/Room/room_init", "params_key": "id", "authoritative": True},
        {"name": "room_play_info", "url": "https://api.live.bilibili.com/xlive/web-room/v2/index/getRoomPlayInfo", "params_key": "room_id", "authoritative": False},
    ]

    # -352 风控校验失败 / -509 请求过于频繁 / -799 请求过快，都是 B 站的主力限流码。
    # 漏掉它们的话，这些响应会落到 BAD_CODE 分支，既不累加 _rl_counter 也不触发冷却，
    # 脚本会继续全速轮询直到 IP 被封。
    RATE_LIMIT_CODES = {-412, -352, -509, -799}
    HTTP_RATE_LIMIT_CODES = {403, 412, 429}
    COOLDOWN_SECONDS = 300
    ALL_RL_TRIGGER_THRESHOLD = 3
    FALLBACK_TIMEOUT = 5

    def __init__(self, client: SimpleHTTPClient, cooldown_mgr: CooldownManager,
                 logger: Optional[logging.Logger] = None, counter_file: Optional[str] = None,
                 stream_cookie: str = ""):
        self._client = client
        self._cooldown = cooldown_mgr
        self._logger = logger or logging.getLogger(__name__)
        self._counter_file = counter_file or RATE_LIMIT_COUNTER_FILE
        self._rl_counter = self._load_counter()
        self._rl_success_streak = 0
        # 登录态 cookie：仅用于 extract_stream_url 取原画流地址，不用于 check() 的高频轮询，
        # 避免账号被风控。check() 走匿名请求（self._client 不带 cookie）。
        self._stream_cookie = (stream_cookie or "").strip()
        # check() 可能被多线程并行调用（多房间并行轮询），_rl_counter 是共享可变状态，加锁保护。
        self._rl_lock = threading.Lock()
        # 主播名只在事件通知时查询一次，之后复用；不会增加每轮状态检查的请求量。
        self._streamer_names: Dict[int, str] = {}

    def _load_counter(self) -> int:
        try:
            if os.path.exists(self._counter_file):
                with open(self._counter_file, "r", encoding="utf-8") as f:
                    return json.load(f).get("count", 0)
        except (json.JSONDecodeError, IOError):
            pass
        return 0

    def _save_counter(self, count: int):
        atomic_write_json(self._counter_file, {"count": count, "updated_at": datetime.now().isoformat()}, self._logger)

    def _call_single_api(self, endpoint: dict, room_id: int) -> APIResult:
        name = endpoint["name"]
        params = {endpoint["params_key"]: room_id}
        if name == "room_play_info":
            params.update({"protocol": "0,1", "format": "0,1,2", "codec": "0,1", "qn": 10000, "platform": "web", "ptype": 8})

        is_primary = endpoint is self.API_ENDPOINTS[0]
        timeout = self._client._timeout if is_primary else self.FALLBACK_TIMEOUT

        try:
            data = self._client.get_json(endpoint["url"], params=params, timeout=timeout)
        except urllib.error.HTTPError as e:
            # HTTPError = 服务器有响应（即使 4xx/5xx），属于"接口层"问题，不算网络断
            code = e.code
            try:
                e.close()
            except Exception:
                pass
            if code in self.HTTP_RATE_LIMIT_CODES:
                return APIResult(api_name=name, outcome=APIOutcome.RATE_LIMITED, code=code, message=f"HTTP层风控: {code}")
            return APIResult(api_name=name, outcome=APIOutcome.REQUEST_ERROR, code=code, message=f"HTTP {code}")
        except (urllib.error.URLError, TimeoutError, ConnectionError, socket.timeout, OSError) as e:
            # 网络层故障：DNS 解析失败、连接被拒、连接超时、socket 错误等
            return APIResult(api_name=name, outcome=APIOutcome.NETWORK_ERROR, message=f"网络错误: {e}")
        except Exception as e:
            return APIResult(api_name=name, outcome=APIOutcome.REQUEST_ERROR, message=str(e))

        code = data.get("code")
        if code in self.RATE_LIMIT_CODES:
            return APIResult(api_name=name, outcome=APIOutcome.RATE_LIMITED, code=code, message="业务层风控", raw_data=data)
        if code != 0:
            return APIResult(api_name=name, outcome=APIOutcome.BAD_CODE, code=code, message="异常响应", raw_data=data)

        inner_data = data.get("data")
        if not isinstance(inner_data, dict):
            return APIResult(api_name=name, outcome=APIOutcome.EMPTY_DATA, code=code, message="缺少房间对象")

        live_status = None
        is_live = False
        state_value = str(inner_data.get("live_status"))
        if state_value in ("0", "1", "2"):
            live_status = int(state_value)
            is_live = (live_status == 1)
        elif name == "room_play_info" and self._has_playurl(inner_data):
            is_live = True
        else:
            return APIResult(api_name=name, outcome=APIOutcome.EMPTY_DATA, code=code,
                             message="未取得明确直播状态")

        started_at = str(inner_data.get("live_time") or "")
        platform_started_at = (int(started_at) if live_status == 1 and len(started_at) == 10
                               and started_at.isascii() and started_at.isdigit() else None)
        if platform_started_at is not None and not (1_500_000_000 <= platform_started_at <= time.time() + 5):
            platform_started_at = None
        status = LiveStatus(
            is_live=is_live, live_status=live_status, room_id=inner_data.get("room_id"),
            title=inner_data.get("title", ""), area_name=inner_data.get("area_name", ""), online=inner_data.get("online", 0),
            uid=inner_data.get("uid"), streamer_name=str(inner_data.get("uname", "") or "").strip(),
            platform_started_at=platform_started_at,
            cover_url=first_image_url(
                inner_data.get("user_cover") or inner_data.get("cover") or inner_data.get("keyframe")
            ),
        )
        return APIResult(api_name=name, outcome=APIOutcome.SUCCESS, status=status, raw_data=data)

    def resolve_streamer_name(self, room_id: int, status: Optional[LiveStatus] = None) -> str:
        """按需解析主播名并做进程内缓存；失败时静默降级为房间号。"""
        direct_name = (status.streamer_name if status else "") or ""
        direct_name = direct_name.strip()
        if direct_name:
            self._streamer_names[room_id] = direct_name
            return direct_name
        cached = self._streamer_names.get(room_id, "")
        if cached:
            return cached
        uid = status.uid if status else None
        if not uid:
            return ""
        try:
            payload = self._client.get_json(
                "https://api.live.bilibili.com/live_user/v1/Master/info",
                params={"uid": uid}, timeout=self.FALLBACK_TIMEOUT, retries=1,
            )
            if payload.get("code") != 0:
                return ""
            name = str(((payload.get("data") or {}).get("info") or {}).get("uname") or "").strip()
            if name:
                self._streamer_names[room_id] = name
                if status is not None:
                    status.streamer_name = name
            return name
        except Exception as e:
            self._logger.debug(f"[{room_id}] 获取主播名失败，通知将回退到房间号: {e}")
            return ""

    @staticmethod
    def _stream_url_value(item) -> Optional[str]:
        if isinstance(item, str):
            return item or None
        if isinstance(item, dict):
            url = item.get("url")
            return url if isinstance(url, str) and url else None
        return None

    @classmethod
    def _codec_stream_urls(cls, codec: dict) -> List[str]:
        """兼容 B站新旧 getRoomPlayInfo 流地址结构并返回完整 URL。

        旧结构直接在 ``url_list`` 放完整 URL；当前结构把地址拆成
        ``url_info[].host + base_url + url_info[].extra``。两种结构可能在灰度期
        同时出现，因此不能只支持其中一种。
        """
        if not isinstance(codec, dict):
            return []
        urls: List[str] = []
        for item in codec.get("url_list") or []:
            value = cls._stream_url_value(item)
            if value and value not in urls:
                urls.append(value)

        base_url = codec.get("base_url")
        if not isinstance(base_url, str) or not base_url:
            return urls
        for info in codec.get("url_info") or []:
            if not isinstance(info, dict):
                continue
            host = info.get("host")
            extra = info.get("extra") or ""
            if not isinstance(extra, str):
                extra = str(extra)
            if base_url.startswith(("http://", "https://")):
                value = base_url + extra
            elif isinstance(host, str) and host:
                value = host.rstrip("/") + "/" + base_url.lstrip("/") + extra
            else:
                continue
            if value not in urls:
                urls.append(value)
        return urls

    @classmethod
    def _has_playurl(cls, data: dict) -> bool:
        """getRoomPlayInfo 的 data 里若存在可用流地址，则认为正在开播。"""
        playurl = data.get("playurl_info")
        if not isinstance(playurl, dict):
            return False
        # 结构: playurl_info.playurl.stream [...].format [...].codec [...].url_list [...]
        streams = playurl.get("playurl")
        if not isinstance(streams, dict):
            return False
        stream_list = streams.get("stream")
        if not isinstance(stream_list, list):
            return False
        for stream in stream_list:
            for fmt in stream.get("format", []) or []:
                for codec in fmt.get("codec", []) or []:
                    if cls._codec_stream_urls(codec):
                        return True
        return False

    @classmethod
    def _first_stream_url(cls, data: dict, *, prefer_history: bool = False) -> Optional[str]:
        """从 getRoomPlayInfo 的 data 里取第一个可用流地址（flv/hls）。

        与 _has_playurl 同源遍历，命中即返回该 URL，供回放录制拉流用。
        结构: playurl_info.playurl.stream [...].format [...].codec [...].url_list [...]
        优先 flv（format 0/2 系），HLS 兜底；都取不到返回 None。
        """
        playurl = data.get("playurl_info")
        if not isinstance(playurl, dict):
            return None
        streams = playurl.get("playurl")
        if not isinstance(streams, dict):
            return None
        stream_list = streams.get("stream")
        if not isinstance(stream_list, list):
            return None
        formats = [fmt for stream in stream_list for fmt in (stream.get("format", []) or [])]
        formats.sort(key=lambda fmt: 0 if str(fmt.get("format_name", "")).lower() == "flv" else 1)
        candidates = []
        for fmt in formats:
            for codec in fmt.get("codec", []) or []:
                urls = cls._codec_stream_urls(codec)
                if urls:
                    if not prefer_history:
                        return urls[0]
                    candidates.append((urls[0], codec))
        if not candidates:
            return None
        primary, codec = candidates[0]
        quality = codec.get("current_qn")
        if media_protocol(primary) == "flv" and codec.get("codec_name") == "avc" and quality:
            for url, alternate in candidates[1:]:
                if (media_protocol(url) == "hls" and alternate.get("codec_name") == "avc"
                        and alternate.get("current_qn") == quality):
                    return url
        return primary

    def extract_stream_url(self, room_id: int, *, prefer_history: bool = False, on_normal_url=None) -> Optional[str]:
        """单独调一次 getRoomPlayInfo 取直播流地址（供回放录制 ffmpeg 拉流）。

        与 check() 解耦：录制只在开播时调一次，不复用 check 的多接口交叉验证，
        避免拖慢主监控循环。取不到（未开播/风控/网络异常）返回 None，调用方降级。
        冷却中直接返回 None（不重复打风控接口）。
        """
        is_cooling, _ = self._cooldown.is_cooling_down()
        if is_cooling:
            now = time.monotonic()
            with self._rl_lock:
                attempts = getattr(self, "_stream_probes", {})
                if now < attempts.get(room_id, 0):
                    return None
                attempts[room_id] = now + getattr(self, "recovery_probe_seconds", 60)
                self._stream_probes = attempts
        # check() 只轮询 authoritative 接口，room_play_info 现在仅在这里用到。
        # 按名字取而不是按下标，避免以后调整 API_ENDPOINTS 顺序时静默取错接口。
        ep = next(e for e in self.API_ENDPOINTS if e["name"] == "room_play_info")
        params = {ep["params_key"]: room_id,
                  "protocol": "0,1", "format": "0,1,2", "codec": "0,1",
                  "qn": 10000, "platform": "web", "ptype": 8}
        try:
            data = self._client.get_json(ep["url"], params=params,
                                        timeout=self._client._timeout, retries=1,
                                        cookie=((self._cookie_provider() if getattr(self, '_cookie_provider', None)
                                                 else self._stream_cookie) or None))
        except Exception as e:
            self._logger.debug(f"[{room_id}] 取流地址失败: {e}")
            return None
        if data.get("code") != 0:
            self._logger.warning(
                f"[{room_id}] 录制取流接口返回异常 code={data.get('code')}，本轮无法启动录制"
            )
            return None
        stream_data = data.get("data") or {}
        if on_normal_url:
            on_normal_url(self._first_stream_url(stream_data))
        stream_url = (self._first_stream_url(stream_data, prefer_history=True) if prefer_history
                      else self._first_stream_url(stream_data))
        if not stream_url:
            self._logger.warning(f"[{room_id}] 录制取流响应不含可用媒体地址，本轮无法启动录制")
        return stream_url

    def check(self, room_id: int) -> Tuple[CheckResult, Optional[LiveStatus]]:
        probe = None
        is_cooling, remaining = self._cooldown.is_cooling_down()
        if is_cooling:
            if self._cooldown.allow_probe(getattr(self, "recovery_probe_seconds", 60)):
                probe = self._call_single_api(self.API_ENDPOINTS[0], room_id)
                if probe.outcome == APIOutcome.SUCCESS:
                    self._cooldown.clear_cooldown()
                else:
                    return CheckResult.RATE_LIMITED, None
            else:
                self._logger.info(f"[{room_id}] 全局冷却中，剩余 {remaining:.0f}s")
                return CheckResult.RATE_LIMITED, None

        results: List[APIResult] = []
        all_rate_limited = True
        has_error = False
        has_no_data = False
        net_error_count = 0

        # 每轮只打权威接口做交叉验证。room_play_info 是最重的一个
        # (getRoomPlayInfo?qn=10000)，而下面选结果时只认权威接口，它几乎从不被采用——
        # 每轮都打等于白送风控额度。取流地址由 extract_stream_url 单独调用它。
        poll_endpoints = [e for e in self.API_ENDPOINTS if e["authoritative"]]

        for endpoint in poll_endpoints:
            if probe is not None and endpoint is self.API_ENDPOINTS[0]:
                result = probe
            else:
                result = self._call_single_api(endpoint, room_id)
            results.append(result)

            if result.outcome == APIOutcome.RATE_LIMITED:
                self._logger.warning(f"[{room_id}] {result.api_name} 风控: {result.message}")
                continue

            all_rate_limited = False
            if result.outcome == APIOutcome.NETWORK_ERROR:
                net_error_count += 1
                self._logger.warning(f"[{room_id}] {result.api_name} 网络错误: {result.message}")
            elif result.outcome == APIOutcome.EMPTY_DATA:
                has_no_data = True
                self._logger.warning(f"[{room_id}] {result.api_name} 返回空数据")
            elif result.outcome != APIOutcome.SUCCESS:
                has_error = True
                self._logger.error(f"[{room_id}] {result.api_name} 错误: {result.message}")

        # 全部风控 → 走冷却流程
        if all_rate_limited:
            with self._rl_lock:
                self._rl_success_streak = 0
                self._rl_counter += 1
                room_counts = getattr(self, "_room_rl_counts", {})
                room_counts[room_id] = room_counts.get(room_id, 0) + 1
                self._room_rl_counts = room_counts
                self._save_counter(self._rl_counter)
                if room_counts[room_id] >= self.ALL_RL_TRIGGER_THRESHOLD:
                    self._cooldown.trigger_cooldown(getattr(self, "cooldown_seconds", self.COOLDOWN_SECONDS), "权威接口连续风控")
                    room_counts[room_id] = 0
                    self._rl_counter = 0
                    self._save_counter(0)
            return CheckResult.RATE_LIMITED, None

        # 所有接口都是网络错误 → 判定本房间网络不通（区别于"接口本身 5xx"）
        if net_error_count == len(poll_endpoints):
            return CheckResult.NETWORK_DOWN, None

        # 取权威接口的成功结果；没有则降级用任意成功结果
        authoritative = [r for r in results if r.outcome == APIOutcome.SUCCESS and r.status and self._is_authoritative(r)]
        any_success = [r for r in results if r.outcome == APIOutcome.SUCCESS]

        if not any_success:
            # 没有一个成功，但有非风控错误 → ERROR/NO_DATA
            if has_no_data:
                return CheckResult.NO_DATA, None
            return CheckResult.ERROR, None

        picked = authoritative[0] if authoritative else any_success[0]
        status = picked.status
        if len(authoritative) > 1 and any(r.status.live_status != status.live_status for r in authoritative[1:]):
            # 不静默取第一个；用按需播放接口裁决是否有真实直播流。
            confirm = self._call_single_api(self.API_ENDPOINTS[2], room_id)
            agreed = []
            if confirm.status and confirm.status.live_status is not None:
                agreed = [r for r in authoritative if r.status.live_status == confirm.status.live_status]
            elif confirm.status and confirm.status.is_live and all(r.status.live_status != 2 for r in authoritative):
                # A playable stream alone cannot distinguish a replay from a live broadcast.
                agreed = [r for r in authoritative if r.status.is_live]
            if confirm.outcome != APIOutcome.SUCCESS or not agreed:
                self._logger.warning(f"[{room_id}] 权威接口状态冲突，本轮保留旧状态等待复核")
                return CheckResult.NO_DATA, None
            status = agreed[0].status
        if status and status.is_live and status.platform_started_at is None:
            status.observed_platform_started_at = next(
                (r.status.platform_started_at for r in authoritative
                 if r.status.is_live and status.room_id and str(r.status.room_id) == str(status.room_id)
                 and r.status.platform_started_at is not None), None)

        # 间歇性风控（成功/风控交替）下，单次成功就清零会让计数永远攒不到
        # ALL_RL_TRIGGER_THRESHOLD，冷却机制形同虚设。要求连续两轮成功才清零。
        with self._rl_lock:
            if hasattr(self, "_room_rl_counts"):
                self._room_rl_counts[room_id] = 0
            self._rl_success_streak += 1
            if self._rl_success_streak >= 2 and self._rl_counter:
                self._rl_counter = 0
                self._save_counter(0)

        if status and status.live_status == 2:
            return CheckResult.ROUND, status
        return (CheckResult.LIVE if status and status.is_live else CheckResult.NOT_LIVE), status

    @staticmethod
    def _is_authoritative(result: APIResult) -> bool:
        """判断该结果来自 authoritative 接口（room_info_v2 / room_init）。"""
        return result.api_name in ("room_info_v2", "room_init")


# ═══════════════════════════════════════════════
#  11. 直播监控器主类
# ═══════════════════════════════════════════════

class LiveMonitor:
    def __init__(self, room_ids: List[int], interval: int = 60, notify_on_start: bool = True,
                 app_id: str = "", app_secret: str = "", webhook_url: str = "", webhook_secret: str = "", chat_id: str = "",
                 mention_open_ids: Optional[List[str]] = None,
                 auto_open: bool = False, auto_open_delay: int = DEFAULT_AUTO_OPEN_DELAY, no_auto_open_rooms: Optional[List[int]] = None,
                 cookie: str = "",
                 notify_title_change: bool = True,
                 local_notify: bool = True,
                 weekly_summary: bool = True,
                 summary_weekday: int = DEFAULT_SUMMARY_WEEKDAY,
                 summary_hour: int = DEFAULT_SUMMARY_HOUR,
                 monthly_summary: bool = True,
                 yearly_summary: bool = True,
                 gap_reminder: bool = True,
                 gap_days: int = DEFAULT_GAP_DAYS,
                 danmaku_enabled: bool = False,
                 danmaku_keywords: Optional[List[str]] = None,
                 keyword_alert: bool = True,
                 big_gift_threshold: int = DEFAULT_BIG_GIFT_THRESHOLD,
                 danmaku_raw_log: bool = False,
                 state_file: str = "", heartbeat_file: str = "",
                 healthchecks_ping_url: str = "",
                 watch_uid: int = 0,
                 replay_enabled: bool = False,
                 replay_buffer_minutes: int = DEFAULT_REPLAY_BUFFER_MINUTES,
                 replay_clip_dir: str = DEFAULT_REPLAY_CLIP_DIR,
                 replay_clip_retention_days: int = DEFAULT_REPLAY_CLIP_RETENTION_DAYS,
                 record_rooms: Optional[List[int]] = None,
                 record_dir: str = DEFAULT_RECORD_DIR,
                 sc_trigger_clip: bool = True,
                 sc_trigger_cooldown: int = DEFAULT_SC_TRIGGER_COOLDOWN,
                 danmu_burst_clip: bool = True,
                 danmu_burst_threshold: int = DEFAULT_DANMU_BURST_THRESHOLD,
                 danmu_burst_cooldown: int = DEFAULT_DANMU_BURST_COOLDOWN,
                 ntfy_enabled: bool = False, ntfy_topic: str = "",
                 ntfy_server: str = DEFAULT_NTFY_SERVER, ntfy_cooldown: int = DEFAULT_PHONE_COOLDOWN,
                 phone_enabled: bool = False, twilio_account_sid: str = "", twilio_auth_token: str = "",
                 twilio_from_number: str = "", phone_to_number: str = "", phone_twiml_url: str = "",
                 phone_cooldown: int = DEFAULT_PHONE_COOLDOWN,
                 recovery_probe_seconds: int = 60, rate_limit_cooldown_seconds: int = 300,
                 round_resume_seconds: int = 300, hls_history_rooms=None, event_observer_room: int = 0,
                 event_hint_recheck: bool = True):
        valid = [r for r in room_ids if r and r > 0]
        self.room_ids: List[int] = valid
        self.interval = interval
        self.recovery_probe_seconds = max(30, min(120, recovery_probe_seconds))
        self.rate_limit_cooldown_seconds = max(30, min(900, rate_limit_cooldown_seconds))
        self.round_resume_seconds = max(0, round_resume_seconds)
        self._hls_history_rooms = hls_history_rooms or {}
        self._event_observer_room = event_observer_room
        self._event_hint_recheck = event_hint_recheck
        self._live_hint = threading.Event()
        self._hint_future = None
        self._hint_after = 0.0
        self._capture_trace = None
        self._observer = None
        self._confirmed_offline_at = {}
        self.notify_on_start = notify_on_start
        self.notify_title_change = notify_title_change
        self._cookie = cookie.strip()
        self._running = False
        self._logger = self._setup_logging()
        # 结构化会话记录 + 周/月/年总结
        self._recorder = SessionRecorder(SESSIONS_FILE, self._logger)
        self.weekly_summary = weekly_summary
        self.summary_weekday = summary_weekday
        self.summary_hour = summary_hour
        self.monthly_summary = monthly_summary
        self.yearly_summary = yearly_summary
        self.gap_reminder = gap_reminder
        self.gap_days = gap_days
        self._summarizer = WeeklySummary(self._recorder, self._logger)
        self._monthly = PeriodSummary(self._recorder, "month", self._logger)
        self._yearly = PeriodSummary(self._recorder, "year", self._logger)
        # 各类总结上次成功处理的周期标签；旧日期标记加载时自动迁移。
        self._last_summary_dates: Dict[str, Optional[str]] = {
            "weekly": None, "monthly": None, "yearly": None,
        }
        feishu = FeishuNotifier(
            logger=self._logger, app_id=app_id, app_secret=app_secret,
            webhook_url=webhook_url, webhook_secret=webhook_secret, chat_id=chat_id,
            mention_open_ids=mention_open_ids,
        )
        self._notifier = ReliableNotifier(
            feishu,
            NOTIFICATION_OUTBOX_FILE,
            self._logger,
            relay_notify=notify_robin_async,
        )
        # 本地通知：网络断开/飞书发不出去时，在电脑本地弹窗提醒，不依赖网络
        self._local = LocalNotifier(logger=self._logger, enabled=local_notify)
        self._auto_open = AutoOpenManager(auto_open, auto_open_delay, self._logger)
        self._no_auto_open_rooms = set(no_auto_open_rooms or [])
        # 弹幕统计/关键词报警/打赏统计。http_client 在 _run_loop 创建后注入（懒绑定）。
        self.danmaku_enabled = danmaku_enabled
        self._danmaku_keywords = danmaku_keywords or []
        self._keyword_alert = keyword_alert
        self._big_gift_threshold = big_gift_threshold
        self._danmaku_raw_log = danmaku_raw_log
        self._danmaku: Optional[DanmakuManager] = None
        # 盯人：单独统计某个 uid（你本人）的发言/礼物，下播与周月报里单独汇总。
        # 匿名连接时 uid 被屏蔽为 0 无法匹配，故需登录态 Cookie 才能生效。
        self._watch_uid = int(watch_uid or 0)
        # 回放录制（环形缓冲 + 条件触发切片）。ReplayRecorder/BurstDetector 在
        # _run_loop 里懒初始化（需要 checker 取流地址）。此处只存配置。
        self._replay_enabled = replay_enabled
        self._replay_buffer_minutes = replay_buffer_minutes
        self._replay_clip_dir = replay_clip_dir
        self._replay_clip_retention_days = max(1, int(replay_clip_retention_days))
        # 整场录制（逐房间开关：仅录 record_rooms 内的房间）。FullRecorder 在 _run_loop 懒初始化。
        self._record_rooms = set(record_rooms or [])
        self._record_dir = record_dir or DEFAULT_RECORD_DIR
        self._full_recorder: Optional[FullRecorder] = None
        # 每场直播录制启动失败只提醒一次；成功启动或下播后清除。
        self._record_start_failure_alerted: set = set()
        self._confirmed_capture_rooms = set()
        self._capture_retry = {}  # room -> (consecutive starts, earliest monotonic retry)
        self._next_disk_sample = 0.0
        self._space_alerts = set()
        self._sc_trigger_clip = sc_trigger_clip
        self._sc_trigger_cooldown = sc_trigger_cooldown
        self._danmu_burst_clip = danmu_burst_clip
        self._danmu_burst_threshold = danmu_burst_threshold
        self._danmu_burst_cooldown = danmu_burst_cooldown
        self._replay: Optional[ReplayRecorder] = None
        self._burst: Optional[BurstDetector] = None
        # 叫醒通道：B 手机响铃(ntfy) + D 真电话(Twilio)。开播时触发，带冷却防刷屏。
        # 软依赖：未配置/失败只 debug 日志，不影响主监控（同 LocalNotifier 哲学）。
        self._ntfy = NtfyNotifier(
            enabled=ntfy_enabled, topic=ntfy_topic, server=ntfy_server,
            cooldown=ntfy_cooldown, logger=self._logger,
        )
        self._phone = PhoneNotifier(
            enabled=phone_enabled, account_sid=twilio_account_sid, auth_token=twilio_auth_token,
            from_number=twilio_from_number, to_number=phone_to_number,
            twiml_url=phone_twiml_url, cooldown=phone_cooldown, logger=self._logger,
        )
        if self._ntfy.is_configured:
            self._logger.info("ntfy 响铃通知已启用")
        if self._phone.is_configured:
            self._logger.info("Twilio 电话通知已启用")
        self._cooldown: Optional[CooldownManager] = None
        self._checker: Optional[LiveChecker] = None
        self._last_check_time: float = 0
        # 上一轮实际计划的睡眠秒数；网络静默期为 interval*6，休眠检测必须以它为基准。
        self._last_expected_sleep: float = float(interval)
        self._state_file = state_file or STATE_FILE
        self._heartbeat_file = heartbeat_file or HEARTBEAT_FILE
        # 外部心跳服务 ping URL（Healthchecks.io 等）。为空则 _send_hc_ping 为 no-op。
        # 软依赖：未配置/网络不通/对端异常都只 debug 日志，绝不影响主监控流程。
        self._hc_ping_url = (healthchecks_ping_url or "").strip()
        # 每房间独立状态
        self._rooms: Dict[int, RoomState] = {rid: RoomState(room_id=rid) for rid in self.room_ids}
        # 全局网络状态（跨所有房间共享，因为网线拔了所有房间一起断）
        self._net_down_count: int = 0      # 连续"全断"轮数
        self._net_is_down: bool = False    # 当前是否处于网络断开静默期
        self._net_down_since: Optional[float] = None  # 进入断开状态的 epoch 时间
        self._startup_auto_open_pending: bool = True  # 启动后首次检查时触发 auto_open
        # 房间检查线程池：在 _run_loop 里懒初始化一次并复用，避免每轮创建/销毁的开销。
        self._check_pool: Optional[concurrent.futures.ThreadPoolExecutor] = None
        self._capture_pool = None
        self._capture_starts = {}
        self._capture_cancel = {}
        self._live_alerts = None
        self._live_observations = {}
        self._state_write_failures = 0
        self._load_state()

    @staticmethod
    def _setup_logging() -> logging.Logger:
        logger = logging.getLogger("LiveMonitor")
        if logger.handlers:
            return logger
        logger.setLevel(logging.DEBUG)  # 总开关设最低，由各 handler 各自过滤
        fmt = logging.Formatter("[%(asctime)s] %(levelname)-7s | %(message)s", datefmt="%Y-%m-%d %H:%M:%S")

        # stdout：INFO 及以上
        sh = logging.StreamHandler(sys.stdout)
        sh.setLevel(logging.INFO)
        sh.setFormatter(fmt)
        logger.addHandler(sh)

        # 文件：保留 INFO 及以上，pythonw 无控制台时仍有完整运行轨迹。
        try:
            fh = logging.handlers.RotatingFileHandler(LOG_FILE, encoding="utf-8", maxBytes=5 * 1024 * 1024, backupCount=3)
            fh.setLevel(logging.INFO)
            fh.setFormatter(fmt)
            logger.addHandler(fh)
        except IOError:
            pass

        # 业务事件文件：只收被标记 event=True 的记录（开播/下播/重开/轮播/自动打开等）。
        # 业务事件同时保留独立文件，便于长期回溯直播历史。
        try:
            efh = logging.handlers.RotatingFileHandler(EVENTS_LOG_FILE, encoding="utf-8", maxBytes=2 * 1024 * 1024, backupCount=5)
            efh.setLevel(logging.INFO)
            efh.setFormatter(fmt)
            efh.addFilter(lambda record: getattr(record, "event", False))
            logger.addHandler(efh)
        except IOError:
            pass
        return logger

    def _log_event(self, message: str):
        """记录一条业务事件：同时进 stdout 和 events.log（通过 event=True 标记）。"""
        self._logger.info(message, extra={"event": True})

    def _load_state(self):
        """从 state.json 恢复每房间状态。文件结构: {"rooms": {room_id: {...}}}"""
        try:
            if not os.path.exists(self._state_file):
                return
            with open(self._state_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            # 兼容 v16 旧字段 last_summary_date（仅周报）→ 迁移到新 dict 的 weekly 键
            sd = data.get("last_summary_dates")
            if isinstance(sd, dict):
                for k in self._last_summary_dates:
                    self._last_summary_dates[k] = self._normalize_summary_marker(k, sd.get(k))
            elif data.get("last_summary_date"):
                self._last_summary_dates["weekly"] = self._normalize_summary_marker(
                    "weekly", data.get("last_summary_date")
                )
            rooms_data = data.get("rooms", {})
            for rid, state_dict in rooms_data.items():
                rid_int = int(rid)
                if rid_int not in self._rooms:
                    continue
                self._rooms[rid_int] = RoomState.from_dict(rid_int, state_dict)
                rs = self._rooms[rid_int]
                if rs.last_live_state is not None:
                    self._logger.info(
                        f"[{rid_int}] 恢复上次状态: 直播={'中' if rs.last_live_state else '未开播'}"
                    )
        except (json.JSONDecodeError, IOError, ValueError) as e:
            self._logger.warning(f"加载状态文件失败，将以全新状态启动: {e}")
        # 断更提醒基准回填：state 里没有 last_live_ts 的房间，从历史会话取最近一场下播时间。
        # 避免重启后基准丢失导致刚启动就误判"已断更很久"或永远不提醒。
        for rid, rs in self._rooms.items():
            if rs.last_live_ts is None:
                last_end = self._recorder.last_end_for_room(rid)
                if last_end:
                    rs.last_live_ts = last_end
                elif rs.last_stop_time:
                    rs.last_live_ts = rs.last_stop_time
                    self._logger.info(
                        f"[{rid}] 断更基准从 last_stop_time 回填"
                    )

    def _save_state(self) -> bool:
        data = {
            "rooms": {str(rid): rs.to_dict() for rid, rs in self._rooms.items()},
            "last_summary_dates": self._last_summary_dates,
            "saved_at": datetime.now().isoformat(),
        }
        ok = atomic_write_json(self._state_file, data, self._logger)
        if ok:
            self._state_write_failures = 0
            return True
        self._state_write_failures += 1
        if self._state_write_failures == 3:
            self._local.notify(
                "⚠️ 监控状态无法保存",
                f"连续 3 次写入失败：{self._state_file}\n请检查磁盘空间和目录权限。",
                dedup_key="local_state_write_failed",
                critical=True,
            )
        return False

    def _write_heartbeat(self, status: str, room_id: Optional[int] = None,
                         room_states: Optional[Dict[str, Dict[str, Any]]] = None) -> bool:
        try:
            if getattr(self, "_media_probe", None):
                busy = bool(self._confirmed_capture_rooms or
                            (self._full_recorder and self._full_recorder._package_running) or
                            any(self._capture_pending(r) or (self._full_recorder and self._full_recorder.is_running(r))
                                or (self._replay and self._replay.is_running(r)) for r in self._rooms))
                self._media_tools = self._media_probe.snapshot(busy=busy)
            payload = {
                # Epoch avoids timezone ambiguity in watchdog health checks.
                "last_check_ts": time.time(),
                "last_check": datetime.now().astimezone().isoformat(),
                "pid": os.getpid(),
                "status": status,
                "room_id": room_id,
                "rooms": list(self._rooms.keys()),
                "packaging": bool(self._full_recorder and self._full_recorder._package_running),
                "media_tools": getattr(self, "_media_tools", {}),
                "recording_disk": (dict(self._full_recorder._disk_snapshot)
                                   if isinstance(self._full_recorder, FullRecorder) else None),
                # Multi-room consumers must not infer every room's state from
                # the legacy aggregate status. Keep those fields above for
                # older watchdogs, and expose the complete snapshot here.
                "room_states": (
                    room_states
                    if room_states is not None
                    else ({
                        str(room_id): {
                            "status": status,
                            "active": status == CheckResult.LIVE.name,
                        }
                    } if room_id is not None else {})
                ),
            }
            if atomic_write_json(self._heartbeat_file, payload, self._logger):
                self._published_heartbeat = payload
                return True
            return False
        except Exception as e:
            self._logger.error(f"写入心跳失败 {self._heartbeat_file}: {e}")
            return False

    def _capture_flags(self, room_id: int) -> dict:
        recorder = self._full_recorder
        if isinstance(recorder, FullRecorder):
            writing, waiting = recorder.capture_flags(room_id)
        else:
            writing, waiting = bool(recorder and recorder.is_running(room_id)), False
        return dict(recording=bool(writing or (self._replay and self._replay.is_running(room_id))),
                    capture_start_pending=waiting or self._capture_pending(room_id))

    def _refresh_capture_flags(self):
        """Update transitions between polls without making an old room probe look fresh."""
        snapshot = getattr(self, "_published_heartbeat", None)
        if not snapshot or not isinstance(self._full_recorder, FullRecorder):
            return
        states = snapshot["room_states"].copy()
        for rid in self._record_rooms:
            key = str(rid)
            if key in states:
                states[key] = dict(states[key], **self._capture_flags(rid))
        next_value = dict(snapshot, room_states=states, packaging=bool(self._full_recorder._package_running))
        if next_value != snapshot and atomic_write_json(self._heartbeat_file, next_value, self._logger):
            self._published_heartbeat = next_value

    def _write_heartbeat_snapshot(
            self,
            results: Dict[int, Tuple[CheckResult, Optional[LiveStatus]]]) -> bool:
        """Publish one coherent heartbeat after every monitored room was checked."""
        checked_at = time.time()
        room_states: Dict[str, Dict[str, Any]] = {}
        for rid in self.room_ids:
            result = results.get(rid, (None, None))[0]
            status = result.name if isinstance(result, CheckResult) else "UNKNOWN"
            room_states[str(rid)] = {
                "status": status,
                "active": result == CheckResult.LIVE,
                "live_event_id": self._capture_event(self._rooms[rid]) if result == CheckResult.LIVE else "",
                **self._capture_flags(rid),
                "consecutive_failures": self._rooms[rid].probe_failure_streak,
                "checked_at_ts": checked_at,
            }

        # Preserve the old aggregate fields for compatibility. A live room has
        # priority so an older single-room reader still does not miss a start.
        priority = (
            CheckResult.LIVE,
            CheckResult.ROUND,
            CheckResult.NOT_LIVE,
            CheckResult.RATE_LIMITED,
            CheckResult.NO_DATA,
            CheckResult.NETWORK_DOWN,
            CheckResult.ERROR,
        )
        selected_room: Optional[int] = None
        selected_status = "UNKNOWN"
        for wanted in priority:
            for rid in self.room_ids:
                result = results.get(rid, (None, None))[0]
                if result == wanted:
                    selected_room = rid
                    selected_status = wanted.name
                    break
            if selected_room is not None:
                break
        return self._write_heartbeat(
            selected_status,
            selected_room,
            room_states=room_states,
        )

    def _send_hc_ping(self, kind: str = "success"):
        """向外部心跳服务（Healthchecks.io）发一个 ping。

        死亡开关 (dead man's switch) 的"心跳"侧：本进程每轮发一次 ping，
        外部服务在 grace 期内没收到 ping 就判定本机失联（死机/断网/休眠），
        并由它主动通知用户——弥补"本机挂了发不出任何通知"的盲区。

        设计要点：
        - 未配置 URL → no-op，主监控零影响（软依赖，同弹幕模块）。
        - kind="fail" 时附加 /fail 路径，显式告知外部服务本次为异常退出。
        - 用守护线程异步发送：GET 一个 URL 几乎不耗时，但网络异常时可能阻塞到
          timeout，丢后台线程避免拖慢主循环（同 LocalNotifier.notify 的异步哲学）。
        - 任何异常（DNS/连接/超时/非 200/解析错误）只 debug 日志，绝不向上抛。
          因为外部服务是按"缺失"判定的，单次 ping 失败无需重试或告警。
        - 网络静默期（_net_is_down）也照常 ping：发不出正好让外部服务判 down，
          正是我们要的"断网/死机"告警链路。
        """
        url = self._hc_ping_url_for(kind)
        if not url:
            return
        threading.Thread(
            target=self._hc_ping_worker, args=(url,), daemon=True
        ).start()

    def _hc_ping_url_for(self, kind: str = "success") -> str:
        """构造本次 ping 的目标 URL。未配置返回 ""，调用方据此 no-op。"""
        if not self._hc_ping_url:
            return ""
        if kind == "fail":
            return self._hc_ping_url.rstrip("/") + "/fail"
        return self._hc_ping_url

    def _hc_ping_worker(self, url: str):
        """后台线程：实际发起 ping。所有异常吞掉只记 debug。"""
        try:
            req = urllib.request.Request(url, method="GET")
            with urllib.request.urlopen(req, timeout=5) as resp:
                # 读取以释放连接；不关心返回内容
                resp.read()
        except Exception as e:
            self._logger.debug(f"外部心跳 ping 失败（不影响监控）: {type(e).__name__}: {e}")

    def _setup_signal_handlers(self):
        def handler(signum, frame):
            self._running = False
        signal.signal(signal.SIGINT, handler)
        if platform.system() != "Windows":
            signal.signal(signal.SIGTERM, handler)

    def _handle_unhealthy_result(self, rs: RoomState, result: CheckResult, now_str: str, room_url: str):
        if result not in (CheckResult.ERROR, CheckResult.NO_DATA):
            return

        rs.consecutive_unhealthy += 1
        if rs.consecutive_unhealthy < 3:
            return

        sent = self._notifier.send_alert(
            title="⚠️ 接口异常警告",
            content=(
                f"**房间号**: {rs.room_id}\n"
                f"**状态**: 连续 {rs.consecutive_unhealthy} 次未拿到有效直播状态\n"
                f"**最近结果**: {result.name}\n"
                f"**链接**: [打开直播间]({room_url})\n"
                f"**时间**: {now_str}"
            ),
            dedup_key=f"api_unhealthy_{rs.room_id}"
        )
        if sent:
            rs.unhealthy_alerted = True

    def _handle_unhealthy_recovery(self, rs: RoomState, result: CheckResult, now_str: str, room_url: str):
        valid_state_result = result in (CheckResult.LIVE, CheckResult.NOT_LIVE, CheckResult.ROUND)
        if not valid_state_result:
            return

        recovered_from = rs.consecutive_unhealthy
        was_alerted = rs.unhealthy_alerted
        rs.consecutive_unhealthy = 0
        rs.unhealthy_alerted = False

        if was_alerted:
            self._notifier.send_alert(
                title="✅ 接口恢复",
                content=(
                    f"**房间号**: {rs.room_id}\n"
                    f"**状态**: 已重新拿到有效直播状态\n"
                    f"**恢复前连续异常**: {recovered_from} 次\n"
                    f"**链接**: [打开直播间]({room_url})\n"
                    f"**时间**: {now_str}"
                ),
                dedup_key=f"api_recover_{rs.room_id}"
            )

    @staticmethod
    def _format_duration(seconds: float) -> str:
        """把秒数格式化成 1h02m / 5m30s / 12s 这种人类可读形式。"""
        return format_duration(seconds)

    def _streamer_name(self, rs: RoomState, status: Optional[LiveStatus] = None) -> str:
        """返回通知用主播名，并把解析结果写回状态以供下播等后续事件复用。"""
        for candidate in (status, rs.last_status):
            name = (candidate.streamer_name if candidate else "") or ""
            if name.strip():
                return name.strip()
        name = ""
        if self._checker is not None:
            name = self._checker.resolve_streamer_name(rs.room_id, status or rs.last_status)
        if name and status is not None:
            status.streamer_name = name
        return name or f"房间 {rs.room_id}"

    def _handle_result(self, rs: RoomState, result: CheckResult, status: Optional[LiveStatus], persist: bool = True):
        room_id = rs.room_id
        current_live = result == CheckResult.LIVE
        is_first_check = not rs.first_check_done
        now_str = datetime.now().strftime('%H:%M:%S')
        now_ts = time.time()
        room_url = f"https://live.bilibili.com/{room_id}"
        valid_state_result = result in (CheckResult.LIVE, CheckResult.NOT_LIVE, CheckResult.ROUND)

        started_at = (status.platform_started_at or status.observed_platform_started_at) if status else None
        if (current_live and rs.last_live_state is True and started_at is not None
                and isinstance(rs.last_live_ts, (int, float)) and started_at > rs.last_live_ts + 5):
            self._logger.info("[%s] 平台确认是监控空档后新开的一场，重新建立开播与录制状态", room_id)
            self._wait_capture_start(room_id)
            self._stop_full_record(room_id)
            rs.last_live_state = False
            rs.live_since_before_round = None
            rs.round_entered_at = None
            rs.round_paused_seconds = 0
            rs.last_stop_time = None
            is_first_check = False

        if current_live and rs.last_live_state is not True and not persist:
            self._protect_new_live_room(room_id, now_ts)
        self._handle_unhealthy_recovery(rs, result, now_str, room_url)

        # 风控恢复：只要本次不是风控结果，就认为已脱离风控状态（避免漏报）。
        if rs.was_rate_limited and result != CheckResult.RATE_LIMITED:
            rs.was_rate_limited = False
            self._notifier.send_alert(
                title="✅ 风控恢复",
                content=(
                    f"**房间号**: {room_id}\n"
                    f"**状态**: API 请求已恢复正常\n"
                    f"**链接**: [打开直播间]({room_url})\n"
                    f"**时间**: {now_str}"
                ),
                dedup_key=f"rl_recover_{room_id}"
            )

        should_notify_live = False
        if current_live:
            if is_first_check:
                should_notify_live = self.notify_on_start
            elif rs.last_live_state is not True:
                should_notify_live = True

        # —— 开播时长起点：只要检测到"从未播→在播"的跳变就记录，
        # 与是否发通知解耦（首次已在播但 notify_on_start=False 时也算时长起点）。
        just_went_live = current_live and rs.last_live_state is not True
        if result == CheckResult.NOT_LIVE:
            self._confirmed_offline_at[room_id] = time.monotonic()
        offline_at = self._confirmed_offline_at.pop(room_id, None) if current_live or result == CheckResult.ROUND else None
        fresh_start = (just_went_live and not is_first_check and rs.round_entered_at is None
                       and offline_at is not None and time.monotonic() - offline_at <= 180)
        if just_went_live:
            previous_event_since = rs.live_event_since
            rs.live_event_since = now_ts
            # 若是从轮播(ROUND)恢复到直播，沿用进入轮播前的起点，时长连续计算；
            # 否则是全新开播，从当前时刻起算。
            if rs.live_since_before_round is not None:
                gap = now_ts - rs.round_entered_at if rs.round_entered_at else float("inf")
                if gap <= self.round_resume_seconds:
                    rs.live_since = rs.live_since_before_round
                    rs.round_paused_seconds += max(0, gap)
                else:
                    if rs.round_entered_at:
                        self._recorder.record(room_id=room_id, title=(rs.last_status.title if rs.last_status else ""),
                            area_name=(rs.last_status.area_name if rs.last_status else ""),
                            start_ts=rs.live_since_before_round, end_ts=rs.round_entered_at,
                            peak_online=rs.peak_online, extra={"duration_sec": max(0, int(
                                rs.round_entered_at - rs.live_since_before_round - rs.round_paused_seconds))})
                        self._submit_live_end(room_id, previous_event_since or rs.live_since_before_round,
                            rs.round_entered_at, self._streamer_name(rs, status),
                            title="上一场直播已转为轮播", content="轮播间隔较长，上一场已在进入轮播时结束统计。",
                            dedup_key=f"round_session_end:{room_id}")
                    rs.live_since = now_ts
                    rs.round_paused_seconds = 0
                    rs.peak_online = status.online if status else 0
                rs.live_since_before_round = None
                rs.round_entered_at = None
                self._log_event(f"[{room_id}] >>> 轮播恢复为直播，按轮播间隔恢复或新建场次 <<<")
                # 轮播恢复：peak_online 沿用轮播前累积值，不重置。
            else:
                rs.live_since = now_ts
                rs.round_paused_seconds = 0
                # 全新开播：峰值人气从本次拿到的在线数起算。
                rs.peak_online = status.online if status else 0
            if self._auto_open:
                if room_id not in self._no_auto_open_rooms:
                    self._auto_open.schedule(room_id, status)
            self._start_danmaku(room_id, status)
        elif self._startup_auto_open_pending and current_live:
            self._start_danmaku(room_id, status)

        if current_live:
            self._live_observations[room_id] = (rs.live_event_since or rs.live_since, now_ts)
            if self._capture_trace and (just_went_live or is_first_check):
                self._capture_trace.mark(self._capture_event(rs), "detected", at=now_ts,
                                         room=room_id, platform_start_ts=platform_start(
                                             (status.platform_started_at or status.observed_platform_started_at)
                                             if status else None, now_ts),
                                         fresh_transition=fresh_start)
        if current_live and status and status.online:
            rs.peak_online = max(rs.peak_online, status.online)

        # —— 断更提醒基准维护 ——
        # 只要本轮在播（含轮播），刷新 last_live_ts 并复位断更提醒标记：
        # 主播一旦回归，下次断更重新计算、可再次提醒。
        if current_live or result == CheckResult.ROUND:
            rs.last_live_ts = now_ts
            rs.gap_alerted = False

        if should_notify_live:
            streamer_name = self._streamer_name(rs, status)
            title = status.title if status else "未知"
            area = status.area_name if status else "未知"
            online = status.online if status else 0

            # —— 快速重开判定 ——
            # 下播后 REOPEN_THRESHOLD_SECONDS 内又开播 → 判定为"重新开播"，
            # 发特殊通知（避免用户误以为是延迟而忽略）。
            is_reopen = False
            reopen_gap = None
            if rs.last_stop_time and not is_first_check:
                gap = now_ts - rs.last_stop_time
                # gap<=0 排除时钟回拨/NTP 校时导致的负值
                if 0 < gap <= REOPEN_THRESHOLD_SECONDS:
                    is_reopen = True
                    reopen_gap = gap

            if is_reopen:
                self._log_event(
                    f"[{room_id}] >>> 🔁 重新开播（距上次下播 {self._format_duration(reopen_gap)}）: {title} <<<"
                )
                self._submit_live_start(rs,
                    title=f"🔁 {streamer_name} 重新开播",
                    content=(
                        f"**平台**: 哔哩哔哩\n"
                        f"**主播**: {streamer_name}\n"
                        f"**房间号**: {room_id}\n"
                        f"**标题**: {title}\n"
                        f"**分区**: {area}\n"
                        f"**人气**: {online}\n"
                        f"⚠️ **本次为快速重开**：距上次下播仅 {self._format_duration(reopen_gap)}\n"
                        f"**链接**: [打开直播间]({room_url})\n"
                        f"**时间**: {now_str}"
                    ),
                    dedup_key=f"live_start_{room_id}"
                )
            else:
                self._log_event(f"[{room_id}] >>> 开播: {title} <<<")
                self._submit_live_start(rs,
                    title=(f"🔴 {streamer_name} 正在直播" if is_first_check
                           else f"🔴 {streamer_name} 开播了"),
                    content=(
                        f"**平台**: 哔哩哔哩\n"
                        f"**主播**: {streamer_name}\n"
                        f"**房间号**: {room_id}\n"
                        f"**标题**: {title}\n"
                        f"**分区**: {area}\n"
                        f"**人气**: {online}\n"
                        f"**链接**: [打开直播间]({room_url})\n"
                        f"**时间**: {now_str}"
                    ),
                    dedup_key=f"live_start_{room_id}"
                )
            self._notifier.reset_dedup(f"live_stop_{room_id}")
            # 开播判定成立后清掉 last_stop_time：本次"上次下播"信息已被消费（判重开或普通开播），
            # 不再保留，避免下次开播基于过时的下播时间误判。
            rs.last_stop_time = None
            self._notify_wakeup(room_id, status)

        elif (not current_live and not is_first_check and result == CheckResult.NOT_LIVE
              and (rs.last_live_state is True or rs.live_since_before_round is not None)):
            # 触发下播通知的两种情形：
            #  (a) 直播 → 下播：last_live_state is True
            #  (b) 直播 → 轮播(ROUND) → 下播：轮播那一跳已把 last_live_state 置为 False，
            #      但 live_since_before_round 仍保留着真实开播起点，据此识别"曾在播"，
            #      否则开了轮播的主播关播时收不到下播提醒（旧版守卫漏了这条路径）。
            prev_title = rs.last_status.title if rs.last_status else "未知"
            prev_area = rs.last_status.area_name if rs.last_status else ""
            streamer_name = self._streamer_name(rs, status)
            # 时长只算真实直播段；若此前经过轮播(ROUND)，以进入轮播前的起点为准，
            # 避免把轮播时长也算进"本次时长"。
            base_since = rs.live_since_before_round or rs.live_since
            ended_at = rs.round_entered_at or now_ts
            live_seconds = max(0, ended_at - base_since - rs.round_paused_seconds) if base_since else 0
            duration = self._format_duration(live_seconds) if base_since else "未知"
            # 停止弹幕连接并取回本场统计（弹幕条数/打赏流水等）。
            danmaku_extra = None
            danmaku_line = ""
            watch_line = ""
            if self._danmaku:
                stats = self._danmaku.stop(room_id)
                if stats:
                    danmaku_extra = stats.to_session_fields()
                    if stats.danmu_count or stats.total_coins:
                        danmaku_line = (
                            f"**弹幕**: {stats.danmu_count} 条 | "
                            f"**打赏流水**: ¥{stats.total_rmb:.0f} "
                            f"(礼物{stats.gift_coins // GOLD_PER_RMB}/SC{stats.sc_count}/舰{stats.guard_count})\n"
                        )
                    wl = stats.watch_stop_line()
                    if wl:
                        watch_line = wl + "\n"
            # 结构化记录本场会话（供每周总结聚合）。仅在拿到真实开播起点时记录。
            if base_since:
                recorded = self._recorder.record(
                    room_id=room_id,
                    title=prev_title,
                    area_name=prev_area,
                    start_ts=base_since,
                    end_ts=ended_at,
                    peak_online=rs.peak_online,
                    extra=dict(danmaku_extra or {}, duration_sec=int(live_seconds)),
                )
                if not recorded:
                    self._local.notify(
                        "⚠️ 直播记录尚未保存",
                        f"房间 {room_id} 的本场记录写盘失败，程序会继续重试。请检查磁盘空间。",
                        dedup_key="local_session_write_failed",
                        critical=True,
                    )
            self._log_event(f"[{room_id}] >>> 下播 (本次时长 {duration}) <<<")
            self._submit_live_end(room_id, rs.live_event_since or base_since, ended_at, streamer_name,
                title=f"⚫ {streamer_name} 下播了",
                content=(
                    f"**平台**: 哔哩哔哩\n"
                    f"**主播**: {streamer_name}\n"
                    f"**房间号**: {room_id}\n"
                    f"**上次标题**: {prev_title}\n"
                    f"**本次时长**: {duration}\n"
                    f"{danmaku_line}"
                    f"{watch_line}"
                    f"**链接**: [打开直播间]({room_url})\n"
                    f"**时间**: {now_str}"
                ),
                dedup_key=f"live_stop_{room_id}"
            )
            rs.live_since = None
            rs.live_since_before_round = None
            rs.round_entered_at = None
            rs.round_paused_seconds = 0
            rs.live_event_since = None
            rs.peak_online = 0
            rs.last_stop_time = now_ts  # 记录下播时间，供后续重开判定
            rs.last_live_ts = now_ts    # 同步断更提醒基准，避免仅有 last_stop_time 时 gap 失效
            self._auto_open.cancel(room_id)
            self._wait_capture_start(room_id)
            self._stop_replay(room_id)  # 停止回放录制并清缓冲
            self._stop_full_record(room_id)  # 停止整场录制（文件保留）
            self._notifier.reset_dedup(f"live_start_{room_id}")

        elif result == CheckResult.ROUND:
            # 直播→轮播：冻结时长起点（live_since_before_round），停止累加直播时长，
            # 并取消自动打开定时器（轮播不算需要打开的"开播"）。
            # 仅在真实直播切到轮播的那一跳做一次快照，避免每轮重复覆盖；
            # 轮播→直播的恢复由上面"开播"分支的 just_went_live 处理。
            if rs.last_live_state is True and rs.live_since is not None:
                rs.live_since_before_round = rs.live_since
                rs.round_entered_at = now_ts
                rs.live_since = None
                self._auto_open.cancel(room_id)
                self._wait_capture_start(room_id)
                self._stop_replay(room_id)
                self._stop_full_record(room_id)
                self._log_event(f"[{room_id}] >>> 切换到轮播(ROUND)，直播时长已冻结 <<<")

        elif result == CheckResult.RATE_LIMITED:
            rs.was_rate_limited = True
            if self._cooldown:
                is_cooling, remain = self._cooldown.is_cooling_down()
                if is_cooling:
                    self._notifier.send_alert(
                        title="⚠️ 风控警告",
                        content=(
                            f"**房间号**: {room_id}\n"
                            f"**状态**: 所有接口被 WAF 拦截\n"
                            f"**冷却时间**: {remain:.0f}s\n"
                            f"**链接**: [打开直播间]({room_url})\n"
                            f"**时间**: {now_str}"
                        ),
                        dedup_key=f"rate_limit_{room_id}"
                    )

        elif result in (CheckResult.ERROR, CheckResult.NO_DATA):
            self._handle_unhealthy_result(rs, result, now_str, room_url)

        elif result == CheckResult.NETWORK_DOWN:
            # 网络层故障：不发飞书（发了也发不出去），不累加接口异常计数。
            # 全局网络状态的聚合判定在 _run_loop 里做（要综合所有房间的结果）。
            # 这里只清掉本房间的"接口异常"计数，避免网络断期间被误判为接口异常。
            rs.consecutive_unhealthy = 0
            rs.unhealthy_alerted = False
            self._logger.warning(f"[{room_id}] 网络层故障，本房间本次检查无效")

        if result == CheckResult.NOT_LIVE:
            self._live_observations[room_id] = (None, now_ts)
        elif result == CheckResult.ROUND:
            self._live_observations.pop(room_id, None)
        if current_live:
            self._confirmed_capture_rooms.add(room_id)
            history = self._hls_history_rooms.get(room_id, 0) if fresh_start else 0
            if history:
                self._schedule_capture(room_id, status, history=history)
            else:
                self._schedule_capture(room_id, status)
        else:
            # Preserve a running writer through transient API errors. Do not open
            # new connections until the room itself is confirmed live again.
            self._confirmed_capture_rooms.discard(room_id)

        # —— 标题 / 分区变化通知 ——
        # 仅在拿到有效状态、且本房间当前在播时才比较；避免未开播时的空标题噪音。
        # 注意：本次若是"新开播"，开播通知里已含新标题，这里跳过避免重复打扰。
        if (self.notify_title_change and valid_state_result and current_live
                and status and rs.last_status and not should_notify_live):
            self._maybe_notify_meta_change(rs, status, now_str, room_url)

        if valid_state_result:
            rs.last_live_state = current_live
            rs.last_status = status

        # —— 断更提醒 ——
        # 仅在拿到有效状态、且本轮不在播时检查（在播已在上面复位）。
        if valid_state_result and not current_live and result != CheckResult.ROUND:
            self._check_gap_reminder(rs, now_ts, now_str, room_url)

        rs.first_check_done = True
        # persist=False 时由调用方（_check_all_rooms）在整轮处理完后统一写一次 state，
        # 避免每房间各 fsync 一次（N 房间 → N 次磁盘同步）。心跳仍每房间写，量小无妨。
        if persist:
            self._save_state()
        if persist:
            self._write_heartbeat(
                result.name,
                room_id,
                room_states={
                    str(room_id): {
                        "status": result.name,
                        "active": result == CheckResult.LIVE,
                        **self._capture_flags(room_id),
                        "checked_at_ts": now_ts,
                    }
                },
            )
        # 注意：startup_auto_open_pending 清除逻辑已移到每轮检查结束后（见 _run_loop）

    def _maybe_notify_meta_change(self, rs: RoomState, status: LiveStatus, now_str: str, room_url: str):
        """检测标题/分区是否相对上次变化，变化则发提醒。"""
        prev = rs.last_status
        changes = []
        new_title = (status.title or "").strip()
        old_title = (prev.title or "").strip()
        new_area = (status.area_name or "").strip()
        old_area = (prev.area_name or "").strip()
        # 忽略空标题，避免开播首帧短暂为空造成的误报
        if new_title and new_title != old_title:
            changes.append(f"**标题**: {old_title or '（空）'} → {new_title}")
        if new_area and new_area != old_area:
            changes.append(f"**分区**: {old_area or '（空）'} → {new_area}")
        if not changes:
            return
        streamer_name = self._streamer_name(rs, status)
        self._log_event(f"[{rs.room_id}] 元信息变化: {'; '.join(changes)}")
        self._notifier.send_alert(
            title=f"📝 {streamer_name} 更新了直播信息",
            content=(
                f"**主播**: {streamer_name}\n"
                f"**房间号**: {rs.room_id}\n"
                + "\n".join(changes) + "\n"
                f"**链接**: [打开直播间]({room_url})\n"
                f"**时间**: {now_str}"
            ),
            dedup_key=f"meta_change_{rs.room_id}"
        )

    def _check_gap_reminder(self, rs: RoomState, now_ts: float, now_str: str, room_url: str):
        """断更提醒：距 last_live_ts 超过 gap_days 天且本轮断更尚未提醒过 → 发一次。

        gap_alerted 在再次开播时复位（见 _handle_result），保证每段断更只提醒一次。
        last_live_ts 为空（既无历史会话也没在播过）时不提醒，避免新加房间立刻误报。
        """
        if not self.gap_reminder or rs.last_live_ts is None or rs.gap_alerted:
            return
        gap_sec = now_ts - rs.last_live_ts
        threshold = self.gap_days * 86400
        if gap_sec < threshold:
            return
        rs.gap_alerted = True
        gap_days = int(gap_sec // 86400)
        last_live_str = datetime.fromtimestamp(rs.last_live_ts).strftime("%Y-%m-%d %H:%M")
        title = (rs.last_status.title if rs.last_status else "") or ""
        streamer_name = self._streamer_name(rs)
        self._log_event(f"[{rs.room_id}] >>> 断更提醒：已 {gap_days} 天未开播 <<<")
        self._notifier.send_alert(
            title=f"💤 {streamer_name} 已有一阵没开播",
            content=(
                f"**主播**: {streamer_name}\n"
                f"**房间号**: {rs.room_id}\n"
                f"**状态**: 已 {gap_days} 天没有直播了\n"
                f"**上次开播**: {last_live_str}\n"
                f"{('**上次标题**: ' + title + chr(10)) if title else ''}"
                f"**链接**: [打开直播间]({room_url})\n"
                f"**时间**: {now_str}"
            ),
            dedup_key=f"gap_{rs.room_id}"
        )

    def _start_danmaku(self, room_id: int, status: Optional[LiveStatus]):
        """开播时启动弹幕统计。真实房间号优先用 status.room_id（room_init 返回的），
        回退到配置房间号（短号通常也能连，但真实号更稳）。"""
        if not (self._danmaku and self._danmaku.available):
            return
        real_id = (status.room_id if status and status.room_id else room_id)
        try:
            self._danmaku.start(room_id, real_id)
        except Exception as e:
            self._logger.debug(f"[{room_id}] 启动弹幕统计失败: {e}")

    def _notify_wakeup(self, room_id: int, status: Optional[LiveStatus]):
        """开播叫醒：B 通道(ntfy 推送→手机响铃) + D 通道(Twilio 真电话兜底)。

        两者都带每房间冷却（默认1h），防闪断重开刷屏。未配置/失败只 debug 日志。
        详情仍由飞书开播通知承载，这里只负责"叫醒你来看"。
        """
        title = (status.title if status else "") or "未知"
        msg = f"房间 {room_id} 已开播：{title}"
        if self._ntfy.is_configured:
            trace_args = {}
            if self._capture_trace:
                trace_args.update(trace=self._capture_trace, event=self._capture_event(self._rooms[room_id]))
            self._ntfy.notify(room_id, "🔴 B站开播", msg, **trace_args)
        if self._phone.is_configured:
            self._phone.call(room_id)

    @staticmethod
    def _capture_event(rs):
        started = rs.live_event_since or rs.live_since
        return f"bili-live:{rs.room_id}:{started}" if started is not None else ""

    def _submit_live_start(self, rs, *, title, content, dedup_key):
        if self._live_alerts is None:  # One-shot diagnostics use DryRunNotifier.
            return self._notifier.send_alert(title, content, dedup_key)
        started = rs.live_event_since or rs.live_since
        event_id = self._capture_event(rs)
        self._live_alerts.submit(event_id, dict(title=title, content=content,
                                                occurred_at=datetime.fromtimestamp(started).astimezone().isoformat()),
                                 self._notifier.live_channels())

    @staticmethod
    def _end_payload(started, ended, name, title, content, *, observed_later=False):
        start = datetime.fromtimestamp(started).astimezone()
        end = datetime.fromtimestamp(ended).astimezone()
        timing = "确认已结束" if observed_later else "检测到下播"
        return dict(title=title, missed_title=f"⏱ {name} 的直播已结束（补发）",
                    content=f"{content}\n**检测到开播**: {start:%Y-%m-%d %H:%M:%S}\n"
                            f"**{timing}**: {end:%Y-%m-%d %H:%M:%S}",
                    occurred_at=end.isoformat())

    def _submit_live_end(self, room_id, started, ended, name, *, title, content, dedup_key):
        if self._live_alerts is None or started is None:
            return self._notifier.send_alert(title, content, dedup_key)
        self._live_alerts.finish_session(
            f"bili-live:{room_id}:{started}", self._end_payload(started, ended, name, title, content),
            self._notifier.live_channels())

    def _inspect_pending_start(self, item):
        # An offline restart can happen before the previous state snapshot was saved.
        # Hold the old notice until this room produces a definitive result.
        _, room, stamp = item["event_id"].split(":")
        if int(room) not in self._rooms:
            return False  # A disabled room must not generate an old wake-up.
        observed = self._live_observations.get(int(room))
        if observed is None:
            return None
        started = float(stamp)
        if observed[0] == started:
            return True
        return self._end_payload(started, observed[1], f"B站房间 {room}", "直播已结束",
                                 f"房间 {room} 上次检测到的直播已结束。", observed_later=True)

    def _capture_pending(self, room_id):
        future = self._capture_starts.get(room_id)
        return future is not None and not future.done()

    def _wait_capture_start(self, room_id):
        cancellation = self._capture_cancel.get(room_id)
        if cancellation is not None:
            cancellation.set()
        future = self._capture_starts.pop(room_id, None)
        if future is not None and not future.cancel():
            try:
                future.result()
            except Exception:
                self._logger.exception(f"[{room_id}] 起录任务失败")
        self._capture_cancel.pop(room_id, None)

    def _service_captures(self):
        """Called between HTTP checks. Never fetch or stop a process on this thread."""
        recorder = self._full_recorder
        if not self._running or not recorder or not self._capture_pool:
            return
        now = time.monotonic()
        try:
            if now >= self._next_disk_sample:
                self._next_disk_sample = now + 5
                disk = recorder.sample_storage()
                if not disk["low"] and not disk["blocked"]:
                    self._space_alerts.clear()
                elif self._confirmed_capture_rooms & self._record_rooms:
                    level = "blocked" if disk["blocked"] else "low"
                    if level not in self._space_alerts and self._live_alerts:
                        detail = ("已到录制保护线，保留原片，空间恢复后重试" if disk["blocked"]
                                  else "继续录制，打包空间可能不足，请安排可用空间")
                        if not disk["blocked"] and "capture_seconds_left" in disk:
                            detail += f"。按近期写入速度估算，约 {disk['capture_seconds_left']//60} 分钟后触及录制保护线"
                        if self._live_alerts.submit(
                            f"bili-space:{level}:{int(time.time() // 3600)}",
                            dict(title="B站录像磁盘空间不足", kind="recording_error",
                                 content=f"剩余 {disk['free_bytes']/1024**3:.2f} GiB。{detail}",
                                 occurred_at=datetime.now().astimezone().isoformat()),
                            self._notifier.live_channels()):
                            self._space_alerts.add(level)
        except Exception:
            self._logger.exception("录制空间采样或告警失败，保留现有录制")
        for rid in self._record_rooms:
            try:
                if self._capture_pending(rid):
                    continue
                if recorder._space_blocked:
                    if recorder.is_running(rid):
                        self._schedule_capture(rid, None, storage_stop=True)
                    continue
                if self._net_is_down or rid not in self._confirmed_capture_rooms:
                    continue
                if not recorder.needs_attention(rid):
                    # Require sustained progress before allowing a new incident.
                    if now >= self._capture_retry.get(rid, (0, 0))[1] + 10:
                        self._capture_retry.pop(rid, None)
                        self._record_start_failure_alerted.discard(rid)
                    continue
                if now >= self._capture_retry.get(rid, (0, 0))[1]:
                    self._schedule_capture(rid, self._rooms[rid].last_status)
            except Exception:
                self._logger.exception("[%s] 录制巡检异常，其他房间继续运行", rid)
        try:
            self._refresh_capture_flags()
        except Exception:
            self._logger.exception("录制状态更新失败，保留现有写入进程")

    def _schedule_capture(self, room_id, status, *, history=0, storage_stop=False):
        if room_id not in self._record_rooms and not (self._replay and self._replay.available):
            return
        if self._capture_pending(room_id):
            return
        self._wait_capture_start(room_id)
        cancelled = self._capture_cancel[room_id] = threading.Event()
        def ensure_started():
            if cancelled.is_set():
                return
            if storage_stop:
                self._full_recorder.is_healthy(room_id)
                return
            if room_id in self._record_rooms and self._full_recorder and not self._full_recorder.is_healthy(room_id):
                count, due = self._capture_retry.get(room_id, (0, 0))
                if time.monotonic() >= due and getattr(self._full_recorder, "_space_blocked", False) is not True:
                    delay = min(60, 3 * 2 ** min(count, 5))
                    self._capture_retry[room_id] = (count+1, time.monotonic()+delay)
                    try:
                        if history:
                            self._start_full_record(room_id, status, history=history)
                        else:
                            self._start_full_record(room_id, status)
                    finally:
                        self._capture_retry[room_id] = (count+1, time.monotonic()+delay)
            if not cancelled.is_set() and self._replay and self._replay.available and not self._replay.is_running(room_id):
                self._start_replay(room_id)
        if self._capture_pool is not None:
            self._capture_starts[room_id] = self._capture_pool.submit(ensure_started)
        else:
            ensure_started()

    def _start_replay(self, room_id: int):
        """开播时启动回放环形缓冲录制。软依赖 ffmpeg + 取流地址。"""
        if not (self._replay and self._replay.available and self._checker):
            return
        try:
            self._replay.start(room_id, "", fetch_url_fn=self._checker.extract_stream_url)
        except Exception as e:
            self._logger.debug(f"[{room_id}] 启动回放录制失败: {e}")

    def _stop_replay(self, room_id: int):
        """下播时停止回放录制并清缓冲。"""
        if not self._replay:
            return
        try:
            self._replay.stop(room_id)
        except Exception as e:
            self._logger.debug(f"[{room_id}] 停止回放录制失败: {e}")

    def _start_full_record(self, room_id: int, status: Optional[LiveStatus] = None, *, history=0):
        """开播时启动整场录制。仅录 record_rooms 内的房间；软依赖 ffmpeg + 取流地址。"""
        if room_id not in self._record_rooms:
            return
        if not (self._full_recorder and self._checker):
            return
        try:
            cancelled = getattr(self, "_capture_cancel", {}).get(room_id)
            options = {"cancelled": cancelled} if cancelled is not None else {}
            load_stream = self._checker.extract_stream_url
            if history:
                normal_urls = []
                load_stream = lambda rid: self._checker.extract_stream_url(
                    rid, prefer_history=True, on_normal_url=normal_urls.append)
                options["history"] = history
                options["fallback_fetch_url_fn"] = lambda rid: (
                    normal_urls[-1] if normal_urls and normal_urls[-1] else self._checker.extract_stream_url(rid))
            trace = getattr(self, "_capture_trace", None)
            if trace:
                event = self._capture_event(self._rooms[room_id])
                trace.mark(event, "stream_resolve_started")
                options.update(trace=trace, event=event)
            started = self._full_recorder.available and self._full_recorder.start(
                room_id,
                "",
                fetch_url_fn=load_stream,
                title=(status.title if status else ""),
                streamer_name=self._streamer_name(self._rooms[room_id], status),
                cover_url=(status.cover_url if status else ""),
                **options,
            )
            if started or (cancelled is not None and cancelled.is_set()):
                return
            if (self._full_recorder.available and getattr(self, "_running", False)
                    and self._capture_retry.get(room_id, (0,))[0] < 3):
                return
            if (isinstance(self._full_recorder, FullRecorder) and self._full_recorder.available
                    and self._full_recorder.awaiting_end_check(room_id, self._rooms[room_id].last_live_ts or 0)):
                return
            if room_id not in self._record_start_failure_alerted:
                streamer_name = self._checker.resolve_streamer_name(room_id) or f"房间 {room_id}"
                self._logger.warning(f"[{room_id}] 全局录制已开启，但整场录制未能启动")
                title = f"⚠️ {streamer_name} 录制未启动"
                content = (
                        f"**平台**: 哔哩哔哩\n"
                        f"**主播**: {streamer_name}\n"
                        f"**房间号**: {room_id}\n"
                        f"**状态**: 已检测到开播，但录制工具不可用、未取得流地址或 FFmpeg 未成功启动\n"
                        f"**处理**: 确认仍在直播时会自动重试，不影响开播与下播通知"
                )
                if self._live_alerts is not None:
                    state = self._rooms[room_id]
                    event_id = f"bili-record-error:{room_id}:{state.live_event_since or state.live_since}"
                    accepted = self._live_alerts.submit(event_id, dict(title=title, content=content,
                        kind="recording_error", occurred_at=datetime.now().astimezone().isoformat()),
                        self._notifier.live_channels())
                else:
                    accepted = self._notifier.send_alert(title, content, dedup_key=f"record_start_failed:{room_id}")
                if accepted:
                    self._record_start_failure_alerted.add(room_id)
        except Exception as e:
            self._logger.warning(f"[{room_id}] 启动整场录制异常: {e}")

    def _stop_full_record(self, room_id: int):
        """下播时停止整场录制（文件保留）。"""
        if not self._full_recorder:
            return
        try:
            self._confirmed_capture_rooms.discard(room_id)
            self._capture_retry.pop(room_id, None)
            self._full_recorder.stop(room_id)
            self._record_start_failure_alerted.discard(room_id)
        except Exception as e:
            self._logger.debug(f"[{room_id}] 停止整场录制失败: {e}")

    def _report_package_problem(self, session: dict) -> bool:
        if self._live_alerts is None:
            return False
        package = session["package"]
        summary = {
            "retry_pending": "暂未完成，将在监控运行时继续尝试",
            "failed": "自动收尾失败，需要检查此场录像",
            "partial": "已保存部分录像，" + (package.get("error") or "无法确认覆盖完整"),
        }[package["status"]]
        name = session.get("streamer_name") or f"房间 {session.get('room_id')}"
        parts = session.get("segments") or []
        present = missing = 0
        for part in parts:
            try:
                if not part.get("path"):
                    continue
                if Path(part["path"]).stat().st_size > 0:
                    present += 1
                else:
                    missing += 1
            except FileNotFoundError:
                missing += 1
            except OSError:
                continue
        evidence = (f"现有非空文件 {present}，原路径缺失或为空 {missing}，未核实 {len(parts)-present-missing}"
                    if parts else "没有可核查的分段清单")
        return self._live_alerts.submit(
            f"bili-package-problem:{session['session_id']}:{package['status']}",
            dict(title=f"⚠️ {name} 录像收尾提醒",
                 content=f"**状态**: {summary}\n**会话**: {session['session_id']}\n**原始录像**: {evidence}",
                 kind="recording_error", occurred_at=datetime.now().astimezone().isoformat()),
            self._notifier.live_channels(),
        )

    def _on_burst(self, room_id: int, reason: str):
        """猛增触发回调：切片 + 飞书通知。由 BurstDetector 在后台线程调用。

        任何异常都吞掉——这是弹幕线程的回调，抛异常会杀掉长连接线程。
        """
        if not (self._replay and self._replay.available):
            return
        try:
            clip_path = self._replay.trigger_clip(room_id, reason)
            room_url = f"https://live.bilibili.com/{room_id}"
            if clip_path:
                self._log_event(f"[{room_id}] 🎬 回放切片已保存（{reason}）：{clip_path}")
                self._notifier.send_alert(
                    title="🎬 已保存回放片段",
                    content=(
                        f"**房间号**: {room_id}\n"
                        f"**触发原因**: {reason}\n"
                        f"**片段时长**: 约 {self._replay_buffer_minutes} 分钟\n"
                        f"**保存路径**: `{clip_path}`\n"
                        f"**链接**: [打开直播间]({room_url})\n"
                        f"**时间**: {datetime.now().strftime('%H:%M:%S')}"
                    ),
                    dedup_key=f"replay_{room_id}_{int(time.time())}",
                )
            else:
                self._logger.info(f"[{room_id}] 回放触发但切片为空（{reason}）")
        except Exception as e:
            self._logger.debug(f"[{room_id}] 回放触发处理异常: {e}")

    def run(self) -> int:
        """启动常驻监控。返回退出码：0=正常 / 2=运行时崩溃或锁冲突（外层会重试）。"""
        self._setup_signal_handlers()
        try:
            with ProcessLock(LOCK_PATH, self._logger):
                self._logger.info(
                    f"监控启动 | 房间: {self.room_ids} | 间隔: {self.interval}s | 数据目录: {DATA_DIR}"
                )
                self._run_loop()
                return 0
        except LockAcquisitionError as e:
            # 走到这里说明孤儿锁已被 ProcessLock 自动回收仍拿不到锁，
            # 即真的有另一个活跃实例在跑。返回 1（不重启）——重启自己纯属浪费。
            self._logger.info(str(e))
            return 1
        except KeyboardInterrupt:
            self._logger.info("用户中断，正在退出...")
            return 0
        except Exception as e:
            self._logger.error(f"异常退出: {e}", exc_info=True)
            # 崩溃本地通知：即将触发自动重启，让用户知道发生了什么
            # critical=True：Toast + MessageBoxW 双保险，确保崩溃一定被看见
            self._local.notify(
                "🔴 监控崩溃，即将重启",
                f"发生异常: {e}\n外层会自动重启（连崩 5 次后退避 60s）",
                dedup_key="local_crash",
                critical=True
            )
            # 外部心跳 best-effort 显式报 fail：进程即将退出，外部服务据此立即
            # 判 down（不必等 grace 超时）。发不出也无所谓，缺失检测仍会兜底。
            self._send_hc_ping("fail")
            return 2
        finally:
            self._auto_open.cancel()

    def run_once(self) -> int:
        """每房间各检查一次就退出。不抢进程锁，方便与常驻实例并存调试。

        单次模式严格 dry-run：不写正式状态，也不发通知、打电话、开浏览器或启动录制。
        """
        saved_state_file = self._state_file
        saved_heartbeat_file = self._heartbeat_file
        saved_notifier = self._notifier
        saved_auto_open = self._auto_open._enabled
        saved_ntfy = self._ntfy._enabled
        saved_phone = self._phone._enabled
        try:
            self._notifier = DryRunNotifier(self._logger)
            self._auto_open._enabled = False
            self._ntfy._enabled = False
            self._phone._enabled = False
            # 重定向到一次性临时文件，检查结束即丢弃，绝不污染常驻状态
            self._state_file = saved_state_file + ".once.tmp"
            self._heartbeat_file = saved_heartbeat_file + ".once.tmp"
            self._logger.info(f"单次检查 | 房间: {self.room_ids}")
            client = SimpleHTTPClient(logger=self._logger, cookie=self._cookie)
            once_cooldown = saved_state_file + ".cooldown.once.tmp"
            once_counter = saved_state_file + ".rate.once.tmp"
            cooldown = CooldownManager(once_cooldown, self._logger)
            checker = LiveChecker(client, cooldown, self._logger, counter_file=once_counter)
            for rid in self.room_ids:
                try:
                    res, st = checker.check(rid)
                    if st:
                        self._logger.info(
                            f"[{rid}] 结果: {res.name} | 标题={st.title!r} | 开播={st.is_live}"
                        )
                    else:
                        self._logger.info(f"[{rid}] 结果: {res.name}")
                except Exception as e:
                    self._logger.error(f"[{rid}] 单次检查异常: {e}", exc_info=True)
            return 0
        except Exception as e:
            self._logger.error(f"单次检查异常: {e}", exc_info=True)
            return 1
        finally:
            # 清理临时文件并还原路径
            for p in (self._state_file, self._heartbeat_file,
                      saved_state_file + ".cooldown.once.tmp",
                      saved_state_file + ".rate.once.tmp"):
                try:
                    if p and os.path.exists(p):
                        os.remove(p)
                except OSError:
                    pass
            self._state_file = saved_state_file
            self._heartbeat_file = saved_heartbeat_file
            self._notifier = saved_notifier
            self._auto_open._enabled = saved_auto_open
            self._ntfy._enabled = saved_ntfy
            self._phone._enabled = saved_phone

    def _protect_new_live_room(self, rid, started):
        # Capture can now start while another room is still polling. Keep all
        # other rooms' last published flags until the complete round is ready.
        try:
            with open(self._heartbeat_file, encoding="utf-8") as handle:
                rooms = json.load(handle).get("room_states", {})
        except (OSError, ValueError):
            rooms = {}
        rooms[str(rid)] = dict(status="LIVE", active=True, **self._capture_flags(rid),
                               live_event_id=f"bili-live:{rid}:{started}",
                               checked_at_ts=time.time())
        self._write_heartbeat("LIVE", rid, room_states=rooms)

    def _service_live_hint(self, remaining):
        """The socket only asks for an earlier authoritative check for its one room."""
        rid = self._event_observer_room
        if not self._event_hint_recheck or rid not in self._rooms or not self._check_pool:
            return
        rs = self._rooms[rid]
        if self._hint_future is not None:
            if not self._hint_future.done():
                self._live_hint.clear()
                return
            future, self._hint_future = self._hint_future, None
            try:
                result, status = future.result()
                self._capture_trace.mark(f"bili-shadow:{rid}", "hint_confirmed", state=result.name)
                if result == CheckResult.LIVE and rs.last_live_state is False and self._running:
                    self._handle_result(rs, result, status, persist=False)
                    self._save_state()
            except Exception:
                self._logger.exception("[%s] 开播线索复核失败，继续正常轮询", rid)
        if not self._live_hint.is_set():
            return
        self._live_hint.clear()
        if (not self._running or self._net_is_down or rs.last_live_state is not False
                or rs.was_rate_limited or rs.probe_failure_streak or remaining < 5
                or time.monotonic() < self._hint_after):
            return
        self._hint_after = time.monotonic() + 30
        self._capture_trace.mark(f"bili-shadow:{rid}", "hint_recheck")
        self._hint_future = self._check_pool.submit(self._checker.check, rid)

    def _check_all_rooms(self) -> bool:
        """Handle each completed check on the monitor thread, then publish one snapshot."""
        if not self.room_ids:
            self._write_heartbeat("NOT_CONFIGURED")
            return True
        results: Dict[int, Tuple[CheckResult, Optional[LiveStatus]]] = {}

        def handle(rid, check):
            try:
                result, status = check()
            except Exception:
                self._logger.exception(f"[{rid}] 检查异常")
                result, status = CheckResult.ERROR, None
            results[rid] = result, status
            if rid == self._event_observer_room and self._capture_trace:
                self._capture_trace.mark(f"bili-shadow:{rid}", "http_observation", state=result.name)
                if self._observer is None and status and status.room_id and _ws_client is not None:
                    self._observer = LiveEventObserver(rid, status.room_id, self._capture_trace,
                                                       self._logger, self._live_hint.set if self._event_hint_recheck else None)
                    self._observer.start()
                if self._observer:
                    self._observer.sample()
            rs = self._rooms[rid]
            if result in (CheckResult.LIVE, CheckResult.NOT_LIVE, CheckResult.ROUND):
                rs.probe_failure_streak = 0
                self._notifier.reset_dedup(f"target_probe_failed:{rid}")
                cancel_pending = getattr(self._notifier, "cancel_pending", None)
                if callable(cancel_pending):
                    cancel_pending(f"target_probe_failed:{rid}")
            else:
                rs.probe_failure_streak += 1
            try:
                self._handle_result(self._rooms[rid], result, status, persist=False)
            except Exception:
                self._logger.exception(f"[{rid}] 处理结果异常")

        if len(self.room_ids) == 1 and self._check_pool is None:
            rid = self.room_ids[0]
            handle(rid, lambda: self._checker.check(rid))
        else:
            # A slow hint confirmation can overlap the next poll. Join that
            # request instead of racing two HTTP answers for the same room.
            futures = {}
            for rid in self.room_ids:
                if rid == self._event_observer_room and self._hint_future is not None:
                    future, self._hint_future = self._hint_future, None
                else:
                    future = self._check_pool.submit(self._checker.check, rid)
                futures[future] = rid
            while futures:
                done, _ = concurrent.futures.wait(futures, timeout=1, return_when=concurrent.futures.FIRST_COMPLETED)
                for future in done:
                    handle(futures.pop(future), future.result)
                self._service_captures()
        any_reachable = any(result != CheckResult.NETWORK_DOWN for result, _ in results.values())
        # 全网断网或网络静默期由网络断开/恢复机制统一处理，不再逐房间刷屏入队。
        if any_reachable and not self._net_is_down:
            for rid, (result, _status) in results.items():
                if result in (CheckResult.LIVE, CheckResult.NOT_LIVE, CheckResult.ROUND):
                    continue
                rs = self._rooms[rid]
                if rs.probe_failure_streak >= 3:
                    name = (rs.last_status.streamer_name if rs.last_status else "") or f"房间 {rid}"
                    try:
                        self._notifier.send_alert(
                            title=f"⚠️ {name} 检测持续异常",
                            content=f"B站 {name}（{rid}）连续 {rs.probe_failure_streak} 次检测异常（{result.name}），其它房间正常不代表本房间正常。程序继续有界重试，不因此重启。",
                            dedup_key=f"target_probe_failed:{rid}",
                        )
                    except Exception:
                        self._logger.exception(f"[{rid}] 逐目标异常告警失败，继续监控")
        # 整轮处理完统一落盘一次（替代每房间各写一次）
        self._save_state()
        self._write_heartbeat_snapshot(results)
        return any_reachable

    def _run_loop(self):
        self._running = True
        self._media_probe = MediaTools(SCRIPT_DIR / ".runtime" / "media")
        self._media_tools = self._media_probe.snapshot(busy=False)
        self._confirmed_offline_at.clear()
        self._published_heartbeat = None
        self._confirmed_capture_rooms.clear()
        self._capture_retry.clear()
        for room_id, history in self._hls_history_rooms.items():
            if history and room_id in self._record_rooms:
                self._logger.info("[%s] HLS 开播回补实验已启用，起点为播放列表倒数 %s 段", room_id, history)
        client = SimpleHTTPClient(logger=self._logger, cookie="")
        self._cooldown = CooldownManager(COOLDOWN_FILE, self._logger)
        self._checker = LiveChecker(client, self._cooldown, self._logger, stream_cookie=self._cookie)
        self._checker.cooldown_seconds = self.rate_limit_cooldown_seconds
        self._checker.recovery_probe_seconds = self.recovery_probe_seconds
        # 回放录制器 + 猛增检测器（软依赖 ffmpeg，未启用/不在则 no-op）。
        # on_burst 回调：猛增触发 → 切片 → 飞书通知。三者解耦，任一缺失只降级。
        self._replay = ReplayRecorder(
            enabled=self._replay_enabled, buffer_minutes=self._replay_buffer_minutes,
            clip_dir=self._replay_clip_dir, cookie=self._cookie,
            retention_days=self._replay_clip_retention_days, logger=self._logger,
        )
        # 整场录制器（逐房间开关，软依赖 ffmpeg，未启用/不在则 no-op）。
        self._full_recorder = FullRecorder(
            enabled=bool(self._record_rooms), record_dir=self._record_dir,
            cookie=self._cookie, logger=self._logger, on_package_problem=self._report_package_problem,
        )
        # Refresh only future network/FFmpeg launches; never touch active captures.
        if getattr(self, '_cookie_provider', None):
            for consumer in (self._checker, self._replay, self._full_recorder):
                consumer._cookie_provider = self._cookie_provider
        self._burst = BurstDetector(
            sc_trigger=self._sc_trigger_clip, sc_cooldown=self._sc_trigger_cooldown,
            danmu_burst=self._danmu_burst_clip, danmu_threshold=self._danmu_burst_threshold,
            danmu_cooldown=self._danmu_burst_cooldown,
            on_burst=self._on_burst, logger=self._logger,
        )
        # 弹幕管理器：复用同一 HTTP client（给 wbi 签名用）与飞书通知器。
        self._danmaku = DanmakuManager(
            enabled=self.danmaku_enabled, notifier=self._notifier, http_client=client,
            cookie=self._cookie, keywords=self._danmaku_keywords,
            keyword_alert=self._keyword_alert, big_gift_threshold=self._big_gift_threshold,
            raw_log=self._danmaku_raw_log, watch_uid=self._watch_uid,
            burst_detector=self._burst, logger=self._logger,
        )
        if self.danmaku_enabled:
            self._logger.info(
                f"弹幕统计已{'启用' if self._danmaku.available else '开启但不可用（缺 websocket-client）'}"
            )
        if self._replay.available:
            self._logger.info(f"回放录制已启用（缓冲 {self._replay_buffer_minutes} 分钟，弹幕阈值 {self._danmu_burst_threshold}/分钟）")
        if self._cookie:
            self._logger.info("已加载 B 站 Cookie")
        else:
            self._logger.info("未配置 Cookie，可能更容易触发风控（建议设置 BILI_COOKIE）")
        self._logger.info(
            "能力状态 | "
            f"本地通知={self._local.method_name} | 飞书={'on' if self._notifier.is_configured else 'off'} | "
            f"外部心跳={'on' if self._hc_ping_url else 'off'} | 弹幕={'on' if self._danmaku.available else 'off'} | "
            f"回放={'on' if self._replay.available else 'off'} | ntfy={'on' if self._ntfy.is_configured else 'off'} | "
            f"电话={'on' if self._phone.is_configured else 'off'}"
        )

        # 多房间时初始化一次共享线程池；单房间不需要（_check_all_rooms 走直调分支）。
        self._live_hint.clear()
        self._hint_future = None
        if len(self.room_ids) > 1 or self._event_observer_room:
            workers = min(MAX_CHECK_WORKERS, len(self.room_ids))
            self._check_pool = concurrent.futures.ThreadPoolExecutor(
                max_workers=workers, thread_name_prefix="room-check")

        self._capture_pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=min(MAX_CHECK_WORKERS, max(1, len(self.room_ids))), thread_name_prefix="capture-start")
        self._capture_trace = LiveTrace(Path(self._state_file).with_name("live_timings.jsonl"), "bilibili")
        def mark_notification(item, stage):
            if item.get("kind", "start") == "start":
                self._capture_trace.mark(item["event_id"], stage, channel=item["channel"])

        self._live_alerts = LiveAlertQueue(Path(self._state_file).with_name("live_start_alerts.sqlite3"),
                                           self._notifier.deliver_live, self._logger.warning,
                                           inspect_start=self._inspect_pending_start, trace=mark_notification)
        self._live_observations.clear()
        self._live_alerts.start()
        try:
            self._loop_body()
        finally:
            if self._observer is not None:
                self._observer.stop()
                self._observer = None
            for cancellation in self._capture_cancel.values():
                cancellation.set()
            self._capture_pool.shutdown(wait=True, cancel_futures=True)
            self._capture_cancel.clear()
            self._capture_pool = None
            self._capture_starts.clear()
            self._live_alerts.stop()
            self._live_alerts = None
            if self._check_pool is not None:
                # 主程序会在同一 Python 进程内自重启；必须等旧检查线程收尾，避免两代循环并存。
                self._check_pool.shutdown(wait=True, cancel_futures=True)
                self._check_pool = None
            if self._danmaku is not None:
                self._danmaku.stop_all()
            if self._replay is not None:
                self._replay.stop_all()  # 崩溃清理 ffmpeg 子进程，防僵尸
            if self._full_recorder is not None:
                self._full_recorder.stop_all()  # 同上：清理整场录制的 ffmpeg 子进程

    def _loop_body(self):
        while self._running:
            # —— 挂起/休眠唤醒识别 ——
            # 若距上次检查远超预期间隔，多半是系统休眠后刚唤醒（笔记本合盖场景）。
            # 唤醒瞬间网络栈可能尚未就绪，本轮的全断不应计入"网络断开"判定，
            # 否则用户开盖就收到"网络疑似断开"误报。
            just_woke_up = False
            if self._last_check_time > 0:
                hang_time = time.time() - self._last_check_time
                wake_threshold = self._wake_gap_threshold(
                    self.interval, self._last_expected_sleep
                )
                if hang_time > wake_threshold:
                    just_woke_up = True
                    self._logger.warning(
                        f"检测到挂起: 距上次检查已过 {hang_time:.0f}s "
                        f"(预期睡眠: {self._last_expected_sleep:.0f}s)，"
                        f"疑似休眠唤醒，本轮跳过网络断开判定"
                    )
                    # 唤醒宽限：重置连续断开计数，避免唤醒后第一轮失败就累计成"断网"
                    self._net_down_count = 0

            # —— 并行检查所有房间 ——
            # check() 是网络 I/O bound（每房间 3 个接口 + 可能的退避重试），串行会让
            # 一轮耗时随房间数线性增长、撑爆 interval。这里用线程池并行跑 check()，
            # 主线程先处理已返回的房间，慢房间不阻塞其他房间起录。
            # 状态处理仍然串行，整轮结束后再写完整的房间快照。
            any_reachable_this_round = self._check_all_rooms()

            # 所有房间检查完毕后清除启动标记（必须在整轮结束后，不能在 _handle_result 里逐房间清）
            if self._startup_auto_open_pending:
                self._startup_auto_open_pending = False

            # —— 全局网络状态聚合 ——
            # 刚唤醒的那一轮不做"断开"判定（给网络栈一个恢复宽限期），但仍允许"恢复"判定。
            if just_woke_up and not any_reachable_this_round:
                self._logger.info("唤醒后首轮所有房间暂不可达，已跳过断开判定，等待下轮复核")
            else:
                self._update_network_state(any_reachable_this_round)

            # 网络恢复后补发失败通知；会话写盘失败则每轮重试，避免一次磁盘抖动永久丢记录。
            if not self._net_is_down and hasattr(self._notifier, "retry_pending"):
                self._notifier.retry_pending()
            pending_sessions = self._recorder.flush_pending()
            if self._full_recorder is not None:
                self._full_recorder.retry_packages()
            if pending_sessions:
                self._logger.warning(f"仍有 {pending_sessions} 条直播会话等待写盘")

            # —— 周报 / 月报 / 年报推送 ——
            # 到达各自时刻（默认 09:00 后：周报=周一，月报=每月1号，年报=每年1/1）且今天未发过则推送。
            self._maybe_send_summaries()

            self._last_check_time = time.time()

            # 外部心跳 ping（死亡开关）：每轮一发，静默期也发——发不出正好让
            # 外部服务判 down 触发告警。未配置 URL 时为 no-op。
            self._send_hc_ping()

            # 静默期间隔拉长，避免空转；正常时用 interval
            sleep_interval = self.interval
            if self._net_is_down:
                sleep_interval = min(self.interval * NET_DOWN_INTERVAL_MULTIPLIER, self.recovery_probe_seconds)
            else:
                # 正常轮询加随机抖动（0 ~ interval*0.15，封顶 10s）：并行后所有房间在同一瞬间
                # 打 B 站接口，固定间隔会形成规律的请求峰值，抖动让节奏更像真人、降低风控概率。
                jitter = random.uniform(0, min(10.0, self.interval * 0.15))
                sleep_interval += jitter
            self._last_expected_sleep = sleep_interval
            deadline = time.time() + sleep_interval
            while self._running and time.time() < deadline:
                self._service_captures()
                self._service_live_hint(deadline - time.time())
                self._live_hint.wait(max(0.01, min(1, deadline - time.time())))

    @staticmethod
    def _wake_gap_threshold(interval: float, expected_sleep: float) -> float:
        """休眠判定阈值；兼容网络静默期主动拉长的睡眠。"""
        return max(
            2.0 * interval,
            expected_sleep + max(30.0, expected_sleep * 0.5),
        )

    def _update_network_state(self, any_reachable: bool):
        """根据本轮检查结果更新全局网络状态，处理断开/恢复的通知。"""
        now_ts = time.time()
        if any_reachable:
            # 本轮至少有一个房间能通
            if self._net_is_down:
                # 从断开中恢复
                down_duration = now_ts - (self._net_down_since or now_ts)
                self._net_is_down = False
                self._net_down_since = None
                self._net_down_count = 0
                self._log_event(f"🌐 网络已恢复（断开持续 {self._format_duration(down_duration)}）")
                self._notifier.send_alert(
                    title="🌐 网络已恢复",
                    content=(
                        f"**状态**: 网络已恢复正常，监控继续\n"
                        f"**本次断开时长**: {self._format_duration(down_duration)}\n"
                        f"**监控房间**: {self.room_ids}\n"
                        f"**时间**: {datetime.now().strftime('%H:%M:%S')}"
                    ),
                    dedup_key="network_recover"
                )
                # 本地通知：网络恢复（飞书此刻可能刚恢复，本地确认一下）
                self._local.notify(
                    "🌐 网络已恢复",
                    f"断开 {self._format_duration(down_duration)} 后已恢复，监控继续",
                    dedup_key="local_net_recover"
                )
            else:
                self._net_down_count = 0
        else:
            # 本轮所有房间都网络不通
            self._net_down_count += 1
            if not self._net_is_down and self._net_down_count >= NET_DOWN_THRESHOLD:
                # 连续 N 轮全断 → 进入静默期
                self._net_is_down = True
                self._net_down_since = now_ts
                self._log_event(
                    f"🌐 网络疑似断开：连续 {self._net_down_count} 轮所有房间不可达，"
                    f"进入静默期（暂停飞书通知，检查间隔降至 "
                        f"{min(self.interval * NET_DOWN_INTERVAL_MULTIPLIER, self.recovery_probe_seconds)}s）"
                )
                # 本地通知：网络断开（飞书此刻发不出去，必须本地弹窗，否则用户无感知）
                # critical=True：Toast 可能被专注助手静默，补 MessageBoxW 强制弹框保证看见
                self._local.notify(
                    "🔴 网络疑似断开",
                    f"连续 {self._net_down_count} 轮所有房间不可达，监控已进入静默期。\n"
                    f"飞书通知将暂停，请检查网络连接。",
                    dedup_key="local_net_down",
                    critical=True
                )

    def _maybe_send_summaries(self):
        """发送最近一个已完成周期的报表；错过当天会在后续运行时补发。"""
        if self._net_is_down:
            return
        now = datetime.now()
        if now.hour < self.summary_hour:
            return
        due = []
        if self.yearly_summary:
            due.append("yearly")
        if self.monthly_summary:
            due.append("monthly")
        if self.weekly_summary:
            due.append("weekly")
        for kind in due:
            period_label = self._summary_period_label(kind, now)
            if self._last_summary_dates.get(kind) == period_label:
                continue
            result = self._send_summary(kind, now)
            # 无数据(None)也视为该周期已处理；只有真实发送失败(False)才留待下轮重试。
            if result is not False:
                self._last_summary_dates[kind] = period_label
                self._save_state()

    def _summary_period_label(self, kind: str, now: datetime) -> str:
        if kind == "weekly":
            label_fn = WeeklySummary.prev_week_range
        elif kind == "monthly":
            label_fn = PeriodSummary.prev_month_range
        elif kind == "yearly":
            label_fn = PeriodSummary.prev_year_range
        else:
            return ""
        return label_fn(now)[2]

    def _normalize_summary_marker(self, kind: str, value) -> Optional[str]:
        if not value:
            return None
        value = str(value)
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            try:
                return self._summary_period_label(kind, datetime.strptime(value, "%Y-%m-%d"))
            except ValueError:
                return None
        return value

    def _send_summary(self, kind: str, now: Optional[datetime] = None) -> Optional[bool]:
        """构造并发送总结。True=成功，False=发送失败，None=该周期无数据。"""
        if kind == "weekly":
            builder, label_fn, word = self._summarizer, WeeklySummary.prev_week_range, "周报"
        elif kind == "monthly":
            builder, label_fn, word = self._monthly, PeriodSummary.prev_month_range, "月报"
        elif kind == "yearly":
            builder, label_fn, word = self._yearly, PeriodSummary.prev_year_range, "年报"
        else:
            return False
        result = builder.build_content(now)
        if result is None:
            _, _, label = label_fn(now)
            self._logger.info(f"上一{word[0]}（{label}）无直播记录，跳过{word}发送")
            return None
        title, content = result
        self._log_event(f"📊 发送直播{word}: {title}")
        return self._notifier.send_alert(title=title, content=content, dedup_key="")

    # 兼容旧名：--weekly-summary-now 等仍可调用
    def _send_weekly_summary(self, now: Optional[datetime] = None) -> Optional[bool]:
        return self._send_summary("weekly", now)


# ═══════════════════════════════════════════════
#  11.5 配置文件管理
# ═══════════════════════════════════════════════

@dataclass
class AppConfig:
    """所有可配置项的统一容器。优先级：命令行 > 环境变量 > 配置文件 > 默认值。"""
    recovery_probe_seconds: int = 60
    rate_limit_cooldown_seconds: int = 300
    round_resume_seconds: int = 300
    room_ids: List[int] = field(default_factory=list)
    interval: int = 60
    notify_on_start: bool = True
    notify_title_change: bool = True
    local_notify: bool = True
    weekly_summary: bool = True
    summary_weekday: int = DEFAULT_SUMMARY_WEEKDAY
    summary_hour: int = DEFAULT_SUMMARY_HOUR
    monthly_summary: bool = True
    yearly_summary: bool = True
    gap_reminder: bool = True
    gap_days: int = DEFAULT_GAP_DAYS
    danmaku_enabled: bool = False
    danmaku_keywords: List[str] = field(default_factory=list)
    keyword_alert: bool = True
    big_gift_threshold: int = DEFAULT_BIG_GIFT_THRESHOLD
    danmaku_raw_log: bool = False
    auto_open: bool = False
    auto_open_delay: int = DEFAULT_AUTO_OPEN_DELAY
    no_auto_open_rooms: List[int] = field(default_factory=list)
    cookie: str = ""
    webhook_url: str = ""
    webhook_secret: str = ""
    app_id: str = ""
    app_secret: str = ""
    chat_id: str = ""
    # app 模式下用于 @提醒 / 加急的 open_id 列表
    mention_open_ids: List[str] = field(default_factory=list)
    # 外部心跳服务 ping URL（如 Healthchecks.io 的 https://hc-ping.com/<uuid>）。
    # 每轮检查后 GET 一次；电脑死机/断网/休眠 → ping 停 → 外部服务按 grace 判定
    # 缺失后主动通知（Email/飞书等），弥补"本机挂了发不出通知"的盲区。未配置则 no-op。
    healthchecks_ping_url: str = ""
    # 盯人 uid：单独统计你本人在直播间的发言/礼物，下播与周月报里单独汇总。
    # 需登录态 Cookie 才能生效（匿名连接 uid 被屏蔽为 0 无法匹配）。
    watch_uid: int = 0
    # 回放录制（NVIDIA ShadowPlay 式环形缓冲 + 条件触发切片）。
    # 开播时 ffmpeg 持续录最近 N 分钟滚动覆盖；SC/弹幕猛增时把缓冲段保存为切片。
    # 依赖 danmaku_enabled + ffmpeg(本机已有) + Cookie(拉流更稳)。未启用则 no-op。
    replay_enabled: bool = False
    replay_buffer_minutes: int = DEFAULT_REPLAY_BUFFER_MINUTES
    replay_clip_dir: str = DEFAULT_REPLAY_CLIP_DIR
    replay_clip_retention_days: int = DEFAULT_REPLAY_CLIP_RETENTION_DAYS
    # 整场录制（从开播到下播完整录成文件，永久保留）。逐房间开关：
    # 只录 record_rooms 内的房间（开播时）；仅磁盘剩余<1GB时停新录。依赖 ffmpeg。
    record_all_rooms: bool = False
    hls_history_rooms: dict = field(default_factory=dict)
    event_observer_room: int = 0
    event_hint_recheck: bool = True
    record_rooms: List[int] = field(default_factory=list)
    record_dir: str = DEFAULT_RECORD_DIR
    sc_trigger_clip: bool = True
    sc_trigger_cooldown: int = DEFAULT_SC_TRIGGER_COOLDOWN
    danmu_burst_clip: bool = True
    danmu_burst_threshold: int = DEFAULT_DANMU_BURST_THRESHOLD
    danmu_burst_cooldown: int = DEFAULT_DANMU_BURST_COOLDOWN
    # 叫醒通知：B 通道(ntfy 推送→手机响铃) + D 通道(Twilio 真电话兜底)。
    # 开播时触发，带冷却防刷屏。未配置则 no-op。
    ntfy_enabled: bool = False
    ntfy_topic: str = ""        # 自选随机串防他人订阅，如 bili-monitor-abc123
    ntfy_server: str = DEFAULT_NTFY_SERVER
    ntfy_cooldown: int = DEFAULT_PHONE_COOLDOWN
    phone_enabled: bool = False
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""   # 你买的 Twilio 号码，如 +1xxxxxxxxxx
    phone_to_number: str = ""      # 你的手机，如 +86xxxxxxxxxxx
    phone_twiml_url: str = ""      # TwiML Bin URL（话术），Twilio 控制台建
    phone_cooldown: int = DEFAULT_PHONE_COOLDOWN


DEFAULT_CONFIG_PATH = str(SCRIPT_DIR / "config.json")


def _merge_secure_config(data: dict) -> dict:
    try:
        secure = load_secure_config(SECRETS_FILE)
    except Exception as e:
        print(f"警告: 读取加密配置失败: {e}", file=sys.stderr)
        return data
    for key in (
        "cookie", "healthchecks_ping_url", "ntfy_topic", "twilio_account_sid",
        "twilio_auth_token", "twilio_from_number", "phone_to_number", "phone_twiml_url",
    ):
        if secure.get(key):
            data[key] = secure[key]
    secure_feishu = secure.get("feishu")
    if isinstance(secure_feishu, dict):
        feishu = data.setdefault("feishu", {})
        if isinstance(feishu, dict):
            feishu.update({k: v for k, v in secure_feishu.items() if v})
    return data


def _load_config_file(path: str) -> dict:
    """读取 JSON 配置文件，文件不存在或格式错误时返回空 dict 并提示。"""
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("配置文件根必须是 JSON 对象")
        if Path(path).resolve() == Path(DEFAULT_CONFIG_PATH).resolve():
            data = _merge_secure_config(data)
        return data
    except (json.JSONDecodeError, ValueError, IOError) as e:
        # 这里还没拿到 logger，用 print 兜底
        print(f"警告: 读取配置文件 {path} 失败: {e}", file=sys.stderr)
        return {}


def generate_sample_config(path: str):
    """生成带注释字段的示例配置文件（JSON 不支持注释，用 _comment 字段说明）。"""
    sample = {
        "_comment": "B站直播状态监控器配置文件。命令行参数 > 环境变量 > 本文件 > 默认值。",
        "rooms": [],
        "interval": 60,
        "notify_on_start": True,
        "notify_title_change": True,
        "local_notify": True,
        "weekly_summary": True,
        "summary_weekday": 0,
        "summary_hour": 9,
        "monthly_summary": True,
        "yearly_summary": True,
        "gap_reminder": True,
        "gap_days": 3,
        "danmaku_enabled": False,
        "danmaku_keywords": [],
        "keyword_alert": True,
        "big_gift_threshold": 5000,
        "danmaku_raw_log": False,
        "auto_open": False,
        "auto_open_delay": 60,
        "cookie": "",
        "healthchecks_ping_url": "",
        "watch_uid": 0,
        "replay_enabled": False,
        "replay_buffer_minutes": 5,
        "replay_clip_dir": "",
        "replay_clip_retention_days": 30,
        "record_rooms": [],
        "record_all_rooms": False,
        "record_dir": "",
        "sc_trigger_clip": True,
        "sc_trigger_cooldown": 60,
        "danmu_burst_clip": True,
        "danmu_burst_threshold": 10,
        "danmu_burst_cooldown": 120,
        "ntfy_enabled": False,
        "ntfy_topic": "",
        "ntfy_server": "https://ntfy.sh",
        "ntfy_cooldown": 3600,
        "phone_enabled": False,
        "twilio_account_sid": "",
        "twilio_auth_token": "",
        "twilio_from_number": "",
        "phone_to_number": "",
        "phone_twiml_url": "",
        "phone_cooldown": 3600,
        "feishu": {
            "webhook_url": "",
            "webhook_secret": "",
            "app_id": "",
            "app_secret": "",
            "chat_id": "",
            "mention_open_ids": [],
        },
    }
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(sample, f, indent=2, ensure_ascii=False)
    return path


def config_from_file(path: str) -> AppConfig:
    """从配置文件构造 AppConfig（仅文件层，不合并环境变量/命令行）。"""
    raw = _load_config_file(path)
    cfg = AppConfig()
    # rooms 支持数组或逗号分隔字符串
    rooms = raw.get("rooms") or raw.get("room_ids")
    if isinstance(rooms, str):
        rooms = [int(x.strip()) for x in rooms.split(",") if x.strip().isdigit()]
    elif isinstance(rooms, list):
        rooms = [int(x) for x in rooms if str(x).strip().lstrip("-").isdigit()]
    if rooms:
        cfg.room_ids = rooms
    hls_rooms = raw.get("hls_history_rooms")
    if isinstance(hls_rooms, dict):
        cfg.hls_history_rooms = {rid: history_segments(hls_rooms.get(str(rid))) for rid in cfg.room_ids}
    observer_room = str(raw.get("event_observer_room", ""))
    if observer_room in {str(rid) for rid in cfg.room_ids}:
        cfg.event_observer_room = int(observer_room)
        cfg.event_hint_recheck = parse_bool_value(raw.get("event_hint_recheck", True), True)
    if "interval" in raw:
        cfg.interval = int(raw["interval"])
    for key, low, high in (("recovery_probe_seconds", 30, 120),
                            ("rate_limit_cooldown_seconds", 30, 900), ("round_resume_seconds", 0, 3600)):
        if key in raw:
            setattr(cfg, key, max(low, min(high, int(raw[key]))))
    if "notify_on_start" in raw:
        cfg.notify_on_start = parse_bool_value(raw["notify_on_start"], cfg.notify_on_start)
    if "notify_title_change" in raw:
        cfg.notify_title_change = parse_bool_value(raw["notify_title_change"], cfg.notify_title_change)
    if "local_notify" in raw:
        cfg.local_notify = parse_bool_value(raw["local_notify"], cfg.local_notify)
    if "weekly_summary" in raw:
        cfg.weekly_summary = parse_bool_value(raw["weekly_summary"], cfg.weekly_summary)
    if "summary_weekday" in raw:
        try:
            cfg.summary_weekday = int(raw["summary_weekday"]) % 7
        except (TypeError, ValueError):
            pass
    if "summary_hour" in raw:
        try:
            cfg.summary_hour = max(0, min(23, int(raw["summary_hour"])))
        except (TypeError, ValueError):
            pass
    if "monthly_summary" in raw:
        cfg.monthly_summary = parse_bool_value(raw["monthly_summary"], cfg.monthly_summary)
    if "yearly_summary" in raw:
        cfg.yearly_summary = parse_bool_value(raw["yearly_summary"], cfg.yearly_summary)
    if "gap_reminder" in raw:
        cfg.gap_reminder = parse_bool_value(raw["gap_reminder"], cfg.gap_reminder)
    if "gap_days" in raw:
        try:
            cfg.gap_days = max(1, int(raw["gap_days"]))
        except (TypeError, ValueError):
            pass
    if "danmaku_enabled" in raw:
        cfg.danmaku_enabled = parse_bool_value(raw["danmaku_enabled"], cfg.danmaku_enabled)
    dk = raw.get("danmaku_keywords")
    if isinstance(dk, str):
        cfg.danmaku_keywords = [x.strip() for x in dk.split(",") if x.strip()]
    elif isinstance(dk, list):
        cfg.danmaku_keywords = [str(x).strip() for x in dk if str(x).strip()]
    if "keyword_alert" in raw:
        cfg.keyword_alert = parse_bool_value(raw["keyword_alert"], cfg.keyword_alert)
    if "big_gift_threshold" in raw:
        try:
            cfg.big_gift_threshold = max(0, int(raw["big_gift_threshold"]))
        except (TypeError, ValueError):
            pass
    if "danmaku_raw_log" in raw:
        cfg.danmaku_raw_log = parse_bool_value(raw["danmaku_raw_log"], cfg.danmaku_raw_log)
    if "auto_open" in raw:
        cfg.auto_open = parse_bool_value(raw["auto_open"], cfg.auto_open)
    if "auto_open_delay" in raw:
        cfg.auto_open_delay = int(raw["auto_open_delay"])
    if "no_auto_open_rooms" in raw:
        cfg.no_auto_open_rooms = [int(x) for x in raw["no_auto_open_rooms"] if str(x).strip().lstrip("-").isdigit()]
    if "cookie" in raw:
        cfg.cookie = str(raw["cookie"])
    if "healthchecks_ping_url" in raw:
        cfg.healthchecks_ping_url = str(raw["healthchecks_ping_url"]).strip()
    if "watch_uid" in raw:
        try:
            cfg.watch_uid = max(0, int(raw["watch_uid"]))
        except (TypeError, ValueError):
            pass
    # —— 回放录制配置 ——
    if "replay_enabled" in raw:
        cfg.replay_enabled = parse_bool_value(raw["replay_enabled"], cfg.replay_enabled)
    if "replay_buffer_minutes" in raw:
        try:
            cfg.replay_buffer_minutes = max(1, int(raw["replay_buffer_minutes"]))
        except (TypeError, ValueError):
            pass
    if "replay_clip_dir" in raw:
        cfg.replay_clip_dir = str(raw["replay_clip_dir"]).strip()
    if "replay_clip_retention_days" in raw:
        try:
            cfg.replay_clip_retention_days = max(1, int(raw["replay_clip_retention_days"]))
        except (TypeError, ValueError):
            pass
    # —— 整场录制配置 ——
    if "record_all_rooms" in raw:
        cfg.record_all_rooms = parse_bool_value(raw["record_all_rooms"], cfg.record_all_rooms)
    if "record_rooms" in raw:
        cfg.record_rooms = [int(x) for x in raw["record_rooms"] if str(x).strip().lstrip("-").isdigit()]
    if cfg.record_all_rooms:
        excluded = {int(x) for x in raw.get("record_excluded_rooms", []) if str(x).isdigit()}
        cfg.record_rooms = [room for room in cfg.room_ids if room not in excluded]
    if "record_dir" in raw:
        cfg.record_dir = str(raw["record_dir"]).strip()
    if "sc_trigger_clip" in raw:
        cfg.sc_trigger_clip = parse_bool_value(raw["sc_trigger_clip"], cfg.sc_trigger_clip)
    if "sc_trigger_cooldown" in raw:
        try:
            cfg.sc_trigger_cooldown = max(0, int(raw["sc_trigger_cooldown"]))
        except (TypeError, ValueError):
            pass
    if "danmu_burst_clip" in raw:
        cfg.danmu_burst_clip = parse_bool_value(raw["danmu_burst_clip"], cfg.danmu_burst_clip)
    if "danmu_burst_threshold" in raw:
        try:
            cfg.danmu_burst_threshold = max(1, int(raw["danmu_burst_threshold"]))
        except (TypeError, ValueError):
            pass
    if "danmu_burst_cooldown" in raw:
        try:
            cfg.danmu_burst_cooldown = max(0, int(raw["danmu_burst_cooldown"]))
        except (TypeError, ValueError):
            pass
    # —— 叫醒通知配置（ntfy + Twilio）——
    if "ntfy_enabled" in raw:
        cfg.ntfy_enabled = parse_bool_value(raw["ntfy_enabled"], cfg.ntfy_enabled)
    if "ntfy_topic" in raw:
        cfg.ntfy_topic = str(raw["ntfy_topic"]).strip()
    if "ntfy_server" in raw:
        cfg.ntfy_server = str(raw["ntfy_server"]).strip()
    if "ntfy_cooldown" in raw:
        try:
            cfg.ntfy_cooldown = max(0, int(raw["ntfy_cooldown"]))
        except (TypeError, ValueError):
            pass
    if "phone_enabled" in raw:
        cfg.phone_enabled = parse_bool_value(raw["phone_enabled"], cfg.phone_enabled)
    for k in ("twilio_account_sid", "twilio_auth_token", "twilio_from_number",
              "phone_to_number", "phone_twiml_url"):
        if k in raw:
            setattr(cfg, k, str(raw[k]).strip())
    if "phone_cooldown" in raw:
        try:
            cfg.phone_cooldown = max(0, int(raw["phone_cooldown"]))
        except (TypeError, ValueError):
            pass
    feishu = raw.get("feishu", {})
    if isinstance(feishu, dict):
        cfg.webhook_url = str(feishu.get("webhook_url", ""))
        cfg.webhook_secret = str(feishu.get("webhook_secret", ""))
        cfg.app_id = str(feishu.get("app_id", ""))
        cfg.app_secret = str(feishu.get("app_secret", ""))
        cfg.chat_id = str(feishu.get("chat_id", ""))
        # mention_open_ids 支持数组或逗号分隔字符串
        mids = feishu.get("mention_open_ids")
        if isinstance(mids, str):
            cfg.mention_open_ids = [x.strip() for x in mids.split(",") if x.strip()]
        elif isinstance(mids, list):
            cfg.mention_open_ids = [str(x).strip() for x in mids if str(x).strip()]
    return cfg


# ═══════════════════════════════════════════════
#  12. 主函数
# ═══════════════════════════════════════════════

def main():
    # 修复 Windows 终端中文显示问题
    if platform.system() == "Windows":
        try:
            import sys
            sys.stdout.reconfigure(encoding='utf-8')
            sys.stderr.reconfigure(encoding='utf-8')
        except (AttributeError, OSError):
            # Python < 3.7 或不支持 reconfigure 的环境
            pass

    parser = argparse.ArgumentParser(
        description="B站直播状态监控器 v19.0（多房间）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
配置优先级：命令行参数 > 环境变量 > 配置文件 > 默认值

命令行示例:
  python bili_live_monitor.py --room-id 123 --room-id 456        # 监控多个房间
  python bili_live_monitor.py --room-id 123,456                  # 逗号分隔也可
  python bili_live_monitor.py --config config.json               # 用配置文件
  python bili_live_monitor.py --gen-config                       # 生成示例配置文件
  python bili_live_monitor.py --room-id 123 --once               # 每个房间各跑一次

环境变量（仍支持，作为命令行与配置文件之间的默认层）:
  BILI_ROOM_ID           房间号（多房间用逗号分隔）
  BILI_CHECK_INTERVAL    检查间隔（秒，默认60）
  BILI_NOTIFY_ON_START   冷启动已开播是否通知（默认true）
  BILI_NOTIFY_TITLE_CHANGE 标题/分区变化是否通知（默认true）
  BILI_WEEKLY_SUMMARY    每周总结是否推送（默认true）
  BILI_SUMMARY_WEEKDAY   每周总结推送星期(0=周一...6=周日，默认0)
  BILI_SUMMARY_HOUR      每周/月/年总结推送小时(0-23，默认9)
  BILI_MONTHLY_SUMMARY   每月总结是否推送（默认true，每月1号）
  BILI_YEARLY_SUMMARY    每年总结是否推送（默认true，每年1/1）
  BILI_GAP_REMINDER      断更提醒是否开启（默认true）
  BILI_GAP_DAYS          断更提醒阈值天数（默认3）
  BILI_AUTO_OPEN         开播时自动打开直播间（默认false）
  BILI_AUTO_OPEN_DELAY   自动打开延迟（秒，默认60）
  BILI_COOKIE            B站Cookie（降低风控）
  BILI_HC_PING_URL       外部心跳ping URL(Healthchecks.io)，死机/断网时由它主动通知你
  BILI_WATCH_UID         盯人uid，单独统计该用户在直播间的发言/礼物(需登录态Cookie)
  BILI_REPLAY_ENABLED    开启回放录制(true/false，默认false，需ffmpeg)
  BILI_DANMU_BURST_THRESHOLD 弹幕猛增触发阈值(60秒窗口条数，默认10)
  BILI_NTFY_ENABLED      开启ntfy推送叫醒(true/false，默认false)
  BILI_NTFY_TOPIC        ntfy.sh topic名(自选随机串)
  BILI_PHONE_ENABLED     开启Twilio电话叫醒(true/false，默认false)
  TWILIO_ACCOUNT_SID / TWILIO_AUTH_TOKEN / TWILIO_FROM_NUMBER
  PHONE_TO_NUMBER / PHONE_TWIML_URL    Twilio电话通知凭证与话术URL
  FEISHU_WEBHOOK_URL / FEISHU_WEBHOOK_SECRET
  FEISHU_APP_ID / FEISHU_APP_SECRET / FEISHU_CHAT_ID
        """
    )
    parser.add_argument("--room-id", action="append", default=None,
                        help="房间号，可多次使用或用逗号分隔（默认读环境变量/配置文件）")
    parser.add_argument("--interval", type=int, default=None,
                        help=f"检查间隔秒数，最小{MIN_INTERVAL_SECONDS}")
    parser.add_argument("--no-notify-on-start", dest="notify_on_start", action="store_false",
                        help="冷启动已开播也不通知")
    parser.set_defaults(notify_on_start=None)
    parser.add_argument("--no-notify-title-change", dest="notify_title_change", action="store_false",
                        help="关闭标题/分区变化通知")
    parser.set_defaults(notify_title_change=None)
    parser.add_argument("--no-local-notify", dest="local_notify", action="store_false",
                        help="关闭本地弹窗通知（网络断开/崩溃时的 Windows Toast 提醒）")
    parser.set_defaults(local_notify=None)
    parser.add_argument("--no-weekly-summary", dest="weekly_summary", action="store_false",
                        help="关闭每周直播总结自动推送")
    parser.set_defaults(weekly_summary=None)
    parser.add_argument("--summary-weekday", type=int, default=None,
                        help="每周总结推送星期(0=周一 ... 6=周日，默认0)")
    parser.add_argument("--summary-hour", type=int, default=None,
                        help="每周总结推送小时(0-23，默认9)")
    parser.add_argument("--weekly-summary-now", action="store_true",
                        help="立刻生成并发送上一周总结后退出（测试用）")
    parser.add_argument("--no-monthly-summary", dest="monthly_summary", action="store_false",
                        help="关闭每月总结自动推送")
    parser.set_defaults(monthly_summary=None)
    parser.add_argument("--no-yearly-summary", dest="yearly_summary", action="store_false",
                        help="关闭每年总结自动推送")
    parser.set_defaults(yearly_summary=None)
    parser.add_argument("--no-gap-reminder", dest="gap_reminder", action="store_false",
                        help="关闭断更提醒")
    parser.set_defaults(gap_reminder=None)
    parser.add_argument("--gap-days", type=int, default=None,
                        help=f"断更提醒阈值天数（默认{DEFAULT_GAP_DAYS}）")
    parser.add_argument("--danmaku", dest="danmaku_enabled", action="store_true", default=None,
                        help="开启弹幕统计/关键词报警/打赏统计（需 websocket-client）")
    parser.add_argument("--no-danmaku", dest="danmaku_enabled", action="store_false",
                        help="关闭弹幕统计")
    parser.add_argument("--danmaku-keywords", type=str, default=None,
                        help="弹幕关键词，逗号分隔（命中即飞书提醒）")
    parser.add_argument("--big-gift-threshold", type=int, default=None,
                        help=f"大额礼物实时推送阈值(金瓜子，默认{DEFAULT_BIG_GIFT_THRESHOLD}=¥5)")
    parser.add_argument("--danmaku-raw-log", dest="danmaku_raw_log", action="store_true", default=None,
                        help="弹幕全量落盘到 danmaku.log")
    parser.add_argument("--monthly-summary-now", action="store_true",
                        help="立刻生成并发送上一月总结后退出（测试用）")
    parser.add_argument("--yearly-summary-now", action="store_true",
                        help="立刻生成并发送上一年总结后退出（测试用）")
    parser.add_argument("--auto-open", action="store_true", default=None,
                        help="开播时自动打开直播间")
    parser.add_argument("--auto-open-delay", type=int, default=None,
                        help=f"自动打开延迟秒数，最小{MIN_AUTO_OPEN_DELAY}")
    parser.add_argument("--cookie", type=str, default=None, help="B站Cookie字符串")
    parser.add_argument("--webhook-url", type=str, default=None, help="飞书Webhook地址")
    parser.add_argument("--webhook-secret", type=str, default=None, help="飞书Webhook签名密钥")
    parser.add_argument("--app-id", type=str, default=None, help="飞书应用ID")
    parser.add_argument("--app-secret", type=str, default=None, help="飞书应用Secret")
    parser.add_argument("--chat-id", type=str, default=None, help="飞书群组ID")
    parser.add_argument("--hc-url", type=str, default=None,
                        help="外部心跳服务 ping URL（Healthchecks.io 的 https://hc-ping.com/<uuid>），"
                             "电脑死机/断网时由该服务主动通知你")
    parser.add_argument("--watch-uid", type=int, default=None,
                        help="盯人用户uid：单独统计该用户在直播间的发言/礼物（需登录态Cookie）")
    parser.add_argument("--replay", dest="replay_enabled", action="store_true", default=None,
                        help="开启回放录制（环形缓冲+SC/弹幕猛增自动切片，需ffmpeg）")
    parser.add_argument("--no-replay", dest="replay_enabled", action="store_false",
                        help="关闭回放录制")
    parser.add_argument("--replay-buffer-minutes", type=int, default=None,
                        help=f"回放环形缓冲时长（分钟，默认{DEFAULT_REPLAY_BUFFER_MINUTES}）")
    parser.add_argument("--replay-clip-dir", type=str, default=None,
                        help="回放切片保存目录（默认 %(default)s 下 clips/）")
    parser.add_argument("--danmu-burst-threshold", type=int, default=None,
                        help=f"弹幕猛增触发阈值（60秒窗口条数，默认{DEFAULT_DANMU_BURST_THRESHOLD}）")
    parser.set_defaults(replay_enabled=None)
    # —— 叫醒通知 ——
    parser.add_argument("--ntfy", dest="ntfy_enabled", action="store_true", default=None,
                        help="开启 ntfy 推送叫醒（需配 --ntfy-topic，手机端 Tasker 响铃）")
    parser.add_argument("--no-ntfy", dest="ntfy_enabled", action="store_false", help="关闭 ntfy")
    parser.add_argument("--ntfy-topic", type=str, default=None,
                        help="ntfy.sh topic 名（自选随机串防他人订阅）")
    parser.add_argument("--phone", dest="phone_enabled", action="store_true", default=None,
                        help="开启 Twilio 真电话叫醒（需配 Twilio 凭证）")
    parser.add_argument("--no-phone", dest="phone_enabled", action="store_false", help="关闭电话")
    parser.set_defaults(ntfy_enabled=None, phone_enabled=None)
    parser.add_argument("--config", type=str, default=None,
                        help=f"配置文件路径（默认 {DEFAULT_CONFIG_PATH}）")
    parser.add_argument("--gen-config", action="store_true",
                        help="生成示例配置文件后退出")
    parser.add_argument("--once", action="store_true", help="每房间各检查一次就退出")
    parser.add_argument("--version", action="version", version="bilibili_live_monitor v19.0")
    args = parser.parse_args()

    # —— 生成示例配置 ——
    if args.gen_config:
        path = args.config or DEFAULT_CONFIG_PATH
        generate_sample_config(path)
        print(f"已生成示例配置文件: {path}")
        return 0

    try:
        # 第1层：配置文件（默认路径或 --config 指定）
        cfg_path = args.config or DEFAULT_CONFIG_PATH
        cfg = config_from_file(cfg_path)

        # 第2层：环境变量覆盖
        env_rooms_raw = os.environ.get("BILI_ROOM_ID", "")
        if env_rooms_raw:
            cfg.room_ids = [int(x.strip()) for x in env_rooms_raw.split(",") if x.strip().lstrip("-").isdigit()]
        if os.environ.get("BILI_CHECK_INTERVAL"):
            cfg.interval = parse_env_int("BILI_CHECK_INTERVAL", cfg.interval)
        if os.environ.get("BILI_NOTIFY_ON_START"):
            cfg.notify_on_start = parse_env_bool("BILI_NOTIFY_ON_START", cfg.notify_on_start)
        if os.environ.get("BILI_NOTIFY_TITLE_CHANGE"):
            cfg.notify_title_change = parse_env_bool("BILI_NOTIFY_TITLE_CHANGE", cfg.notify_title_change)
        if os.environ.get("BILI_LOCAL_NOTIFY"):
            cfg.local_notify = parse_env_bool("BILI_LOCAL_NOTIFY", cfg.local_notify)
        if os.environ.get("BILI_WEEKLY_SUMMARY"):
            cfg.weekly_summary = parse_env_bool("BILI_WEEKLY_SUMMARY", cfg.weekly_summary)
        if os.environ.get("BILI_SUMMARY_WEEKDAY"):
            cfg.summary_weekday = parse_env_int("BILI_SUMMARY_WEEKDAY", cfg.summary_weekday) % 7
        if os.environ.get("BILI_SUMMARY_HOUR"):
            cfg.summary_hour = max(0, min(23, parse_env_int("BILI_SUMMARY_HOUR", cfg.summary_hour)))
        if os.environ.get("BILI_MONTHLY_SUMMARY"):
            cfg.monthly_summary = parse_env_bool("BILI_MONTHLY_SUMMARY", cfg.monthly_summary)
        if os.environ.get("BILI_YEARLY_SUMMARY"):
            cfg.yearly_summary = parse_env_bool("BILI_YEARLY_SUMMARY", cfg.yearly_summary)
        if os.environ.get("BILI_GAP_REMINDER"):
            cfg.gap_reminder = parse_env_bool("BILI_GAP_REMINDER", cfg.gap_reminder)
        if os.environ.get("BILI_GAP_DAYS"):
            cfg.gap_days = parse_env_int("BILI_GAP_DAYS", cfg.gap_days, min_value=1)
        if os.environ.get("BILI_DANMAKU_ENABLED"):
            cfg.danmaku_enabled = parse_env_bool("BILI_DANMAKU_ENABLED", cfg.danmaku_enabled)
        if os.environ.get("BILI_DANMAKU_KEYWORDS"):
            cfg.danmaku_keywords = [x.strip() for x in os.environ["BILI_DANMAKU_KEYWORDS"].split(",") if x.strip()]
        if os.environ.get("BILI_KEYWORD_ALERT"):
            cfg.keyword_alert = parse_env_bool("BILI_KEYWORD_ALERT", cfg.keyword_alert)
        if os.environ.get("BILI_BIG_GIFT_THRESHOLD"):
            cfg.big_gift_threshold = parse_env_int("BILI_BIG_GIFT_THRESHOLD", cfg.big_gift_threshold, min_value=0)
        if os.environ.get("BILI_DANMAKU_RAW_LOG"):
            cfg.danmaku_raw_log = parse_env_bool("BILI_DANMAKU_RAW_LOG", cfg.danmaku_raw_log)
        if os.environ.get("BILI_AUTO_OPEN"):
            cfg.auto_open = parse_env_bool("BILI_AUTO_OPEN", cfg.auto_open)
        if os.environ.get("BILI_AUTO_OPEN_DELAY"):
            cfg.auto_open_delay = parse_env_int("BILI_AUTO_OPEN_DELAY", cfg.auto_open_delay)
        if os.environ.get("BILI_COOKIE"):
            cfg.cookie = os.environ["BILI_COOKIE"]
        if os.environ.get("BILI_HC_PING_URL"):
            cfg.healthchecks_ping_url = os.environ["BILI_HC_PING_URL"].strip()
        if os.environ.get("BILI_WATCH_UID"):
            try:
                cfg.watch_uid = max(0, int(os.environ["BILI_WATCH_UID"]))
            except ValueError:
                pass
        if os.environ.get("BILI_REPLAY_ENABLED"):
            cfg.replay_enabled = parse_env_bool("BILI_REPLAY_ENABLED", cfg.replay_enabled)
        if os.environ.get("BILI_REPLAY_BUFFER_MINUTES"):
            cfg.replay_buffer_minutes = parse_env_int("BILI_REPLAY_BUFFER_MINUTES", cfg.replay_buffer_minutes, min_value=1)
        if os.environ.get("BILI_REPLAY_CLIP_DIR"):
            cfg.replay_clip_dir = os.environ["BILI_REPLAY_CLIP_DIR"].strip()
        if os.environ.get("BILI_DANMU_BURST_THRESHOLD"):
            cfg.danmu_burst_threshold = parse_env_int("BILI_DANMU_BURST_THRESHOLD", cfg.danmu_burst_threshold, min_value=1)
        # —— 叫醒通知环境变量 ——
        if os.environ.get("BILI_NTFY_ENABLED"):
            cfg.ntfy_enabled = parse_env_bool("BILI_NTFY_ENABLED", cfg.ntfy_enabled)
        if os.environ.get("BILI_NTFY_TOPIC"):
            cfg.ntfy_topic = os.environ["BILI_NTFY_TOPIC"].strip()
        if os.environ.get("BILI_PHONE_ENABLED"):
            cfg.phone_enabled = parse_env_bool("BILI_PHONE_ENABLED", cfg.phone_enabled)
        for env_name, attr in [("TWILIO_ACCOUNT_SID", "twilio_account_sid"),
                               ("TWILIO_AUTH_TOKEN", "twilio_auth_token"),
                               ("TWILIO_FROM_NUMBER", "twilio_from_number"),
                               ("PHONE_TO_NUMBER", "phone_to_number"),
                               ("PHONE_TWIML_URL", "phone_twiml_url")]:
            v = os.environ.get(env_name)
            if v:
                setattr(cfg, attr, v.strip())
        for attr, env in [("webhook_url", "FEISHU_WEBHOOK_URL"), ("webhook_secret", "FEISHU_WEBHOOK_SECRET"),
                          ("app_id", "FEISHU_APP_ID"), ("app_secret", "FEISHU_APP_SECRET"),
                          ("chat_id", "FEISHU_CHAT_ID")]:
            v = os.environ.get(env)
            if v:
                setattr(cfg, attr, v)
        mids_env = os.environ.get("FEISHU_MENTION_OPEN_IDS")
        if mids_env:
            cfg.mention_open_ids = [x.strip() for x in mids_env.split(",") if x.strip()]

        # 第3层：命令行参数覆盖（最高优先级）
        if args.room_id:
            ids: List[int] = []
            invalid_parts: List[str] = []
            for item in args.room_id:
                for part in str(item).split(","):
                    part = part.strip()
                    if not part:
                        continue
                    if part.lstrip("-").isdigit():
                        ids.append(int(part))
                    else:
                        invalid_parts.append(part)
            if invalid_parts:
                print(f"警告: 以下房间号不是合法数字，已忽略: {invalid_parts}", file=sys.stderr)
            if ids:
                cfg.room_ids = ids
            elif invalid_parts:
                # 用户显式传了 --room-id 但全部非法：明确报错，而不是悄悄落到配置文件里的房间
                raise ValueError(f"--room-id 指定的房间号全部非法: {invalid_parts}")
        if args.interval is not None:
            cfg.interval = args.interval
        if args.notify_on_start is not None:
            cfg.notify_on_start = args.notify_on_start
        if args.notify_title_change is not None:
            cfg.notify_title_change = args.notify_title_change
        if args.local_notify is not None:
            cfg.local_notify = args.local_notify
        if args.weekly_summary is not None:
            cfg.weekly_summary = args.weekly_summary
        if args.summary_weekday is not None:
            cfg.summary_weekday = args.summary_weekday % 7
        if args.summary_hour is not None:
            cfg.summary_hour = max(0, min(23, args.summary_hour))
        if args.monthly_summary is not None:
            cfg.monthly_summary = args.monthly_summary
        if args.yearly_summary is not None:
            cfg.yearly_summary = args.yearly_summary
        if args.gap_reminder is not None:
            cfg.gap_reminder = args.gap_reminder
        if args.gap_days is not None:
            cfg.gap_days = max(1, args.gap_days)
        if args.danmaku_enabled is not None:
            cfg.danmaku_enabled = args.danmaku_enabled
        if args.danmaku_keywords is not None:
            cfg.danmaku_keywords = [x.strip() for x in args.danmaku_keywords.split(",") if x.strip()]
        if args.big_gift_threshold is not None:
            cfg.big_gift_threshold = max(0, args.big_gift_threshold)
        if args.danmaku_raw_log is not None:
            cfg.danmaku_raw_log = args.danmaku_raw_log
        if args.auto_open is not None:
            cfg.auto_open = args.auto_open
        if args.auto_open_delay is not None:
            cfg.auto_open_delay = args.auto_open_delay
        if args.cookie is not None:
            cfg.cookie = args.cookie
        if args.webhook_url is not None:
            cfg.webhook_url = args.webhook_url
        if args.webhook_secret is not None:
            cfg.webhook_secret = args.webhook_secret
        if args.app_id is not None:
            cfg.app_id = args.app_id
        if args.app_secret is not None:
            cfg.app_secret = args.app_secret
        if args.chat_id is not None:
            cfg.chat_id = args.chat_id
        if args.hc_url is not None:
            cfg.healthchecks_ping_url = args.hc_url.strip()
        if args.watch_uid is not None:
            cfg.watch_uid = max(0, args.watch_uid)
        if args.replay_enabled is not None:
            cfg.replay_enabled = args.replay_enabled
        if args.replay_buffer_minutes is not None:
            cfg.replay_buffer_minutes = max(1, args.replay_buffer_minutes)
        if args.replay_clip_dir is not None:
            cfg.replay_clip_dir = args.replay_clip_dir.strip()
        if args.danmu_burst_threshold is not None:
            cfg.danmu_burst_threshold = max(1, args.danmu_burst_threshold)
        if args.ntfy_enabled is not None:
            cfg.ntfy_enabled = args.ntfy_enabled
        if args.ntfy_topic is not None:
            cfg.ntfy_topic = args.ntfy_topic.strip()
        if args.phone_enabled is not None:
            cfg.phone_enabled = args.phone_enabled

        # —— 校验 ——
        if not cfg.room_ids:
            print("尚未配置监控房间，请在监控中心添加。")
        if cfg.interval < MIN_INTERVAL_SECONDS:
            raise ValueError(f"间隔不能小于 {MIN_INTERVAL_SECONDS}，当前: {cfg.interval}")
        if cfg.auto_open_delay < MIN_AUTO_OPEN_DELAY:
            raise ValueError(f"自动打开延迟不能小于 {MIN_AUTO_OPEN_DELAY}，当前: {cfg.auto_open_delay}")

        monitor = LiveMonitor(
            room_ids=cfg.room_ids,
            interval=cfg.interval,
            recovery_probe_seconds=cfg.recovery_probe_seconds,
            rate_limit_cooldown_seconds=cfg.rate_limit_cooldown_seconds,
            round_resume_seconds=cfg.round_resume_seconds,
            hls_history_rooms=cfg.hls_history_rooms,
            event_observer_room=cfg.event_observer_room,
            event_hint_recheck=cfg.event_hint_recheck,
            notify_on_start=cfg.notify_on_start,
            notify_title_change=cfg.notify_title_change,
            local_notify=cfg.local_notify,
            weekly_summary=cfg.weekly_summary,
            summary_weekday=cfg.summary_weekday,
            summary_hour=cfg.summary_hour,
            monthly_summary=cfg.monthly_summary,
            yearly_summary=cfg.yearly_summary,
            gap_reminder=cfg.gap_reminder,
            gap_days=cfg.gap_days,
            danmaku_enabled=cfg.danmaku_enabled,
            danmaku_keywords=cfg.danmaku_keywords,
            keyword_alert=cfg.keyword_alert,
            big_gift_threshold=cfg.big_gift_threshold,
            danmaku_raw_log=cfg.danmaku_raw_log,
            app_id=cfg.app_id,
            app_secret=cfg.app_secret,
            webhook_url=cfg.webhook_url,
            webhook_secret=cfg.webhook_secret,
            chat_id=cfg.chat_id,
            mention_open_ids=cfg.mention_open_ids,
            auto_open=cfg.auto_open,
            auto_open_delay=cfg.auto_open_delay,
            no_auto_open_rooms=cfg.no_auto_open_rooms,
            cookie=cfg.cookie,
            healthchecks_ping_url=cfg.healthchecks_ping_url,
            watch_uid=cfg.watch_uid,
            replay_enabled=cfg.replay_enabled,
            replay_buffer_minutes=cfg.replay_buffer_minutes,
            replay_clip_dir=cfg.replay_clip_dir or DEFAULT_REPLAY_CLIP_DIR,
            replay_clip_retention_days=cfg.replay_clip_retention_days,
            record_rooms=cfg.record_rooms,
            record_dir=cfg.record_dir or DEFAULT_RECORD_DIR,
            sc_trigger_clip=cfg.sc_trigger_clip,
            sc_trigger_cooldown=cfg.sc_trigger_cooldown,
            danmu_burst_clip=cfg.danmu_burst_clip,
            danmu_burst_threshold=cfg.danmu_burst_threshold,
            danmu_burst_cooldown=cfg.danmu_burst_cooldown,
            ntfy_enabled=cfg.ntfy_enabled, ntfy_topic=cfg.ntfy_topic,
            ntfy_server=cfg.ntfy_server, ntfy_cooldown=cfg.ntfy_cooldown,
            phone_enabled=cfg.phone_enabled, twilio_account_sid=cfg.twilio_account_sid,
            twilio_auth_token=cfg.twilio_auth_token, twilio_from_number=cfg.twilio_from_number,
            phone_to_number=cfg.phone_to_number, phone_twiml_url=cfg.phone_twiml_url,
            phone_cooldown=cfg.phone_cooldown,
        )
        monitor._cookie_provider = CookieProvider(cfg.cookie, SECRETS_FILE).get
        if args.once:
            return monitor.run_once()
        if args.weekly_summary_now:
            # 立刻发送上一周总结后退出，便于测试周报格式与飞书连通性。
            ok = monitor._send_weekly_summary()
            if ok:
                print("已发送上一周直播总结到飞书。")
            else:
                print("上一周无直播记录（或飞书未配置），未发送。")
            return 0
        if args.monthly_summary_now:
            ok = monitor._send_summary("monthly")
            print("已发送上一月直播总结到飞书。" if ok else "上一月无直播记录（或飞书未配置），未发送。")
            return 0
        if args.yearly_summary_now:
            ok = monitor._send_summary("yearly")
            print("已发送上一年直播总结到飞书。" if ok else "上一年无直播记录（或飞书未配置），未发送。")
            return 0
        # 常驻模式：把 run() 的退出码透传给 __main__ 的重启循环
        return monitor.run()

    except ValueError as e:
        print(f"配置错误: {e}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"启动失败: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    # 崩溃自动重启：运行时异常（返回码 2）自动重启，配置错误（返回码 1）/ 正常退出（0）不重启。
    # 退出码约定：0=正常退出 / 1=配置或启动错误（不重启）/ 2=运行时崩溃（重启）。
    _crash_count = 0
    _remaining = crash_circuit_remaining()
    if _remaining > 0:
        print(f"[崩溃熔断] 仍需等待 {_remaining / 60:.0f} 分钟，停止自动启动", file=sys.stderr)
        sys.exit(1)
    while True:
        try:
            code = main()
        except SystemExit as e:
            # argparse 的 --help/--version 会抛 SystemExit；按其 code 退出，绝不重启。
            sys.exit(e.code if isinstance(e.code, int) else 0)
        except KeyboardInterrupt:
            break
        except BaseException as e:
            # 捕获到这里的都是 main() 没接住的严重错误
            print(f"[崩溃重启] 严重异常: {e}", file=sys.stderr)
            code = 2
        if code == 0:
            break
        if code == 1:
            # 配置/启动错误：重启无意义，直接退出
            sys.exit(1)
        # code == 2：运行时崩溃，重试
        _window_crashes, _open_until = register_process_crash()
        if _open_until > 0:
            print(
                f"[崩溃熔断] 24 小时内已崩溃 {_window_crashes} 次，停止自动重启",
                file=sys.stderr,
            )
            sys.exit(1)
        _crash_count += 1
        if _crash_count >= 5:
            print(f"[崩溃重启] 已连续崩溃 {_crash_count} 次，等待 60s 后再试", file=sys.stderr)
            time.sleep(60)
            _crash_count = 0
        else:
            print(f"[崩溃重启] 第 {_crash_count} 次崩溃，3s 后重启...", file=sys.stderr)
            time.sleep(3)
