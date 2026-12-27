# -*- encoding: utf-8 -*-

"""
Author: Hmily
GitHub: https://github.com/ihmily
Date: 2023-07-17 23:52:05
Update: 2025-10-23 19:48:05
Copyright (c) 2023-2025 by Hmily, All Rights Reserved.
Function: Record live stream video.
"""
# --- 强制禁用代理 ---
import os as _os
for _pv in ('HTTP_PROXY', 'http_proxy', 'HTTPS_PROXY', 'https_proxy', 'ALL_PROXY', 'all_proxy'):
    _os.environ.pop(_pv, None)

import asyncio
import atexit
import json
import uuid
import os
import sys
import builtins
import subprocess
import signal
import tempfile
import threading
import time
import datetime
import re
import shutil
import random
import uuid
from pathlib import Path
import urllib.request
import urllib.parse
from urllib.error import URLError, HTTPError
from typing import Any
import configparser
import httpx
import psutil

_MONITOR_SUITE_ROOT = Path(__file__).resolve().parents[2]
if str(_MONITOR_SUITE_ROOT) not in sys.path:
    sys.path.insert(0, str(_MONITOR_SUITE_ROOT))

from src import spider, stream
from src.config_snapshot import ConfigSnapshotCache
from src.recording_sessions import RecordingSessions, writer_alive, prepared_output
from src.capture_timeline import CaptureTimelineGuard
from src.feishu_outbox import FeishuOutbox
from src.recording_runtime import (
    RoomEventStore, RoomProbes,
    atomic_write_json,
    build_audio_ffmpeg_output_args,
    capture_stop_requested,
    capture_transport_failed,
    classify_recording_outcome,
    game_capture_paused,
    resolve_audio_only_save_type,
    should_terminate_room_worker,
    output_files,
    total_output_size,
    validate_media,
)
from shared.media_runtime import MediaTools
from shared.recording_packager import merge_mp4_segments, resolve_cover, run_ffmpeg_with_progress, segment_files
from shared.live_capture import LiveTrace, history_segments, media_protocol, platform_start, watch_muxed_media, with_hls_history
from src.proxy import ProxyDetector
from src.utils import is_platform_url, logger
from src import utils
from msg_push import (
    dingtalk, xizhi, tg_bot, send_email, bark, ntfy, pushplus, feishu
)
from ffmpeg_install import (
    ffmpeg_path, current_env_path
)
from shared.recording_cover import download_cover_async
from shared.robin_relay import notify_robin_async
from shared.live_alert_queue import LiveAlertQueue

version = "v4.0.7"
platforms = ("\n国内站点：抖音|快手|虎牙|斗鱼|YY|B站|小红书|bigo|blued|网易CC|千度热播|猫耳FM|Look|TwitCasting|百度|微博|"
             "酷狗|花椒|流星|Acfun|畅聊|映客|音播|知乎|嗨秀|VV星球|17Live|浪Live|漂漂|六间房|乐嗨|花猫|淘宝|京东|咪咕|连接|来秀"
             "\n海外站点：TikTok|SOOP|PandaTV|WinkTV|FlexTV|PopkonTV|TwitchTV|LiveMe|ShowRoom|CHZZK|Shopee|"
             "Youtube|Faceit|Picarto")

recording = set()
# 当前检测为"直播中但无法录制"（如 VR/全景）的房间，用于开播统计。
live_unrecordable = set()
recently_finished = set()
error_count = 0
pre_max_request = 10
max_request_lock = threading.Lock()
error_window = []
error_window_size = 10
error_threshold = 5
monitoring = 0
running_list = []
url_tuples_list = []
url_comments = []
text_no_repeat_url = []
create_var = locals()
first_start = True
exit_recording = False
need_update_line_list = []
first_run = True
not_record_list = []
start_display_time = datetime.datetime.now()
global_proxy = False
recording_time_list = {}
script_path = os.path.split(os.path.realpath(sys.argv[0]))[0]
config_file = f'{script_path}/config/config.ini'
url_config_file = f'{script_path}/config/URL_config.ini'
backup_dir = f'{script_path}/backup_config'
text_encoding = 'utf-8-sig'
rstr = r"[\/\\\:\*\？?\"\<\>\|&#.。,， ~！· ]"
default_path = f'{script_path}/downloads'
os.makedirs(default_path, exist_ok=True)
file_update_lock = threading.Lock()
config_snapshot = ConfigSnapshotCache(
    config_file,
    encoding=text_encoding,
    check_interval_seconds=0.5,
    default_sections=('录制设置', '推送配置', 'Cookie', 'Authorization', '账号密码'),
    on_error=lambda message: logger.warning(message),
)
URL_ENTRY_SEPARATOR_RE = re.compile(r'[,，]')
XIAOHONGSHU_HOST_ID_RE = re.compile(r'&host_id=(.*?)(?=&|$)')
OVERSEAS_PLATFORM_HOSTS = (
    'www.tiktok.com', 'play.sooplive.co.kr', 'm.sooplive.co.kr', 'www.sooplive.com',
    'm.sooplive.com', 'www.pandalive.co.kr', 'www.winktv.co.kr', 'www.flextv.co.kr',
    'www.ttinglive.com', 'www.popkontv.com', 'www.twitch.tv', 'www.liveme.com',
    'www.showroom-live.com', 'chzzk.naver.com', 'm.chzzk.naver.com', 'live.shopee.',
    '.shp.ee', 'www.youtube.com', 'youtu.be', 'www.faceit.com',
)
PLATFORM_HOSTS = frozenset((
    'live.douyin.com', 'v.douyin.com', 'www.douyin.com', 'live.kuaishou.com',
    'www.huya.com', 'www.douyu.com', 'www.yy.com', 'live.bilibili.com',
    'www.redelight.cn', 'www.xiaohongshu.com', 'xhslink.com', 'www.bigo.tv',
    'slink.bigovideo.tv', 'app.blued.cn', 'cc.163.com', 'qiandurebo.com',
    'fm.missevan.com', 'look.163.com', 'twitcasting.tv', 'live.baidu.com',
    'weibo.com', 'fanxing.kugou.com', 'fanxing2.kugou.com', 'mfanxing.kugou.com',
    'www.huajiao.com', 'www.7u66.com', 'wap.7u66.com', 'live.acfun.cn',
    'm.acfun.cn', 'live.tlclw.com', 'wap.tlclw.com', 'live.ybw1666.com',
    'wap.ybw1666.com', 'www.inke.cn', 'www.zhihu.com', 'www.haixiutv.com',
    'h5webcdnp.vvxqiu.com', '17.live', 'www.lang.live', 'm.pp.weimipopo.com',
    'v.6.cn', 'm.6.cn', 'www.lehaitv.com', 'h.catshow168.com', 'e.tb.cn',
    'huodong.m.taobao.com', '3.cn', 'eco.m.jd.com', 'www.miguvideo.com',
    'm.miguvideo.com', 'show.lailianjie.com', 'www.imkktv.com', 'www.picarto.tv',
) + OVERSEAS_PLATFORM_HOSTS)
CLEAN_URL_HOSTS = frozenset((
    'live.douyin.com', 'live.bilibili.com', 'www.huajiao.com', 'www.zhihu.com',
    'www.huya.com', 'chzzk.naver.com', 'www.liveme.com', 'www.haixiutv.com',
    'v.6.cn', 'm.6.cn', 'www.lehaitv.com',
))
os_type = os.name
clear_command = "cls" if os_type == 'nt' else "clear"
color_obj = utils.Color()
os.environ['PATH'] = ffmpeg_path + os.pathsep + current_env_path
media_tools = MediaTools(ffmpeg_path)

runtime_dir = Path(script_path) / 'logs'
runtime_dir.mkdir(parents=True, exist_ok=True)
main_lock_path = runtime_dir / 'dlr_main.lock'
main_lease_path = runtime_dir / 'dlr_main_lease.json'
health_file_path = runtime_dir / 'dlr_health.json'
room_probes = RoomProbes()
room_event_store = RoomEventStore(runtime_dir / 'dlr_room_states.json', runtime_dir / 'dlr_events.jsonl')
live_trace = LiveTrace(runtime_dir / 'live_timings.jsonl', 'douyin')
recording_sessions = RecordingSessions(runtime_dir / 'recording_sessions', warn=logger.warning)
feishu_outbox = FeishuOutbox(
    runtime_dir / 'feishu_outbox.sqlite3',
    credentials=lambda: dict(webhook_url=feishu_webhook_url, webhook_secret=feishu_webhook_secret,
                             app_id=feishu_app_id, app_secret=feishu_app_secret,
                             chat_id=feishu_chat_id, mention_open_ids=feishu_mention_open_ids),
    sender=feishu, robin=notify_robin_async, warn=logger.warning, trace=live_trace.mark,
)
_abandoned_recordings_recovered = False
_main_lock_handle = None
_instance_id = os.environ.get('DLR_INSTANCE_ID') or uuid.uuid4().hex
try:
    _process_started_at = float(os.environ.get('DLR_PROCESS_STARTED_AT') or time.time())
except (TypeError, ValueError):
    _process_started_at = time.time()
_last_cycle_ts = _process_started_at
_last_success_cycle_ts = 0.0
_consecutive_cycle_failures = 0
_last_cycle_error = ''
_last_monitor_probe_ts = _process_started_at
_last_monitor_success_ts = _process_started_at
_consecutive_monitor_failures = 0
_last_monitor_error = ''
_health_state_lock = threading.Lock()
_health_write_lock = threading.Lock()
_health_stop = threading.Event()


def _release_main_lock() -> None:
    global _main_lock_handle
    handle = _main_lock_handle
    if handle is None:
        return
    try:
        if os.name == 'nt':
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except (OSError, ValueError):
        pass
    try:
        handle.close()
    except OSError:
        pass
    _main_lock_handle = None


def acquire_main_lock() -> bool:
    """Prevent detached launchers and watchdog recovery from starting duplicates."""
    global _main_lock_handle
    handle = open(main_lock_path, 'a+b')
    if handle.tell() == 0:
        handle.write(b'\0')
        handle.flush()
    handle.seek(0)
    try:
        if os.name == 'nt':
            import msvcrt
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return False
    _main_lock_handle = handle
    atexit.register(_release_main_lock)
    return True


def _write_main_lease() -> bool:
    payload = {
        'instance_id': _instance_id,
        'pid': os.getpid(),
        'process_started_at': _process_started_at,
    }
    tmp_path = main_lease_path.with_name(
        f'{main_lease_path.name}.{os.getpid()}.tmp'
    )
    try:
        with open(tmp_path, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, main_lease_path)
        return True
    except OSError as e:
        logger.error(f'写入主进程租约失败: {e}')
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        return False


def mark_business_cycle(success: bool, error: str = '') -> None:
    global _last_cycle_ts, _last_success_cycle_ts
    global _consecutive_cycle_failures, _last_cycle_error
    now = time.time()
    with _health_state_lock:
        _last_cycle_ts = now
        if success:
            _last_success_cycle_ts = now
            _consecutive_cycle_failures = 0
            _last_cycle_error = ''
        else:
            _consecutive_cycle_failures += 1
            _last_cycle_error = (error or '')[:300]


def mark_monitor_probe(success: bool, error: str = '', *, url: str, media: bool = False) -> None:
    room_probes.observe(url, success, media)
    global _last_monitor_probe_ts, _last_monitor_success_ts
    global _consecutive_monitor_failures, _last_monitor_error
    now = time.time()
    with _health_state_lock:
        _last_monitor_probe_ts = now
        if success:
            _last_monitor_success_ts = now
            _consecutive_monitor_failures = 0
            _last_monitor_error = ''
        else:
            _consecutive_monitor_failures += 1
            _last_monitor_error = (error or '')[:300]


def _write_runtime_health() -> None:
    with _health_state_lock:
        cycle_ts = _last_cycle_ts
        success_ts = _last_success_cycle_ts
        failures = _consecutive_cycle_failures
        cycle_error = _last_cycle_error
        monitor_probe_ts = _last_monitor_probe_ts
        monitor_success_ts = _last_monitor_success_ts
        monitor_failures = _consecutive_monitor_failures
        monitor_error = _last_monitor_error
    output_path = globals().get('video_save_path') or default_path
    try:
        disk_check_path = Path(output_path)
        while not disk_check_path.exists() and disk_check_path != disk_check_path.parent:
            disk_check_path = disk_check_path.parent
        disk_free_gb = round(shutil.disk_usage(disk_check_path).free / (1024 ** 3), 2)
    except OSError:
        disk_free_gb = -1
    probes = room_probes.snapshot()
    with recording_sessions.lock:
        jobs = list(recording_sessions.jobs.values())
    payload = {
        'instance_id': _instance_id,
        'pid': os.getpid(),
        'process_started_at': _process_started_at,
        'last_heartbeat_ts': time.time(),
        'last_cycle_ts': cycle_ts,
        'last_success_cycle_ts': success_ts,
        'consecutive_cycle_failures': failures,
        'last_cycle_error': cycle_error,
        'last_monitor_probe_ts': monitor_probe_ts,
        'last_monitor_success_ts': monitor_success_ts,
        'consecutive_monitor_failures': monitor_failures,
        'last_monitor_error': monitor_error,
        'monitoring_count': len(probes),
        'room_probes': probes,
        'capture_jobs': sum(job['status'] == 'recording' for job in jobs),
        'processing_jobs': sum(job['status'] == 'processing' for job in jobs),
        'recording_count': len(globals().get('recording') or ()),
        'live_unrecordable_count': len(globals().get('live_unrecordable') or ()),
        'room_states': room_event_store.snapshot(),
        'error_count': int(globals().get('error_count') or 0),
        'disk_free_gb': disk_free_gb,
        'media_tools': media_tools.snapshot(busy=bool(globals().get('recording')) or any(
            job['status'] in ('recording', 'processing') for job in jobs)),
        'disk_limit_gb': float(globals().get('disk_space_limit') or 1.0),
        'updated_at': datetime.datetime.now().astimezone().isoformat(),
    }
    try:
        atomic_write_json(health_file_path, payload, _health_write_lock)
    except OSError as e:
        logger.error(f'写入运行健康状态失败: {e}')


def update_room_runtime(record_url: str, anchor_name: str = '', **changes: Any) -> None:
    if not is_platform_url(record_url, 'douyin.com'):
        return
    try:
        room_event_store.update(record_url, anchor_name, **changes)
        _write_runtime_health()
    except Exception as e:
        # Dashboard telemetry is best-effort and must never prevent FFmpeg from
        # starting.  Keep the failure visible in logs, but fail open here.
        logger.error(f'写入抖音房间状态失败: {e}')


def runtime_health_loop() -> None:
    while not _health_stop.is_set():
        _write_runtime_health()
        _health_stop.wait(30)


def start_runtime_health() -> None:
    launcher_holds_lock = os.environ.get('DLR_MAIN_LOCK_HELD') == '1'
    if not launcher_holds_lock and not acquire_main_lock():
        logger.warning('检测到另一个 DouyinLiveRecorder 实例，本实例退出')
        raise SystemExit(0)
    if not _write_main_lease():
        raise SystemExit(1)
    _write_runtime_health()
    thread = threading.Thread(target=runtime_health_loop, name='dlr-health', daemon=True)
    thread.start()


def signal_handler(_signal, _frame):
    sys.exit(0)


signal.signal(signal.SIGTERM, signal_handler)


def display_info() -> None:
    global start_display_time
    time.sleep(5)
    has_console = Path(sys.executable).name != 'pythonw.exe'
    last_signature = None
    while True:
        try:
            sys.stdout.flush()
            time.sleep(5)
            if has_console:
                os.system(clear_command)
            else:
                # 无控制台时 stdout 就是 streamget.log。每 5 秒刷一整屏约 15MB/天，
                # 而该文件不轮转，写满盘会触发下面 2161 行的磁盘不足 sys.exit(-1)，
                # 看门狗拉起后再次自杀，形成重启死循环。所以只在状态变化时落盘。
                signature = (monitoring, len(set(recording)), error_count)
                if signature == last_signature:
                    continue
                last_signature = signature
            print(f"\r共监测{monitoring}个直播中", end=" | ")
            print(f"同一时间访问网络的线程数: {max_request}", end=" | ")
            print(f"是否开启代理录制: {'是' if use_proxy else '否'}", end=" | ")
            if split_video_by_time:
                print(f"录制分段开启: {split_time}秒", end=" | ")
            else:
                print("录制分段开启: 否", end=" | ")
            if create_time_file:
                print("是否生成时间文件: 是", end=" | ")
            print(f"录制视频质量为: {video_record_quality}", end=" | ")
            print(f"录制视频格式为: {video_save_type}", end=" | ")
            print(f"目前瞬时错误数为: {error_count}", end=" | ")
            now = time.strftime("%H:%M:%S", time.localtime())
            print(f"当前时间: {now}")

            if len(recording) == 0:
                time.sleep(5)
                if monitoring == 0:
                    print("\r没有正在监测和录制的直播")
                else:
                    print(f"\r没有正在录制的直播 循环监测间隔时间：{delay_default}秒")
            else:
                now_time = datetime.datetime.now()
                print("x" * 60)
                no_repeat_recording = list(set(recording))
                print(f"正在录制{len(no_repeat_recording)}个直播: ")
                for recording_live in no_repeat_recording:
                    rt, qa = recording_time_list[recording_live]
                    have_record_time = now_time - rt
                    print(f"{recording_live}[{qa}] 正在录制中 {str(have_record_time).split('.')[0]}")

                # print('\n本软件已运行：'+str(now_time - start_display_time).split('.')[0])
                print("x" * 60)
                start_display_time = now_time
        except Exception as e:
            logger.error(f"错误信息: {e} 发生错误的行数: {e.__traceback__.tb_lineno}")


def update_file(file_path: str, old_str: str, new_str: str, start_str: str = None) -> str | None:
    if old_str == new_str and start_str is None:
        return old_str
    with file_update_lock:
        file_data = []
        with open(file_path, "r", encoding=text_encoding) as f:
            try:
                for text_line in f:
                    if old_str in text_line:
                        text_line = text_line.replace(old_str, new_str)
                        if start_str:
                            text_line = f'{start_str}{text_line}'
                    if text_line not in file_data:
                        file_data.append(text_line)
            except RuntimeError as e:
                logger.error(f"错误信息: {e} 发生错误的行数: {e.__traceback__.tb_lineno}")
                if ini_URL_content:
                    with open(file_path, "w", encoding=text_encoding) as f2:
                        f2.write(ini_URL_content)
                    return old_str
        if file_data:
            with open(file_path, "w", encoding=text_encoding) as f:
                f.write(''.join(file_data))
        return new_str


def delete_line(file_path: str, del_line: str, delete_all: bool = False) -> None:
    with file_update_lock:
        with open(file_path, 'r+', encoding=text_encoding) as f:
            lines = f.readlines()
            f.seek(0)
            f.truncate()
            skip_line = False
            for txt_line in lines:
                if del_line in txt_line:
                    if delete_all or not skip_line:
                        skip_line = True
                        continue
                else:
                    skip_line = False
                f.write(txt_line)


def get_startup_info(system_type: str):
    if system_type == 'nt':
        startup_info = subprocess.STARTUPINFO()
        startup_info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    else:
        startup_info = None
    return startup_info


def get_hidden_creationflags(system_type: str) -> int:
    """Prevent child console windows on Windows while keeping POSIX unchanged."""
    return subprocess.CREATE_NO_WINDOW if system_type == 'nt' else 0


def segment_video(converts_file_path: str, segment_save_file_path: str, segment_format: str, segment_time: str,
                  is_original_delete: bool = True) -> None:
    try:
        if os.path.exists(converts_file_path) and os.path.getsize(converts_file_path) > 0:
            ffmpeg_command = [
                "ffmpeg",
                "-i", converts_file_path,
                "-c:v", "copy",
                "-c:a", "copy",
                "-map", "0",
                "-f", "segment",
                "-segment_time", segment_time,
                "-segment_format", segment_format,
                "-reset_timestamps", "1",
                "-movflags", "+frag_keyframe+empty_moov",
                segment_save_file_path,
            ]
            run_ffmpeg_with_progress(ffmpeg_command, Path(segment_save_file_path)).check_returncode()
            if is_original_delete:
                time.sleep(1)
                if os.path.exists(converts_file_path):
                    os.remove(converts_file_path)
    except subprocess.TimeoutExpired:
        logger.error(f'视频分段长时间无进展，保留原文件: {converts_file_path}')
    except subprocess.CalledProcessError as e:
        logger.error(f'Error occurred during conversion: {e}')
    except Exception as e:
        logger.error(f'An unknown error occurred: {e}')


def converts_mp4(converts_file_path: str, is_original_delete: bool = True,
                 repair_tail: bool = False) -> str | None:
    temporary_path = None
    try:
        if os.path.exists(converts_file_path) and os.path.getsize(converts_file_path) > 0:
            final_path = converts_file_path.rsplit('.', maxsplit=1)[0] + ".mp4"
            temporary_path = final_path + ".partial.mp4"
            try:
                os.remove(temporary_path)
            except FileNotFoundError:
                pass
            if converts_to_h264:
                color_obj.print_colored("正在转码为MP4格式并重新编码为h264\n", color_obj.YELLOW)
                ffmpeg_command = [
                    "ffmpeg", "-y", "-i", converts_file_path,
                    "-c:v", "libx264",
                    "-preset", "veryfast",
                    "-crf", "23",
                    "-vf", "format=yuv420p",
                    "-c:a", "copy",
                    "-f", "mp4", temporary_path,
                ]
            else:
                color_obj.print_colored("正在转码为MP4格式\n", color_obj.YELLOW)
                ffmpeg_command = [
                    "ffmpeg", "-y", "-i", converts_file_path,
                    "-c:v", "copy",
                    "-c:a", "copy",
                    "-f", "mp4", temporary_path,
                ]
            run_ffmpeg_with_progress(ffmpeg_command, Path(temporary_path)).check_returncode()
            media_ok, media_detail = validate_media(temporary_path, require_video=True)
            # Only salvage the bounded tail of an interrupted session whose
            # manifest already retains its sources. A 2s cut is not always
            # enough: Nov-12's final timestamps were flattened for about 2.5s.
            # Try a few bounded cuts, verifying the actual result each time;
            # never conceal middle damage or an audio/video end mismatch.
            tail_match = re.search(r': ([\d.]+)s附近(?:解码异常|无可解码媒体)$', media_detail) if not media_ok else None
            if tail_match and repair_tail and not is_original_delete:
                probe = subprocess.check_output(
                    ['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                     '-of', 'json', temporary_path], timeout=30,
                    startupinfo=get_startup_info(os_type),
                    creationflags=get_hidden_creationflags(os_type),
                )
                duration = float(json.loads(probe)['format']['duration'])
                if duration > 5 and float(tail_match.group(1)) >= duration - 5.01:
                    restored = final_path.rsplit('.', 1)[0] + '_尾部恢复.mp4'
                    repaired_temporary = restored + '.partial.mp4'
                    try:
                        for trim_seconds in (2, 3, 5):
                            if duration - trim_seconds < 1:
                                continue
                            run_ffmpeg_with_progress(
                                ['ffmpeg', '-y', '-i', temporary_path, '-t', str(duration - trim_seconds),
                                 '-map', '0:v:0', '-map', '0:a:0?', '-c', 'copy',
                                 '-movflags', '+faststart', repaired_temporary],
                                Path(repaired_temporary),
                            ).check_returncode()
                            restored_ok, restored_detail = validate_media(repaired_temporary, require_video=True)
                            if not restored_ok:
                                media_detail = restored_detail
                                continue
                            # Stream-copy cuts are packet-aligned: -t alone is
                            # not proof that the output really lost <=5 seconds.
                            probe = subprocess.check_output(
                                ['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                                 '-of', 'json', repaired_temporary], timeout=30,
                                startupinfo=get_startup_info(os_type),
                                creationflags=get_hidden_creationflags(os_type),
                            )
                            removed = duration - float(json.loads(probe)['format']['duration'])
                            if not 0 < removed <= 5:
                                continue
                            os.replace(repaired_temporary, restored)
                            logger.warning(f'末尾异常已恢复可播放片段（裁去约{removed:.2f}秒），原始文件保留: {restored}')
                            return restored
                    finally:
                        Path(repaired_temporary).unlink(missing_ok=True)
            if not media_ok:
                logger.error(f'MP4转码结果未通过验收，保留原文件: {media_detail}')
                return
            os.replace(temporary_path, final_path)
            if is_original_delete:
                time.sleep(1)
                if os.path.exists(converts_file_path):
                    os.remove(converts_file_path)
            return final_path
    except subprocess.TimeoutExpired:
        logger.error(f'MP4收尾超时，保留原文件: {converts_file_path}')
    except subprocess.CalledProcessError as e:
        logger.error(f'Error occurred during conversion: {e}')
    except Exception as e:
        logger.error(f'An unknown error occurred: {e}')
    finally:
        if temporary_path:
            Path(temporary_path).unlink(missing_ok=True)
    return None


def finalize_segmented_recording(
        segment_pattern: str,
        anchor_name: str,
        live_title: str,
        cover_base: str | None,
        is_original_delete: bool = True, package_label: str = '本段已打包',
        repair_tail: bool = False, prepared_segments: dict | None = None, last_segment: int = -1) -> str | bool:
    """Convert one session's TS segments and assemble a tagged, covered MP4."""
    source_segments = segment_files(segment_pattern)
    if not source_segments:
        logger.error(f'[{anchor_name}] 自动打包失败：没有找到分段文件 {segment_pattern}')
        return False

    mp4_segments: list[Path] = []
    failed_segments = []
    good_runs = [[]]
    expected = 0
    for source in source_segments:
        number = int(source.stem.rsplit('_', 1)[1])
        if number != expected:
            failed_segments.append(f'分段序号异常：预期 {expected}，实际 {number}')
            if good_runs[-1]:
                good_runs.append([])
        expected = number + 1
        if source.stat().st_size == 0:
            failed_segments.append(source.name)
            if good_runs[-1]:
                good_runs.append([])
            continue
        # Never delete an original segment during the conversion phase.  A
        # later conversion/merge failure must leave the complete source set
        # available for retry or manual repair.
        converted = prepared_output(source, (prepared_segments or {}).get(str(source), {}))
        converted = converted or converts_mp4(str(source), False,
                                              repair_tail=repair_tail and source == source_segments[-1])
        if not converted:
            logger.error(f'[{anchor_name}] 分段转换失败，继续保全其他好段 {source}')
            failed_segments.append(source.name)
            if good_runs[-1]:
                good_runs.append([])
            continue
        mp4_segments.append(Path(converted))
        good_runs[-1].append(Path(converted))

    if last_segment >= expected:
        failed_segments.append(f'缺少已登记的尾段 {expected} 至 {last_segment}')
    pattern_path = Path(segment_pattern)
    session_stem = pattern_path.stem.rsplit('_', 1)[0]
    safe_title = clean_name(live_title) if live_title else ''
    complete_stem = f'{session_stem}_{safe_title}_{package_label}' if safe_title else f'{session_stem}_{package_label}'
    if any(path.stem.endswith('_尾部恢复') for path in mp4_segments):
        complete_stem += '_尾部恢复_最多裁去5秒'
    complete_path = pattern_path.parent / f'{complete_stem}.mp4'
    cover_path = resolve_cover(cover_base)
    if failed_segments:
        # Never join across a gap, publish as a complete session, or delete raw
        # files. Independent contiguous runs can still be watched immediately.
        published = []
        for index, run in enumerate((run for run in good_runs if run), 1):
            target = pattern_path.parent / f'{session_stem}_{safe_title}_缺段_可用片段{index:02d}.mp4'
            ok, detail = merge_mp4_segments(run, target, title=live_title, artist=anchor_name,
                                           cover_path=cover_path)
            if ok:
                published.append(target.name)
        atomic_write_json(pattern_path.parent / f'{session_stem}_缺段说明.json',
                          {'complete': False, 'failed_segments': failed_segments,
                           'playable_parts': published, 'source_retained': True,
                           'tail_recovered_segments': [p.name for p in mp4_segments
                                                       if p.stem.endswith('_尾部恢复')]})
        return False  # Existing retry/terminal notice remains truthful.
    ok, detail = merge_mp4_segments(
        mp4_segments,
        complete_path,
        title=live_title,
        artist=anchor_name,
        cover_path=cover_path,
    )
    if ok:
        logger.info(
            f'[{anchor_name}] 分段已自动打包：{detail}'
            + (f'，已嵌入封面 {cover_path}' if cover_path else '，本场未取得可用封面')
        )
        if is_original_delete:
            for source in source_segments:
                try:
                    source.unlink(missing_ok=True)
                except OSError as exc:
                    logger.warning(f'[{anchor_name}] 完整 MP4 已生成，但原始分段删除失败 {source}: {exc}')
        for intermediate in mp4_segments:
            if intermediate != complete_path:
                try:
                    intermediate.unlink(missing_ok=True)
                except OSError:
                    pass
        return str(complete_path)
    else:
        logger.error(f'[{anchor_name}] 自动打包失败，分段文件已保留：{detail}')
        return False


def recover_abandoned_recordings() -> int:
    rooms = list(room_event_store.snapshot().values())
    imported = recording_sessions.import_legacy(rooms)
    recovered = recording_sessions.recover(writer_alive)
    active_patterns = {job['output_pattern'] for job in recording_sessions.snapshot()
                       if job['status'] == 'recording'}
    for room in rooms:
        if room.get('recording') and room.get('recording_output_pattern') not in active_patterns:
            update_room_runtime(room.get('url', ''), room.get('anchor_name', ''), recording=False)
    return imported + recovered


def finalize_recording_job(job: dict) -> str | bool:
    pattern, save_type = job['output_pattern'], job['save_type'].upper()
    audio = any(token in save_type for token in ('MP3', 'M4A', '音频'))
    packaging_ts = bool(job.get('package_requested') and save_type == 'TS')
    # MPEG-TS seeks can start on dependent frames. Validate its start quickly,
    # then let converts_mp4 and the packager perform full indexed MP4 QA.
    # This avoids decoding a TS pre-roll as if it were damage at the sample.
    ok, detail = (True, '') if packaging_ts and '%' in pattern else validate_media(
        pattern, require_video=not audio, thorough=not packaging_ts)
    if not ok:
        raise RuntimeError(detail)
    if job.get('package_requested') and save_type == 'TS':
        if '%' in pattern:
            return finalize_segmented_recording(pattern, job.get('anchor_name', '抖音主播'),
                                                job.get('title', ''), job.get('cover_base'), False,
                                                '异常中断_本段已打包' if job.get('retain_source') else '本段已打包',
                                                repair_tail=bool(job.get('retain_source')),
                                                prepared_segments=job.get('prepared_segments'),
                                                last_segment=job.get('last_segment', -1))
        converted = converts_mp4(pattern, False, repair_tail=bool(job.get('retain_source')))
        return str(converted) if converted else False
    if 'M4A' in save_type:
        # Capture uses fragmented MP4 for crash survival. Publish a conventional
        # faststart M4A only after verification, never overwrite the sole source
        # with a partial remux.
        for source in output_files(pattern):
            temporary = source.with_name(source.stem + '.finalizing.m4a')
            result = subprocess.run(
                ['ffmpeg', '-y', '-i', str(source), '-map', '0:a:0', '-c:a', 'copy',
                 '-movflags', '+faststart', str(temporary)],
                capture_output=True, timeout=600, startupinfo=get_startup_info(os_type),
                creationflags=get_hidden_creationflags(os_type),
            )
            valid, detail = validate_media(temporary, require_video=False)
            if result.returncode or not valid:
                raise RuntimeError(f'M4A 收尾失败，保留录制源文件: {detail}')
            os.replace(temporary, source)
    return True


def can_finalize_recording_job(job: dict) -> bool:
    parent = Path(job['output_pattern']).parent
    if not parent.exists():
        return False
    reserve = float(disk_space_limit) * 1024 ** 3
    if job.get('package_requested') and job['save_type'].upper() == 'TS':
        sources = output_files(job['output_pattern'])
        entries = job.get('prepared_segments') or {}
        if job.get('status') == 'recording':
            # A single remux at a time, without consuming the capture reserve.
            reserve += max((p.stat().st_size for p in sources[:-1]
                            if not prepared_output(p, entries.get(str(p), {}))), default=0)
        else:
            # Final MP4 plus conversions not already cached. Raw stays intact
            # until success, so merely checking a fixed 10GB floor is unsafe.
            reserve += sum(p.stat().st_size for p in sources)
            reserve += sum(p.stat().st_size for p in sources
                           if not prepared_output(p, entries.get(str(p), {})))
    return shutil.disk_usage(parent).free > reserve


def notify_finalization_failure(job: dict) -> None:
    anchor = job.get('anchor_name', '抖音主播')
    try:
        count = sum(1 for p in output_files(job["output_pattern"]) if p.stat().st_size > 0)
        sources = f"原路径仍有 {count} 个非空源文件。" if count else "原路径未找到非空源文件，请先核对存档。"
    except OSError:
        sources = "暂时无法核对源文件。"
    # Do not send raw FFmpeg errors: they may contain signed media URLs.
    accepted = feishu_outbox.enqueue(f'⚠️ {anchor} 录像收尾失败',
        f'**{anchor} 的录像未能完成自动收尾**\n'
        f'已尝试 {job.get("attempts", 0)} 次，自动重试已停止。{sources}\n'
        f'录像位置：{Path(job["output_pattern"]).parent}\n'
        f'会话编号：{job["id"]}\n'
        f'排除磁盘空间或文件问题后，在录制器目录运行：\n'
        f'`.runtime\\Scripts\\python.exe retry_recording.py {job["id"]}`\n'
        '此操作只重新收尾，不会重新开播或中断其他录制。',
        event_id=f'douyin-finalize:{job["id"]}:{job.get("retry_generation", 0)}', event_type='recording_error')
    if not accepted:
        raise RuntimeError('收尾失败提醒尚未入队')


def cleanup_recording_job(job: dict) -> None:
    from src.recording_sessions import cleanup_verified_sources
    cleanup_verified_sources(job)


def converts_m4a(converts_file_path: str, is_original_delete: bool = True) -> None:
    try:
        if os.path.exists(converts_file_path) and os.path.getsize(converts_file_path) > 0:
            output = Path(converts_file_path).with_suffix('.m4a')
            run_ffmpeg_with_progress([
                "ffmpeg", "-i", converts_file_path,
                "-n", "-vn",
                "-c:a", "aac", "-bsf:a", "aac_adtstoasc", "-ab", "320k",
                str(output),
            ], output).check_returncode()
            if is_original_delete:
                time.sleep(1)
                if os.path.exists(converts_file_path):
                    os.remove(converts_file_path)
    except subprocess.TimeoutExpired:
        logger.error(f'M4A转码长时间无进展，保留原文件: {converts_file_path}')
    except subprocess.CalledProcessError as e:
        logger.error(f'Error occurred during conversion: {e}')
    except Exception as e:
        logger.error(f'An unknown error occurred: {e}')


def generate_subtitles(record_name: str, ass_filename: str, sub_format: str = 'srt') -> None:
    index_time = 0
    today = datetime.datetime.now()
    re_datatime = today.strftime('%Y-%m-%d %H:%M:%S')

    def transform_int_to_time(seconds: int) -> str:
        m, s = divmod(seconds, 60)
        h, m = divmod(m, 60)
        return f"{h:02d}:{m:02d}:{s:02d}"

    while True:
        index_time += 1
        txt = str(index_time) + "\n" + transform_int_to_time(index_time) + ',000 --> ' + transform_int_to_time(
            index_time + 1) + ',000' + "\n" + str(re_datatime) + "\n\n"

        with open(f"{ass_filename}.{sub_format.lower()}", 'a', encoding=text_encoding) as f:
            f.write(txt)

        if record_name not in recording:
            return
        time.sleep(1)
        today = datetime.datetime.now()
        re_datatime = today.strftime('%Y-%m-%d %H:%M:%S')


def adjust_max_request() -> None:
    """保留旧入口名，只做有界错误遥测，不调整其它房间的检测节奏。"""
    global error_count
    while True:
        time.sleep(5)
        with max_request_lock:
            error_window.append(error_count)
            del error_window[:-error_window_size]
            error_count = 0


PUSH_CHANNELS = ('微信', '钉钉', '邮箱', 'TG', 'BARK', 'NTFY', 'PUSHPLUS', 'FEISHU')


def enqueue_live_start(url, record_name, title, content):
    channels = [c for c in PUSH_CHANNELS if c in live_status_push.upper()]
    if 'FEISHU' in channels:
        channels.remove('FEISHU')
        channels.append('Robin')
        channels.extend('FEISHU:' + target for target in feishu_outbox.targets())
    event_id = room_event_store.live_event_id(url) or 'live:' + uuid.uuid4().hex
    live_alerts.submit(event_id, dict(record_name=record_name, url=url, title=title, content=content), channels)


def deliver_live_start(item):
    channel = item['channel']
    if channel == 'Robin':
        return notify_robin_async(item['title'], item['content'], 'douyin-live',
                                  event_id=item['event_id'], event_type='live_start')
    if channel.startswith('FEISHU:'):
        target = channel.split(':', 1)[1]
        return feishu_outbox.enqueue_target(item['event_id'], target, item['title'], item['content'])
    return push_message(item['record_name'], item['url'], item['content'], item['title'], channel=channel)


def mark_live_notification(item, stage):
    channel = item['channel'].split(':', 1)[0]
    if stage == 'notification_accepted' and channel in ('FEISHU', 'Robin'):
        stage = 'notification_handoff'
    live_trace.mark(item['event_id'], stage, channel=channel)


live_alerts = LiveAlertQueue(runtime_dir / 'live_start_alerts.sqlite3', deliver_live_start, logger.warning,
                             trace=mark_live_notification)


def push_message(record_name: str, live_url: str, content: str, title: str = "", *,
                 channel: str = "", event_type=None) -> bool:
    msg_title = (title or push_message_title).strip() or "直播间状态更新通知"
    push_functions = {
        '微信': lambda: xizhi(xizhi_api_url, msg_title, content),
        '钉钉': lambda: dingtalk(dingtalk_api_url, content, dingtalk_phone_num, dingtalk_is_atall),
        '邮箱': lambda: send_email(
            email_host, login_email, email_password, sender_email, sender_name,
            to_email, msg_title, content, smtp_port, open_smtp_ssl
        ),
        'TG': lambda: tg_bot(tg_chat_id, tg_token, content),
        'BARK': lambda: bark(
            bark_msg_api, title=msg_title, content=content, level=bark_msg_level, sound=bark_msg_ring
        ),
        'NTFY': lambda: ntfy(
            ntfy_api, title=msg_title, content=content, tags=ntfy_tags, action_url=live_url, email=ntfy_email
        ),
        'PUSHPLUS': lambda: pushplus(pushplus_token, msg_title, content),
        'FEISHU': lambda: {'success': ['queued'] if feishu_outbox.enqueue(msg_title, content, event_type=event_type) else [], 'error': []},
    }

    accepted = True
    for platform, func in push_functions.items():
        if platform in (channel or live_status_push.upper()):
            try:
                result = func()
                accepted = accepted and bool(result['success']) and not result['error']
                if platform == 'FEISHU':
                    print(f'提示信息：[{record_name}] 飞书通知已入队' if result['success']
                          else f'提示信息：[{record_name}] 飞书通知入队失败')
                    continue
                print(f'提示信息：已经将[{record_name}]直播状态消息推送至你的{platform},'
                      f' 成功{len(result["success"])}, 失败{len(result["error"])}')
            except Exception as e:
                accepted = False
                color_obj.print_colored(f"直播消息推送到{platform}失败: {e}", color_obj.RED)
    return accepted


def run_script(command: str, *, timeout_seconds: int = 1800) -> None:
    try:
        # A child can inherit the shell's stdout/stderr handles. Temporary files
        # let us time out waiting for the shell without waiting on those pipes.
        with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
            process = subprocess.Popen(
                command, shell=True, stdout=stdout, stderr=stderr,
                startupinfo=get_startup_info(os_type), creationflags=get_hidden_creationflags(os_type),
                start_new_session=os.name != 'nt',
            )
            try:
                process.wait(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                logger.error(f'录制后自定义脚本超时（{timeout_seconds}秒），正在停止该脚本')
                if os.name == 'nt':
                    # Keep the identities before taskkill: a partial failure may
                    # terminate cmd.exe while leaving the script running.
                    children = []
                    if process.poll() is None:
                        try:
                            children = psutil.Process(process.pid).children(recursive=True)
                        except psutil.NoSuchProcess:
                            pass
                        except psutil.Error as error:
                            logger.warning(f'未能确认自定义脚本的子进程: {error}')
                    if process.poll() is None:
                        try:
                            subprocess.run(
                                ['taskkill.exe', '/PID', str(process.pid), '/T', '/F'],
                                capture_output=True, timeout=5, check=True,
                                creationflags=get_hidden_creationflags(os_type),
                            )
                        except (OSError, subprocess.SubprocessError) as error:
                            logger.warning(f'系统未能停止自定义脚本进程树，尝试逐个停止: {error}')
                            # psutil checks creation time before killing a PID.
                            for child in reversed(children):
                                try:
                                    child.kill()
                                except psutil.NoSuchProcess:
                                    pass
                                except psutil.Error as child_error:
                                    logger.warning(f'未能停止自定义脚本子进程: {child_error}')
                            process.kill()
                else:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    logger.error('未能确认录制后自定义脚本已退出')
            for output in (stdout, stderr):
                output.seek(0)
                decoded = output.read().decode('utf-8', errors='replace')
                if decoded.strip():
                    print(decoded)
    except PermissionError as e:
        logger.error(e)
        logger.error('脚本无执行权限!, 若是Linux环境, 请先执行:chmod +x your_script.sh 授予脚本可执行权限')
    except OSError as e:
        logger.error(e)
        logger.error('Please add `#!/bin/bash` at the beginning of your bash script file.')


def clear_record_info(record_name: str, record_url: str) -> None:
    global monitoring
    recording.discard(record_name)
    live_unrecordable.discard(record_name)
    if record_url in url_comments and record_url in running_list:
        running_list.remove(record_url)
        monitoring -= 1
        color_obj.print_colored(f"[{record_name}]已经从录制列表中移除\n", color_obj.YELLOW)


def direct_download_stream(source_url: str, save_path: str, record_name: str, live_url: str, platform: str) -> bool:
    try:
        with open(save_path, 'wb') as f:
            client = httpx.Client(timeout=None)

            headers = {}
            header_params = get_record_headers(platform, live_url)
            if header_params:
                key, value = header_params.split(":", 1)
                headers[key] = value

            with client.stream('GET', source_url, headers=headers, follow_redirects=True) as response:
                if response.status_code != 200:
                    logger.error(f"请求直播流失败，状态码: {response.status_code}")
                    return False

                downloaded = 0
                chunk_size = 1024 * 16

                for chunk in response.iter_bytes(chunk_size):
                    if live_url in url_comments or exit_recording:
                        color_obj.print_colored(f"[{record_name}]录制时已被注释或请求停止,下载中断", color_obj.YELLOW)
                        clear_record_info(record_name, live_url)
                        return False

                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                print()
                return True
    except Exception as e:
        logger.error(f"FLV下载错误: {e} 发生错误的行数: {e.__traceback__.tb_lineno}")
        return False


def check_subprocess(record_name: str, record_url: str, ffmpeg_command: list, save_type: str,
                     script_command: str | None = None, fallback_command: list | None = None,
                     alternate_source_url: str | None = None,
                     live_title: str = '', cover_base: str | None = None,
                     runtime_metadata: dict[str, Any] | None = None,
                     on_started: Any = None, on_failure: Any = None) -> bool:
    runtime_metadata = dict(runtime_metadata or {})
    trace_event = runtime_metadata.get('trace_event', '')
    history_count, history_url = runtime_metadata.pop('hls_history', (0, ''))
    save_file_path = ffmpeg_command[-1]
    started_at = time.monotonic()
    last_progress_check = started_at
    last_growth_at = started_at
    last_size = 0
    stalled = False
    timeline_error = ''
    is_douyin = is_platform_url(record_url, 'douyin.com')
    timeline_guard = CaptureTimelineGuard() if is_douyin else None
    if timeline_guard:
        # Timestamp warnings are hidden by the upstream error-only log level.
        ffmpeg_command = ffmpeg_command.copy()
        if '-loglevel' in ffmpeg_command:
            ffmpeg_command[ffmpeg_command.index('-loglevel') + 1] = 'warning'
        elif '-v' in ffmpeg_command:
            ffmpeg_command[ffmpeg_command.index('-v') + 1] = 'warning'
        else:
            ffmpeg_command[1:1] = ['-loglevel', 'warning']
    stall_seconds = 60 if is_douyin else 180
    requested_stop = False
    terminate_worker = False
    started_callback_sent = False
    ffmpeg_log_dir = runtime_dir / 'ffmpeg'
    ffmpeg_log_dir.mkdir(parents=True, exist_ok=True)
    log_name = re.sub(r'[^0-9A-Za-z\u4e00-\u9fff_-]+', '_', record_name)[:80]
    log_path = ffmpeg_log_dir / f'{log_name}_{time.time_ns()}.log'
    log_handle = open(log_path, 'ab')
    session_id = None
    capture_command = ffmpeg_command
    if history_url:
        capture_command = ffmpeg_command.copy()
        capture_command[capture_command.index('-i') + 1] = history_url
        capture_command = with_hls_history(capture_command, history_count)
    if trace_event:
        capture_command = capture_command[:1] + ['-progress', 'pipe:1'] + capture_command[1:]
    try:
        session_id = recording_sessions.begin(
            save_file_path, save_type, anchor_name=record_name.split(' ', 1)[-1],
            room_url=record_url, title=live_title, cover_base=cover_base or '',
            package_requested=bool(converts_to_mp4 and save_type == 'TS'),
            delete_origin=bool(delete_origin_file),
        )
        process = subprocess.Popen(
            capture_command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE if trace_event else log_handle,
            stderr=log_handle if trace_event else subprocess.STDOUT,
            startupinfo=get_startup_info(os_type),
            creationflags=get_hidden_creationflags(os_type),
        )
    except Exception as exc:
        log_handle.close()
        if trace_event:
            live_trace.mark(trace_event, 'ffmpeg_spawn_failed', attempt=session_id)
        if session_id:
            recording_sessions.update(session_id, status='failed', last_error=f'FFmpeg 启动失败: {exc}')
        if on_failure:
            on_failure(f'FFmpeg 无法启动：{type(exc).__name__}: {exc}')
        raise
    if trace_event:
        input_url = capture_command[capture_command.index('-i') + 1]
        live_trace.mark(trace_event, 'ffmpeg_started', attempt=session_id,
                        protocol=media_protocol(input_url), history_segments=history_count)
        watch_muxed_media(process.stdout, live_trace, trace_event, session_id)
    try:
        writer_created = psutil.Process(process.pid).create_time()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        writer_created = 0.0
    try:
        recording_sessions.update(session_id, writer_pid=process.pid, writer_created=writer_created)
    except OSError as exc:
        # The pre-spawn manifest already exists. Keep capture running and retain
        # that recovery record if the disk briefly stops accepting writes.
        logger.error(f'保存 FFmpeg PID 失败，起录会话仍保留: {exc}')
    quality_label = str(runtime_metadata.get('requested_quality') or video_record_quality)
    recording_time_list[record_name] = [datetime.datetime.now(), quality_label]
    recording.add(record_name)
    update_room_runtime(
        record_url,
        record_name.split(' ', 1)[-1],
        active=True,
        recording=True,
        unrecordable=False,
        requested_quality=quality_label,
        selected_quality=str(runtime_metadata.get('selected_quality') or ''),
        available_qualities=list(runtime_metadata.get('available_qualities') or []),
        recording_output_pattern=save_file_path,
        recording_save_type=save_type,
        recording_live_title=live_title,
        recording_cover_base=cover_base or '',
        recording_started_at=datetime.datetime.now().astimezone().isoformat(),
        recording_package_requested=bool(converts_to_mp4 and save_type == 'TS' and split_video_by_time),
        recording_delete_origin=bool(delete_origin_file),
    )
    def stop_ffmpeg() -> None:
        try:
            if os.name == 'nt' and process.stdin:
                process.stdin.write(b'q')
                process.stdin.flush()
            else:
                process.send_signal(signal.SIGINT)
            process.wait(timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass

    subs_file_path = save_file_path.rsplit('.', maxsplit=1)[0]
    subs_thread_name = f'subs_{Path(subs_file_path).name}'
    if create_time_file and not split_video_by_time and '音频' not in save_type:
        create_var[subs_thread_name] = threading.Thread(
            target=generate_subtitles, args=(record_name, subs_file_path)
        )
        create_var[subs_thread_name].daemon = True
        create_var[subs_thread_name].start()

    while process.poll() is None:
        gate_stop = capture_stop_requested(runtime_dir, process.pid, writer_created)
        if record_url in url_comments or exit_recording or gate_stop:
            commented = record_url in url_comments
            reason = ("直播地址已被注释，停止录制并结束本房间监控" if commented
                      else "游戏模式暂停录制" if gate_stop else "磁盘空间不足，停止录制但继续监控房间")
            color_obj.print_colored(f"[{record_name}]{reason}", color_obj.YELLOW)
            stop_ffmpeg()
            requested_stop = True
            terminate_worker = bool(commented)
            break  # Every stop shares validation and durable finalization.
        now = time.monotonic()
        if now - last_progress_check >= 5:
            last_progress_check = now
            if timeline_guard:
                timeline_error = timeline_guard.poll(save_file_path, log_path, now)
                if timeline_error:
                    logger.error(f'[{record_name}] {timeline_error}，保留本段并重新取流')
                    stop_ffmpeg()
                    break
            current_size = total_output_size(save_file_path)
            if current_size > last_size:
                last_size = current_size
                last_growth_at = now
                mark_monitor_probe(True, url=record_url, media=True)
                if on_started and not started_callback_sent:
                    on_started()
                    started_callback_sent = True
            elif (now - last_growth_at >= stall_seconds or (
                    is_douyin and now - last_growth_at >= 15
                    and capture_transport_failed(log_path))):
                stalled = True
                logger.error(f'[{record_name}]媒体输出停滞或网络取流失败，停止旧连接并重新检测直播源')
                stop_ffmpeg()
                break
        time.sleep(1)

    return_code = process.returncode
    if process.stdin:
        try:
            process.stdin.close()
        except OSError:
            pass
    log_handle.close()
    # FFmpeg may return zero even after a broken HTTP stream. Read only a bounded
    # tail and never send signed URLs from stderr to notifications.
    network_error = capture_transport_failed(log_path)
    interrupted = not requested_stop and (bool(timeline_error) or stalled or network_error or return_code not in (0, None))
    stop_time = time.strftime('%Y-%m-%d %H:%M:%S')
    require_video = not any(item in save_type.upper() for item in ('MP3', 'M4A', '音频'))
    # Keep reconnection fast; the durable finalizer performs track/tail QA before
    # publishing or deleting sources. Do not block live failover on a long audit.
    media_ok, media_detail = validate_media(save_file_path, require_video=require_video, thorough=False)
    if not media_ok and save_type.upper() == 'TS' and '%' in save_file_path and converts_to_mp4:
        from src.recording_runtime import output_files as capture_output_files
        # A broken last segment must not strand earlier good segments outside
        # the durable finalizer. It will identify and explicitly label gaps.
        media_ok = any(validate_media(path, require_video=True, thorough=False)[0]
                       for path in capture_output_files(save_file_path))
        if media_ok:
            interrupted = True
    # FFmpeg can be stopped by the game gate/watchdog with a non-zero process
    # code after it has already flushed valid media.  The media contract is the
    # source of truth: preserve and package every valid recording, including
    # output stopped by stall detection, instead of stranding healthy segments.
    outcome = classify_recording_outcome(media_ok, stalled)
    if trace_event:
        live_trace.mark(trace_event, 'media_validated', attempt=session_id,
                        result=outcome, exit_code=return_code)
    if outcome != 'invalid':
        if on_started and not started_callback_sent and not interrupted:
            on_started()
            started_callback_sent = True
        if outcome == 'stalled_valid':
            logger.warning(
                f"[{record_name}] FFmpeg 输出停滞，但已有媒体分段验收通过；保留并继续收尾打包"
            )
        if return_code not in (0, None):
            logger.warning(
                f"[{record_name}] FFmpeg 返回码 {return_code}，但全部媒体分段验收通过，继续收尾打包"
            )
        recently_finished.add(record_url)
        stop_reason = ('requested_stop' if requested_stop else 'timestamp_error' if timeline_error else 'stalled' if stalled
                       else 'network_error' if network_error else 'ffmpeg_error' if interrupted else 'stream_ended')
        recording_sessions.finish(session_id, stop_reason, defer_on_error=True,
                                  retain_source=bool(interrupted), exit_code=return_code,
                                  timestamp_guard_detail=timeline_error)
        if interrupted and on_failure:
            on_failure('录制中断：' + ('源流时间戳持续异常' if timeline_error else '媒体输出停滞或网络取流失败' if stalled else '网络拉流异常退出')
                       + '；已有内容保留，正在重新取流续录')
        print(f"\n{record_name} {stop_time} 直播录制完成\n")

        if script_command:
            logger.debug("开始执行脚本命令!")
            if "python" in script_command:
                params = [
                    f'--record_name "{record_name}"',
                    f'--save_file_path "{save_file_path}"',
                    f'--save_type {save_type}',
                    f'--split_video_by_time {split_video_by_time}',
                    f'--converts_to_mp4 {converts_to_mp4}',
                ]
            else:
                params = [
                    f'"{record_name.split(" ", maxsplit=1)[-1]}"',
                    f'"{save_file_path}"',
                    save_type,
                    f'split_video_by_time:{split_video_by_time}',
                    f'converts_to_mp4:{converts_to_mp4}'
                ]
            script_command = script_command.strip() + ' ' + ' '.join(params)
            timeout = config_snapshot.get('录制设置', '自定义脚本超时秒数', 1800)
            try:
                timeout = int(timeout)
                if timeout <= 0:
                    raise ValueError
            except (TypeError, ValueError):
                logger.warning('自定义脚本超时秒数应为正整数，使用默认值1800秒')
                timeout = 1800
            run_script(script_command, timeout_seconds=timeout)
            logger.debug("脚本命令执行结束!")

    else:
        from src.recording_runtime import classify_capture_failure
        failure_kind = classify_capture_failure(log_path)
        recording_sessions.fail_capture(session_id, media_detail, timestamp_guard_detail=timeline_error,
                                       exit_code=return_code, capture_failure_kind=failure_kind)
        if trace_event:
            live_trace.mark(trace_event, 'capture_failure', attempt=session_id, reason=failure_kind)
        reason = timeline_error or ('输出停滞' if stalled else media_detail)
        if return_code not in (0, None):
            reason = f'返回码: {return_code}; {reason}'
        color_obj.print_colored(f"\n{record_name} {stop_time} 直播录制未通过验收,{reason}\n", color_obj.RED)
        if not requested_stop and history_url and not timeline_error:
            # Use the original protocol and FFmpeg defaults once. The failed
            # history attempt has its own manifest and any raw files stay intact.
            normal = ffmpeg_command.copy()
            path = Path(normal[-1])
            normal[-1] = str(path.with_name(f'retry_{uuid.uuid4().hex[:8]}_{path.name}'))
            update_room_runtime(record_url, record_name.split(' ', 1)[-1], recording=False)
            return check_subprocess(record_name, record_url, normal, save_type, script_command,
                                    fallback_command=fallback_command, alternate_source_url=alternate_source_url,
                                    live_title=live_title, cover_base=cover_base,
                                    runtime_metadata=runtime_metadata, on_started=on_started, on_failure=on_failure)
        if not requested_stop and not timeline_error and alternate_source_url and (time.monotonic() - started_at < 90 or not media_ok):
            alternate_command = ffmpeg_command.copy()
            previous_path = Path(alternate_command[-1])
            alternate_command[-1] = str(previous_path.with_name(f'retry_{uuid.uuid4().hex[:8]}_{previous_path.name}'))
            try:
                input_index = alternate_command.index('-i') + 1
                previous_source = alternate_command[input_index]
                alternate_command[input_index] = alternate_source_url
            except (ValueError, IndexError):
                logger.error("抖音备用流切换失败：FFmpeg 命令中没有找到输入地址")
            else:
                previous_protocol = urllib.parse.urlparse(previous_source).path.rsplit('.', 1)[-1].upper()
                alternate_protocol = urllib.parse.urlparse(alternate_source_url).path.rsplit('.', 1)[-1].upper()
                logger.warning(
                    f"主直播流未能正常录制，立即切换备用协议重试："
                    f"{previous_protocol} -> {alternate_protocol}"
                )
                update_room_runtime(record_url, record_name.split(' ', 1)[-1], recording=False)
                return check_subprocess(
                    record_name,
                    record_url,
                    alternate_command,
                    save_type,
                    script_command,
                    live_title=live_title,
                    cover_base=cover_base,
                    runtime_metadata=runtime_metadata,
                    on_started=on_started,
                    on_failure=on_failure,
                )

        if not requested_stop and fallback_command and (time.monotonic() - started_at < 90 or not media_ok):
            logger.warning("VR视频流未能正常封装，自动切换为音频保底录制")
            update_room_runtime(record_url, record_name.split(' ', 1)[-1], recording=False)
            return check_subprocess(
                record_name,
                record_url,
                fallback_command,
                "M4A音频",
                script_command,
                runtime_metadata=runtime_metadata,
                on_started=on_started,
                on_failure=on_failure,
            )

        if on_failure and not requested_stop:
            on_failure(f'FFmpeg 录制未通过验收：{reason}')

    recording.discard(record_name)
    recording_time_list.pop(record_name, None)
    update_room_runtime(record_url, record_name.split(' ', 1)[-1], recording=False)
    if history_url:
        original = ffmpeg_command[ffmpeg_command.index('-i') + 1]
        if original != history_url:
            alternate_source_url = original
    if outcome != 'invalid' and interrupted and alternate_source_url and not timeline_error:
        alternate = ffmpeg_command.copy()
        alternate[alternate.index('-i') + 1] = alternate_source_url
        path = Path(alternate[-1])
        alternate[-1] = str(path.with_name(f'retry_{uuid.uuid4().hex[:8]}_{path.name}'))
        logger.warning(f'[{record_name}] 保留已录内容，立即切换备用协议续录')
        return check_subprocess(record_name, record_url, alternate, save_type,
                                script_command, live_title=live_title, cover_base=cover_base,
                                runtime_metadata=runtime_metadata, on_started=on_started, on_failure=on_failure)
    if terminate_worker:
        clear_record_info(record_name, record_url)
    return terminate_worker


def clean_name(input_text):
    cleaned_name = re.sub(rstr, "_", input_text.strip()).strip('_')
    cleaned_name = cleaned_name.replace("（", "(").replace("）", ")")
    if clean_emoji:
        cleaned_name = utils.remove_emojis(cleaned_name, '_').strip('_')
    return cleaned_name or '空白昵称'


def recording_timestamp() -> str:
    """Collision-resistant local timestamp used in recording filenames."""
    return datetime.datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")[:-3]


def get_quality_code(qn):
    QUALITY_MAPPING = {
        "原画": "OD",
        "蓝光": "BD",
        "超清": "UHD",
        "高清": "HD",
        "标清": "SD",
        "流畅": "LD"
    }
    return QUALITY_MAPPING.get(qn)


def get_record_headers(platform, live_url):
    live_domain = '/'.join(live_url.split('/')[0:3])
    record_headers = {
        'PandaTV': 'origin:https://www.pandalive.co.kr',
        'WinkTV': 'origin:https://www.winktv.co.kr',
        'PopkonTV': 'origin:https://www.popkontv.com',
        'FlexTV': 'origin:https://www.flextv.co.kr',
        '千度热播': 'referer:https://qiandurebo.com',
        '17Live': 'referer:https://17.live/en/live/6302408',
        '浪Live': 'referer:https://www.lang.live',
        'shopee': f'origin:{live_domain}',
        'Blued直播': 'referer:https://app.blued.cn'
    }
    return record_headers.get(platform)


def is_flv_preferred_platform(link):
    return any(i in link for i in ["douyin", "tiktok"])


def select_source_url(link, stream_info):
    if stream_info.get('vr_stream'):
        # 抖音VR/全景的FLV端点经常不可解码；HLS是上游项目已验证的稳定入口。
        return stream_info.get('m3u8_url') or stream_info.get('record_url') or stream_info.get('flv_url')

    if is_flv_preferred_platform(link):
        codec = utils.get_query_params(stream_info.get('flv_url'), "codec")
        if codec and codec[0] == 'h265':
            logger.warning("FLV is not supported for h265 codec, use HLS source instead")
        else:
            return stream_info.get('flv_url')

    return stream_info.get('record_url')


def select_source_candidates(link, stream_info):
    """Return the preferred source followed by safe protocol fallbacks."""
    primary = select_source_url(link, stream_info)
    if stream_info.get('vr_stream'):
        # VR already has a purpose-built audio fallback.  Its FLV endpoint is
        # the known incompatible source, so never cycle back to it.
        return [primary] if primary else []
    if not is_flv_preferred_platform(link):
        return [primary] if primary else []

    candidates = [primary]
    candidates.extend(stream_info.get('record_url_candidates') or [])
    candidates.extend((stream_info.get('flv_url'), stream_info.get('m3u8_url')))

    # FFmpeg cannot remux Douyin H.265 carried by the FLV endpoint.  Do not
    # reintroduce that known-bad URL as a fallback after HLS was selected.
    flv_url = stream_info.get('flv_url')
    flv_codec = utils.get_query_params(flv_url, "codec") if flv_url else []
    if flv_codec and flv_codec[0] == 'h265':
        candidates = [url for url in candidates if url != flv_url]

    return list(dict.fromkeys(url for url in candidates if url))


def get_fast_retry_delay(failure_count: int, maximum: int) -> int:
    """Short exponential retry used only while a room is confirmed live."""
    return min(max(1, int(maximum)), 3 * (2 ** min(max(0, failure_count - 1), 5)))


def start_record(url_data: tuple, count_variable: int = -1) -> None:
    global error_count

    while True:
        try:
            record_finished = False
            run_once = False
            start_pushed = False
            last_confirmed_offline = None
            traced_event = ''
            unrecordable_failures = 0
            recording_attempt_failures = 0
            fast_retry_requested = False
            recording_failure_pushed = False
            cover_saved_for_live = False
            current_cover_base = None
            new_record_url = ''
            count_time = time.time()
            retry = 0
            record_quality_zh, record_url, anchor_name = url_data
            is_douyin = is_platform_url(record_url, 'douyin.com')
            record_quality = get_quality_code(record_quality_zh)
            proxy_address = proxy_addr
            platform = '未知平台'
            live_domain = '/'.join(record_url.split('/')[0:3])

            def describe_recording_failure(reason: str, detail: str = '') -> str:
                reason_text = {
                    'mobile_reflow_missing_ids': '手机端直播缺少必要的房间参数',
                    'mobile_reflow_request_failed': '手机端取流接口请求失败',
                    'mobile_reflow_no_media_parsed': '手机端接口未返回可用的视频流',
                    'mobile_only_no_media': '手机端接口未返回可用的视频流',
                    'missing_media_url': '直播中但没有取得媒体地址',
                }.get(reason, '直播中但录制没有成功启动')
                safe_detail = str(detail or '').replace('\n', ' ').strip()
                if safe_detail:
                    reason_text += f'（{safe_detail[:240]}）'
                return reason_text

            def notify_recording_failure(reason_text: str) -> None:
                nonlocal recording_failure_pushed, recording_attempt_failures, fast_retry_requested
                recording_attempt_failures += 1
                fast_retry_requested = True
                if recording_failure_pushed:
                    return
                content = (
                    f'**⚠️ {anchor_name} ' + ('录制异常中断' if reason_text.startswith('录制中断：')
                                             else '已开播，但录制没有成功启动') + '**\n'
                    f'原因：{reason_text}\n'
                    f'时间：{datetime.datetime.today().strftime("%Y-%m-%d %H:%M:%S")}\n'
                    f'[打开直播间]({record_url})\n\n'
                    '程序会继续自动重试；持续失败期间不重复提醒，恢复后再次失败会重新提醒。'
                )
                def deliver_failure():
                    nonlocal recording_failure_pushed
                    if not push_message(f'序号{count_variable} {anchor_name}', record_url, content,
                                        f'⚠️ {anchor_name} ' + ('录制异常中断' if reason_text.startswith('录制中断：') else '录制未启动'),
                                        event_type='recording_error'):
                        recording_failure_pushed = False
                # Reserve before launching; failed enqueue releases the slot.
                # Once durable, the outbox (not this boolean) owns delivery.
                recording_failure_pushed = True
                threading.Thread(target=deliver_failure, daemon=True).start()

            def notify_recording_started() -> None:
                nonlocal recording_failure_pushed, recording_attempt_failures, fast_retry_requested
                recording_attempt_failures = 0
                fast_retry_requested = False
                if not recording_failure_pushed:
                    return
                content = (
                    f'**✅ {anchor_name} 已重新启动录制进程**\n'
                    f'恢复时间：{datetime.datetime.today().strftime("%Y-%m-%d %H:%M:%S")}\n'
                    f'[打开直播间]({record_url})'
                )
                threading.Thread(
                    target=push_message,
                    args=(f'序号{count_variable} {anchor_name}', record_url, content,
                          f'✅ {anchor_name} 录制已恢复'),
                    daemon=True,
                ).start()
                recording_failure_pushed = False

            if proxy_addr:
                proxy_address = None
                for platform in enable_proxy_platform_list:
                    if platform and platform.strip() in record_url:
                        proxy_address = proxy_addr
                        break

            if not proxy_address:
                if extra_enable_proxy_platform_list:
                    for pt in extra_enable_proxy_platform_list:
                        if pt and pt.strip() in record_url:
                            proxy_address = proxy_addr_bak or None

            # print(f'\r代理地址:{proxy_address}')
            # print(f'\r全局代理:{global_proxy}')
            while True:
                try:
                    fast_retry_requested = False
                    port_info = []
                    probe_started_at = time.time()
                    if is_douyin:
                        platform = '抖音直播'
                        with semaphore:
                            if not is_platform_url(record_url, 'v.douyin.com') and '/user/' not in record_url:
                                json_data = asyncio.run(spider.get_douyin_web_stream_data(
                                    url=record_url,
                                    proxy_addr=proxy_address,
                                    cookies=dy_cookie))
                            else:
                                json_data = asyncio.run(spider.get_douyin_app_stream_data(
                                    url=record_url,
                                    proxy_addr=proxy_address,
                                    cookies=dy_cookie))
                            state_received_at = time.time()
                            port_info = asyncio.run(
                                stream.get_douyin_stream_url(json_data, record_quality, proxy_address))
                            source_received_at = time.time()

                    elif record_url.find("https://www.tiktok.com/") > -1:
                        platform = 'TikTok直播'
                        with semaphore:
                            if global_proxy or proxy_address:
                                json_data = asyncio.run(spider.get_tiktok_stream_data(
                                    url=record_url,
                                    proxy_addr=proxy_address,
                                    cookies=tiktok_cookie))
                                port_info = asyncio.run(
                                    stream.get_tiktok_stream_url(json_data, record_quality, proxy_address))
                            else:
                                logger.error("错误信息: 网络异常，请检查网络是否能正常访问TikTok平台")

                    elif record_url.find("https://live.kuaishou.com/") > -1:
                        platform = '快手直播'
                        with semaphore:
                            json_data = asyncio.run(spider.get_kuaishou_stream_data(
                                url=record_url,
                                proxy_addr=proxy_address,
                                cookies=ks_cookie))
                            port_info = asyncio.run(stream.get_kuaishou_stream_url(json_data, record_quality))

                    elif record_url.find("https://www.huya.com/") > -1:
                        platform = '虎牙直播'
                        with semaphore:
                            if record_quality not in ['OD', 'BD', 'UHD']:
                                json_data = asyncio.run(spider.get_huya_stream_data(
                                    url=record_url,
                                    proxy_addr=proxy_address,
                                    cookies=hy_cookie))
                                port_info = asyncio.run(stream.get_huya_stream_url(json_data, record_quality))
                            else:
                                port_info = asyncio.run(spider.get_huya_app_stream_url(
                                    url=record_url,
                                    proxy_addr=proxy_address,
                                    cookies=hy_cookie
                                ))

                    elif record_url.find("https://www.douyu.com/") > -1:
                        platform = '斗鱼直播'
                        with semaphore:
                            json_data = asyncio.run(spider.get_douyu_info_data(
                                url=record_url, proxy_addr=proxy_address, cookies=douyu_cookie))
                            port_info = asyncio.run(stream.get_douyu_stream_url(
                                json_data, video_quality=record_quality, cookies=douyu_cookie, proxy_addr=proxy_address
                            ))

                    elif record_url.find("https://www.yy.com/") > -1:
                        platform = 'YY直播'
                        with semaphore:
                            json_data = asyncio.run(spider.get_yy_stream_data(
                                url=record_url, proxy_addr=proxy_address, cookies=yy_cookie))
                            port_info = asyncio.run(stream.get_yy_stream_url(json_data))

                    elif record_url.find("https://live.bilibili.com/") > -1:
                        platform = 'B站直播'
                        with semaphore:
                            json_data = asyncio.run(spider.get_bilibili_room_info(
                                url=record_url, proxy_addr=proxy_address, cookies=bili_cookie))
                            port_info = asyncio.run(stream.get_bilibili_stream_url(
                                json_data, video_quality=record_quality, cookies=bili_cookie, proxy_addr=proxy_address))

                    elif record_url.find("http://xhslink.com/") > -1 or \
                            record_url.find("https://www.xiaohongshu.com/") > -1:
                        platform = '小红书直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_xhs_stream_url(
                                record_url, proxy_addr=proxy_address, cookies=xhs_cookie))
                            retry += 1

                    elif record_url.find("www.bigo.tv/") > -1 or record_url.find("slink.bigovideo.tv/") > -1:
                        platform = 'Bigo直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_bigo_stream_url(
                                record_url, proxy_addr=proxy_address, cookies=bigo_cookie))

                    elif record_url.find("https://app.blued.cn/") > -1:
                        platform = 'Blued直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_blued_stream_url(
                                record_url, proxy_addr=proxy_address, cookies=blued_cookie))

                    elif record_url.find("sooplive.co.kr/") > -1 or record_url.find("sooplive.com/") > -1:
                        platform = 'SOOP'
                        with semaphore:
                            if global_proxy or proxy_address:
                                json_data = asyncio.run(spider.get_sooplive_stream_data(
                                    url=record_url, proxy_addr=proxy_address,
                                    cookies=sooplive_cookie,
                                    username=sooplive_username,
                                    password=sooplive_password
                                ))
                                if json_data and json_data.get('new_cookies'):
                                    utils.update_config(
                                        config_file, 'Cookie', 'sooplive_cookie', json_data['new_cookies']
                                    )
                                port_info = asyncio.run(stream.get_stream_url(json_data, record_quality, spec=True))
                            else:
                                logger.error("错误信息: 网络异常，请检查本网络是否能正常访问SOOP平台")

                    elif record_url.find("cc.163.com/") > -1:
                        platform = '网易CC直播'
                        with semaphore:
                            json_data = asyncio.run(spider.get_netease_stream_data(
                                url=record_url, cookies=netease_cookie))
                            port_info = asyncio.run(stream.get_netease_stream_url(json_data, record_quality))

                    elif record_url.find("qiandurebo.com/") > -1:
                        platform = '千度热播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_qiandurebo_stream_data(
                                url=record_url, proxy_addr=proxy_address, cookies=qiandurebo_cookie))

                    elif record_url.find("www.pandalive.co.kr/") > -1:
                        platform = 'PandaTV'
                        with semaphore:
                            if global_proxy or proxy_address:
                                json_data = asyncio.run(spider.get_pandatv_stream_data(
                                    url=record_url,
                                    proxy_addr=proxy_address,
                                    cookies=pandatv_cookie
                                ))
                                port_info = asyncio.run(stream.get_stream_url(json_data, record_quality, spec=True))
                            else:
                                logger.error("错误信息: 网络异常，请检查本网络是否能正常访问PandaTV直播平台")

                    elif record_url.find("fm.missevan.com/") > -1:
                        platform = '猫耳FM直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_maoerfm_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=maoerfm_cookie))

                    elif record_url.find("www.winktv.co.kr/") > -1:
                        platform = 'WinkTV'
                        with semaphore:
                            if global_proxy or proxy_address:
                                json_data = asyncio.run(spider.get_winktv_stream_data(
                                    url=record_url,
                                    proxy_addr=proxy_address,
                                    cookies=winktv_cookie))
                                port_info = asyncio.run(stream.get_stream_url(json_data, record_quality, spec=True))
                            else:
                                logger.error("错误信息: 网络异常，请检查本网络是否能正常访问WinkTV直播平台")

                    elif record_url.find("www.flextv.co.kr/") > -1 or record_url.find("www.ttinglive.com/") > -1:
                        platform = 'FlexTV'
                        with semaphore:
                            if global_proxy or proxy_address:
                                json_data = asyncio.run(spider.get_flextv_stream_data(
                                    url=record_url,
                                    proxy_addr=proxy_address,
                                    cookies=flextv_cookie,
                                    username=flextv_username,
                                    password=flextv_password
                                ))
                                if json_data and json_data.get('new_cookies'):
                                    utils.update_config(
                                        config_file, 'Cookie', 'flextv_cookie', json_data['new_cookies']
                                    )
                                if 'play_url_list' in json_data:
                                    port_info = asyncio.run(stream.get_stream_url(json_data, record_quality, spec=True))
                                else:
                                    port_info = json_data
                            else:
                                logger.error("错误信息: 网络异常，请检查本网络是否能正常访问FlexTV直播平台")

                    elif record_url.find("look.163.com/") > -1:
                        platform = 'Look直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_looklive_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=look_cookie
                            ))

                    elif record_url.find("www.popkontv.com/") > -1:
                        platform = 'PopkonTV'
                        with semaphore:
                            if global_proxy or proxy_address:
                                port_info = asyncio.run(spider.get_popkontv_stream_url(
                                    url=record_url,
                                    proxy_addr=proxy_address,
                                    access_token=popkontv_access_token,
                                    username=popkontv_username,
                                    password=popkontv_password,
                                    partner_code=popkontv_partner_code
                                ))
                                if port_info and port_info.get('new_token'):
                                    utils.update_config(
                                        file_path=config_file, section='Authorization', key='popkontv_token',
                                        new_value=port_info['new_token']
                                    )

                            else:
                                logger.error("错误信息: 网络异常，请检查本网络是否能正常访问PopkonTV直播平台")

                    elif record_url.find("twitcasting.tv/") > -1:
                        platform = 'TwitCasting'
                        with semaphore:
                            json_data = asyncio.run(spider.get_twitcasting_stream_url(
                                url=record_url,
                                proxy_addr=proxy_address,
                                cookies=twitcasting_cookie,
                                account_type=twitcasting_account_type,
                                username=twitcasting_username,
                                password=twitcasting_password
                            ))
                            port_info = asyncio.run(stream.get_stream_url(json_data, record_quality, spec=False))

                            if port_info and port_info.get('new_cookies'):
                                utils.update_config(
                                    file_path=config_file, section='Cookie', key='twitcasting_cookie',
                                    new_value=port_info['new_cookies']
                                )

                    elif record_url.find("live.baidu.com/") > -1:
                        platform = '百度直播'
                        with semaphore:
                            json_data = asyncio.run(spider.get_baidu_stream_data(
                                url=record_url,
                                proxy_addr=proxy_address,
                                cookies=baidu_cookie))
                            port_info = asyncio.run(stream.get_stream_url(json_data, record_quality))

                    elif record_url.find("weibo.com/") > -1:
                        platform = '微博直播'
                        with semaphore:
                            json_data = asyncio.run(spider.get_weibo_stream_data(
                                url=record_url, proxy_addr=proxy_address, cookies=weibo_cookie))
                            port_info = asyncio.run(stream.get_stream_url(
                                json_data, record_quality, hls_extra_key='m3u8_url'))

                    elif record_url.find("kugou.com/") > -1:
                        platform = '酷狗直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_kugou_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=kugou_cookie))

                    elif record_url.find("www.twitch.tv/") > -1:
                        platform = 'TwitchTV'
                        with semaphore:
                            if global_proxy or proxy_address:
                                json_data = asyncio.run(spider.get_twitchtv_stream_data(
                                    url=record_url,
                                    proxy_addr=proxy_address,
                                    cookies=twitch_cookie
                                ))
                                port_info = asyncio.run(stream.get_stream_url(json_data, record_quality, spec=True))
                            else:
                                logger.error("错误信息: 网络异常，请检查本网络是否能正常访问TwitchTV直播平台")

                    elif record_url.find("www.liveme.com/") > -1:
                        if global_proxy or proxy_address:
                            platform = 'LiveMe'
                            with semaphore:
                                port_info = asyncio.run(spider.get_liveme_stream_url(
                                    url=record_url, proxy_addr=proxy_address, cookies=liveme_cookie))
                        else:
                            logger.error("错误信息: 网络异常，请检查本网络是否能正常访问LiveMe直播平台")

                    elif record_url.find("www.huajiao.com/") > -1:
                        platform = '花椒直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_huajiao_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=huajiao_cookie))

                    elif record_url.find("7u66.com/") > -1:
                        platform = '流星直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_liuxing_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=liuxing_cookie))

                    elif record_url.find("showroom-live.com/") > -1:
                        platform = 'ShowRoom'
                        with semaphore:
                            json_data = asyncio.run(spider.get_showroom_stream_data(
                                url=record_url, proxy_addr=proxy_address, cookies=showroom_cookie))
                            port_info = asyncio.run(stream.get_stream_url(json_data, record_quality, spec=True))

                    elif record_url.find("live.acfun.cn/") > -1 or record_url.find("m.acfun.cn/") > -1:
                        platform = 'Acfun'
                        with semaphore:
                            json_data = asyncio.run(spider.get_acfun_stream_data(
                                url=record_url, proxy_addr=proxy_address, cookies=acfun_cookie))
                            port_info = asyncio.run(stream.get_stream_url(
                                json_data, record_quality, url_type='flv', flv_extra_key='url'))

                    elif record_url.find("live.tlclw.com/") > -1:
                        platform = '畅聊直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_changliao_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=changliao_cookie))

                    elif record_url.find("ybw1666.com/") > -1:
                        platform = '音播直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_yinbo_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=yinbo_cookie))

                    elif record_url.find("www.inke.cn/") > -1:
                        platform = '映客直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_yingke_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=yingke_cookie))

                    elif record_url.find("www.zhihu.com/") > -1:
                        platform = '知乎直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_zhihu_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=zhihu_cookie))

                    elif record_url.find("chzzk.naver.com/") > -1:
                        platform = 'CHZZK'
                        with semaphore:
                            json_data = asyncio.run(spider.get_chzzk_stream_data(
                                url=record_url, proxy_addr=proxy_address, cookies=chzzk_cookie))
                            port_info = asyncio.run(stream.get_stream_url(json_data, record_quality, spec=True))

                    elif record_url.find("www.haixiutv.com/") > -1:
                        platform = '嗨秀直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_haixiu_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=haixiu_cookie))

                    elif record_url.find("vvxqiu.com/") > -1:
                        platform = 'VV星球'
                        with semaphore:
                            port_info = asyncio.run(spider.get_vvxqiu_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=vvxqiu_cookie))

                    elif record_url.find("17.live/") > -1:
                        platform = '17Live'
                        with semaphore:
                            port_info = asyncio.run(spider.get_17live_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=yiqilive_cookie))

                    elif record_url.find("www.lang.live/") > -1:
                        platform = '浪Live'
                        with semaphore:
                            port_info = asyncio.run(spider.get_langlive_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=langlive_cookie))

                    elif record_url.find("m.pp.weimipopo.com/") > -1:
                        platform = '漂漂直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_pplive_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=pplive_cookie))

                    elif record_url.find(".6.cn/") > -1:
                        platform = '六间房直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_6room_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=six_room_cookie))

                    elif record_url.find("lehaitv.com/") > -1:
                        platform = '乐嗨直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_haixiu_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=lehaitv_cookie))

                    elif record_url.find("h.catshow168.com/") > -1:
                        platform = '花猫直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_pplive_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=huamao_cookie))

                    elif record_url.find("live.shopee") > -1 or record_url.find("shp.ee/") > -1:
                        platform = 'shopee'
                        with semaphore:
                            port_info = asyncio.run(spider.get_shopee_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=shopee_cookie))
                            if port_info.get('uid'):
                                new_record_url = record_url.split('?')[0] + '?' + str(port_info['uid'])

                    elif record_url.find("www.youtube.com/") > -1 or record_url.find("youtu.be/") > -1:
                        platform = 'Youtube'
                        with semaphore:
                            json_data = asyncio.run(spider.get_youtube_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=youtube_cookie))
                            port_info = asyncio.run(stream.get_stream_url(json_data, record_quality, spec=True))

                    elif record_url.find("tb.cn") > -1:
                        platform = '淘宝直播'
                        with semaphore:
                            json_data = asyncio.run(spider.get_taobao_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=taobao_cookie))
                            port_info = asyncio.run(stream.get_stream_url(
                                json_data, record_quality,
                                url_type='all', hls_extra_key='hlsUrl', flv_extra_key='flvUrl'
                            ))

                    elif record_url.find("3.cn") > -1 or record_url.find("m.jd.com") > -1:
                        platform = '京东直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_jd_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=jd_cookie))

                    elif record_url.find("faceit.com/") > -1:
                        platform = 'faceit'
                        with semaphore:
                            if global_proxy or proxy_address:
                                with semaphore:
                                    json_data = asyncio.run(spider.get_faceit_stream_data(
                                        url=record_url, proxy_addr=proxy_address, cookies=faceit_cookie))
                                    port_info = asyncio.run(stream.get_stream_url(json_data, record_quality, spec=True))
                            else:
                                logger.error("错误信息: 网络异常，请检查本网络是否能正常访问faceit直播平台")

                    elif record_url.find("www.miguvideo.com") > -1 or record_url.find("m.miguvideo.com") > -1:
                        platform = '咪咕直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_migu_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=migu_cookie))

                    elif record_url.find("show.lailianjie.com") > -1:
                        platform = '连接直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_lianjie_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=lianjie_cookie))

                    elif record_url.find("www.imkktv.com") > -1:
                        platform = '来秀直播'
                        with semaphore:
                            port_info = asyncio.run(spider.get_laixiu_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=laixiu_cookie))

                    elif record_url.find("www.picarto.tv") > -1:
                        platform = 'Picarto'
                        with semaphore:
                            port_info = asyncio.run(spider.get_picarto_stream_url(
                                url=record_url, proxy_addr=proxy_address, cookies=picarto_cookie))

                    elif record_url.find(".m3u8") > -1 or record_url.find(".flv") > -1:
                        platform = '自定义录制直播'
                        port_info = {
                            "anchor_name": platform + '_' + str(uuid.uuid4())[:8],
                            "is_live": True,
                            "record_url": record_url,
                        }
                        if '.flv' in record_url:
                            port_info['flv_url'] = record_url
                        else:
                            port_info['m3u8_url'] = record_url

                    else:
                        logger.error(f'{record_url} {platform}直播地址')
                        return

                    if anchor_name:
                        if '主播:' in anchor_name:
                            anchor_split: list = anchor_name.split('主播:')
                            if len(anchor_split) > 1 and anchor_split[1].strip():
                                anchor_name = anchor_split[1].strip()
                            else:
                                anchor_name = port_info.get("anchor_name", '')
                    else:
                        anchor_name = port_info.get("anchor_name", '')

                    if not port_info.get("anchor_name", ''):
                        mark_monitor_probe(False, f'{platform}直播间信息获取失败', url=record_url)
                        print(f'序号{count_variable} 网址内容获取失败,进行重试中...获取失败的地址是:{url_data}')
                        with max_request_lock:
                            error_count += 1
                            error_window.append(1)
                    else:
                        mark_monitor_probe(True, url=record_url)
                        anchor_name = clean_name(anchor_name)
                        record_name = f'序号{count_variable} {anchor_name}'

                        if record_url in url_comments:
                            print(f"[{anchor_name}]已被注释,本条线程将会退出")
                            clear_record_info(record_name, record_url)
                            return

                        if not url_data[-1] and run_once is False:
                            if new_record_url:
                                need_update_line_list.append(
                                    f'{record_url}|{new_record_url},主播: {anchor_name.strip()}')
                                not_record_list.append(new_record_url)
                            else:
                                need_update_line_list.append(f'{record_url}|{record_url},主播: {anchor_name.strip()}')
                            run_once = True

                        push_at = datetime.datetime.today().strftime('%Y-%m-%d %H:%M:%S')
                        if port_info['is_live'] is False:
                            if platform == '抖音直播' and port_info.get('offline_confirmed'):
                                last_confirmed_offline = time.monotonic()
                            print(f"\r{record_name} 等待直播... ")
                            live_unrecordable.discard(record_name)
                            unrecordable_failures = 0
                            recording_failure_pushed = False
                            update_room_runtime(record_url, anchor_name, active=False)
                            cover_saved_for_live = False

                            if start_pushed:
                                if over_show_push:
                                    push_content = "**[主播] 下播了**\n平台：抖音\n时间：[时间]"
                                    if over_push_message_text:
                                        push_content = over_push_message_text

                                    push_content = (push_content.replace('[主播]', anchor_name)
                                                    .replace('[直播间名称]', record_name)
                                                    .replace('[时间]', push_at))
                                    threading.Thread(
                                        target=push_message,
                                        args=(record_name, record_url, push_content.replace(r'\n', '\n'),
                                              f'⚫ {anchor_name} 下播了'),
                                        daemon=True
                                    ).start()
                                start_pushed = False

                        else:
                            history_eligible = (last_confirmed_offline is not None
                                                and time.monotonic() - last_confirmed_offline <= 180)
                            last_confirmed_offline = None
                            content = f"\r{record_name} 正在直播中..."
                            print(content)
                            update_room_runtime(
                                record_url,
                                anchor_name,
                                active=True,
                                title=str(port_info.get('title') or ''),
                            )
                            trace_event = room_event_store.live_event_id(record_url) if platform == '抖音直播' else ''
                            if trace_event and trace_event != traced_event:
                                traced_event = trace_event
                                start = platform_start(json_data.get('live_start_time') or json_data.get('start_time'),
                                                       state_received_at)
                                live_trace.mark(trace_event, 'detection_probe_started', at=probe_started_at)
                                live_trace.mark(trace_event, 'detected', at=state_received_at,
                                                platform_start_ts=start, fresh_transition=history_eligible)

                            if live_status_push and not start_pushed:
                                if begin_show_push:
                                    push_content = "**[主播] 开播了**\n标题：[直播标题]\n平台：抖音\n开播时间：[时间]\n[打开直播间]([链接])"
                                    if begin_push_message_text:
                                        push_content = begin_push_message_text

                                    push_content = (push_content.replace('[主播]', anchor_name)
                                                    .replace('[直播间名称]', record_name)
                                                    .replace('[直播标题]', str(port_info.get('title') or '未提供标题'))
                                                    .replace('[时间]', push_at)
                                                    .replace('[链接]', record_url))
                                    enqueue_live_start(record_url, record_name, f'🔴 {anchor_name} 开播了',
                                                       push_content.replace(r'\n', '\n'))
                                start_pushed = True

                            if port_info.get('unrecordable'):
                                unrecordable_failures += 1
                                live_unrecordable.add(record_name)
                                update_room_runtime(
                                    record_url,
                                    anchor_name,
                                    recording=False,
                                    unrecordable=True,
                                )
                                unrecordable_reason = port_info.get('unrecordable_reason')
                                unrecordable_detail = port_info.get('unrecordable_detail') or ''
                                if unrecordable_failures >= 2 and not (disable_record or exit_recording):
                                    notify_recording_failure(describe_recording_failure(
                                        str(unrecordable_reason or ''), unrecordable_detail
                                    ))
                                if unrecordable_reason == 'mobile_reflow_missing_ids':
                                    print(f"\r{record_name} 检测到手机端特殊直播，但{unrecordable_detail}，"
                                          f"无法调用手机端接口，稍后自动重试")
                                elif unrecordable_reason == 'mobile_reflow_request_failed':
                                    print(f"\r{record_name} 手机端接口请求失败（{unrecordable_detail}），稍后自动重试")
                                elif unrecordable_reason in ('mobile_reflow_no_media_parsed', 'mobile_only_no_media'):
                                    detail_suffix = f"（{unrecordable_detail}）" if unrecordable_detail else ""
                                    print(f"\r{record_name} 手机端接口已返回但未解析出媒体地址{detail_suffix}，"
                                          f"稍后自动重试；已保留诊断样本，不代表必须更换Cookie")
                                else:
                                    print(f"\r{record_name} 直播中但暂未取得媒体地址，稍后自动重试")
                                retry_delay = get_fast_retry_delay(unrecordable_failures, push_check_seconds)
                                logger.warning(
                                    f"{anchor_name} 已确认开播但尚未取得媒体地址，"
                                    f"{retry_delay} 秒后重新取流（第 {unrecordable_failures} 次）"
                                )
                                time.sleep(retry_delay)
                                continue

                            unrecordable_failures = 0

                            if disable_record or exit_recording:
                                update_room_runtime(record_url, anchor_name, recording=False, unrecordable=False)
                                time.sleep(push_check_seconds)
                                continue

                            source_candidates = select_source_candidates(record_url, port_info)
                            real_url = source_candidates[0] if source_candidates else None
                            alternate_source_url = source_candidates[1] if len(source_candidates) > 1 else None
                            selected_quality_key = str(port_info.get('selected_quality_key') or '')
                            available_quality_keys = port_info.get('available_quality_keys') or []
                            runtime_metadata = {
                                'requested_quality': record_quality_zh,
                                'selected_quality': selected_quality_key,
                                'available_qualities': available_quality_keys,
                            }
                            if trace_event:
                                live_trace.mark(trace_event, 'stream_resolved', at=source_received_at,
                                                available=bool(real_url), protocol=media_protocol(real_url),
                                                quality=selected_quality_key)
                                runtime_metadata['trace_event'] = trace_event
                                if history_eligible:
                                    count = history_segments(config_snapshot.get('录制设置', '开播HLS回补分段数', 0))
                                    hls = port_info.get('m3u8_url')
                                    if (count and media_protocol(hls) == 'hls' and
                                            (hls == real_url or (selected_quality_key and not port_info.get('vr_stream')))):
                                        runtime_metadata['hls_history'] = (count, hls)
                            if selected_quality_key:
                                available_quality_text = (
                                    ','.join(map(str, available_quality_keys)) or selected_quality_key
                                )
                                logger.info(
                                    f"{anchor_name} 抖音取流档位: selected={selected_quality_key} "
                                    f"requested={record_quality_zh} available={available_quality_text}"
                                )
                            if port_info.get('vr_stream'):
                                logger.info(f"{anchor_name} 已切换到抖音VR双流HLS录制模式")
                            elif port_info.get('mobile_only_stream'):
                                mobile_mode = port_info.get('mobile_fetch_mode') or 'unknown'
                                logger.info(
                                    f"{anchor_name} 电脑端无媒体地址，"
                                    f"已切换到抖音手机端取流模式（{mobile_mode}）"
                                )
                            full_path = f'{default_path}/{platform}'
                            if real_url:
                                now = recording_timestamp()
                                live_title = port_info.get('title')
                                title_in_name = ''
                                if live_title:
                                    live_title = clean_name(live_title)
                                    title_in_name = live_title + '_' if filename_by_title else ''

                                try:
                                    if len(video_save_path) > 0:
                                        if not video_save_path.endswith(('/', '\\')):
                                            full_path = f'{video_save_path}/{platform}'
                                        else:
                                            full_path = f'{video_save_path}{platform}'

                                    full_path = full_path.replace("\\", '/')
                                    if folder_by_author:
                                        full_path = f'{full_path}/{anchor_name}'
                                    if folder_by_time:
                                        full_path = f'{full_path}/{now[:10]}'
                                    if folder_by_title and port_info.get('title'):
                                        if folder_by_time:
                                            full_path = f'{full_path}/{live_title}_{anchor_name}'
                                        else:
                                            full_path = f'{full_path}/{now[:10]}_{live_title}'
                                    if not os.path.exists(full_path):
                                        os.makedirs(full_path)
                                except Exception as e:
                                    logger.error(f"错误信息: {e} 发生错误的行数: {e.__traceback__.tb_lineno}")

                                cover_url = str(port_info.get('cover_url') or '').strip()
                                if cover_url and not cover_saved_for_live:
                                    cover_saved_for_live = True
                                    cover_base = Path(full_path) / f"{anchor_name}_{now}_封面"
                                    current_cover_base = str(cover_base)

                                    def cover_saved(path, _anchor=anchor_name):
                                        if path:
                                            logger.info(f"[{_anchor}] 直播封面已保存：{path}")
                                        else:
                                            logger.debug(f"[{_anchor}] 直播封面响应为空或不是图片")

                                    download_cover_async(
                                        cover_url,
                                        cover_base,
                                        referer=record_url,
                                        on_complete=cover_saved,
                                        on_error=lambda exc, _anchor=anchor_name: logger.debug(
                                            f"[{_anchor}] 下载直播封面失败: {exc}"
                                        ),
                                    )

                                if platform != '自定义录制直播':
                                    if enable_https_recording and real_url.startswith("http://"):
                                        real_url = real_url.replace("http://", "https://")
                                    if (alternate_source_url and enable_https_recording
                                            and alternate_source_url.startswith("http://")):
                                        alternate_source_url = alternate_source_url.replace("http://", "https://")

                                    http_record_list = ['shopee', "migu"]
                                    if platform in http_record_list:
                                        real_url = real_url.replace("https://", "http://")
                                        if alternate_source_url:
                                            alternate_source_url = alternate_source_url.replace("https://", "http://")

                                user_agent = ("Mozilla/5.0 (Linux; Android 11; SAMSUNG SM-G973U) AppleWebKit/537.36 ("
                                              "KHTML, like Gecko) SamsungBrowser/14.2 Chrome/87.0.4280.141 Mobile "
                                              "Safari/537.36")

                                rw_timeout = "15000000"
                                analyzeduration = "20000000"
                                probesize = "10000000"
                                bufsize = "8000k"
                                max_muxing_queue_size = "1024"
                                for pt_host in OVERSEAS_PLATFORM_HOSTS:
                                    if pt_host in record_url:
                                        rw_timeout = "50000000"
                                        analyzeduration = "40000000"
                                        probesize = "20000000"
                                        bufsize = "15000k"
                                        max_muxing_queue_size = "2048"
                                        break

                                headers = get_record_headers(platform, record_url)
                                ffmpeg_command = [
                                    'ffmpeg', "-y",
                                    "-v", "verbose",
                                    "-rw_timeout", rw_timeout,
                                    "-loglevel", "error",
                                    "-hide_banner",
                                    "-user_agent", user_agent,
                                    "-protocol_whitelist", "rtmp,crypto,file,http,https,tcp,tls,udp,rtp,httpproxy",
                                    "-thread_queue_size", "1024",
                                    "-analyzeduration", analyzeduration,
                                    "-probesize", probesize,
                                    "-fflags", "+discardcorrupt",
                                ]
                                if proxy_address:
                                    ffmpeg_command.extend(["-http_proxy", proxy_address])
                                if headers:
                                    ffmpeg_command.extend(["-headers", headers])
                                if real_url.startswith(("http://", "https://")):
                                    ffmpeg_command.extend([
                                        "-reconnect", "1",
                                        "-reconnect_streamed", "1",
                                        "-reconnect_at_eof", "0" if is_douyin else "1",
                                        "-reconnect_delay_max", "5" if is_douyin else "60",
                                    ])
                                ffmpeg_command.extend([
                                    "-i", real_url,
                                    "-bufsize", bufsize,
                                    "-sn", "-dn",
                                    "-max_muxing_queue_size", max_muxing_queue_size,
                                    "-correct_ts_overflow", "1",
                                    "-avoid_negative_ts", "1"
                                ])

                                vr_audio_fallback_command = None
                                if port_info.get('vr_stream') and not any(
                                        i in video_save_type for i in ['MP3', 'M4A']):
                                    fallback_path = (
                                        f"{full_path}/{anchor_name}_{title_in_name}{now}_VR音频保底.m4a"
                                    )
                                    vr_audio_fallback_command = ffmpeg_command.copy() + build_audio_ffmpeg_output_args(
                                        'M4A', split_by_time=False, split_time='7200', output_path=fallback_path,
                                    )

                                live_unrecordable.discard(record_name)
                                rec_info = f"\r{anchor_name} 准备开始录制视频: {full_path}"
                                if show_url:
                                    re_plat = ('WinkTV', 'PandaTV', 'ShowRoom', 'CHZZK', 'Youtube')
                                    if platform in re_plat:
                                        logger.info(
                                            f"{platform} | {anchor_name} | 直播源地址: {port_info.get('m3u8_url')}")
                                    else:
                                        logger.info(
                                            f"{platform} | {anchor_name} | 直播源地址: {real_url}")

                                only_flv_record = False
                                only_flv_platform_list = ['shopee', '花椒直播']
                                if platform in only_flv_platform_list:
                                    logger.debug(f"提示: {platform} 将强制使用FLV格式录制")
                                    only_flv_record = True

                                only_audio_record = False
                                only_audio_platform_list = ['猫耳FM直播', 'Look直播']
                                if platform in only_audio_platform_list:
                                    only_audio_record = True

                                record_save_type = video_save_type

                                if is_flv_preferred_platform(record_url) and port_info.get('flv_url'):
                                    codec = utils.get_query_params(port_info['flv_url'], "codec")
                                    if codec and codec[0] == 'h265':
                                        logger.warning("FLV is not supported for h265 codec, use TS format instead")
                                        record_save_type = "TS"

                                if port_info.get('audio_only_stream'):
                                    # Douyin voice-only rooms have no video track; the TS
                                    # pipeline would fail media validation and packaging.
                                    only_audio_record = True
                                    record_save_type = resolve_audio_only_save_type(record_save_type)
                                    logger.info(
                                        f"{anchor_name} 抖音语音直播（无视频流），"
                                        f"改为音频录制，格式 {record_save_type}"
                                    )

                                if only_audio_record or any(i in record_save_type for i in ['MP3', 'M4A']):
                                    try:
                                        now = recording_timestamp()
                                        extension = "mp3" if "m4a" not in record_save_type.lower() else "m4a"
                                        name_format = "_%03d" if split_video_by_time else ""
                                        save_file_path = (f"{full_path}/{anchor_name}_{title_in_name}{now}"
                                                          f"{name_format}.{extension}")

                                        if split_video_by_time:
                                            print(f'\r{anchor_name} 准备开始录制音频: {save_file_path}')

                                        command = build_audio_ffmpeg_output_args(
                                            record_save_type,
                                            split_by_time=split_video_by_time,
                                            split_time=split_time,
                                            output_path=save_file_path,
                                        )

                                        ffmpeg_command.extend(command)
                                        comment_end = check_subprocess(
                                            record_name,
                                            record_url,
                                            ffmpeg_command,
                                            record_save_type,
                                            custom_script,
                                            fallback_command=vr_audio_fallback_command,
                                            alternate_source_url=alternate_source_url,
                                            runtime_metadata=runtime_metadata,
                                            on_started=notify_recording_started,
                                            on_failure=notify_recording_failure,
                                        )
                                        if comment_end:
                                            return

                                    except subprocess.CalledProcessError as e:
                                        logger.error(f"错误信息: {e} 发生错误的行数: {e.__traceback__.tb_lineno}")
                                        with max_request_lock:
                                            error_count += 1
                                            error_window.append(1)

                                elif only_flv_record:
                                    logger.info(f"Use Direct Downloader to Download FLV Stream: {record_url}")
                                    filename = anchor_name + f'_{title_in_name}' + now + '.flv'
                                    save_file_path = f'{full_path}/{filename}'
                                    print(f'{rec_info}/{filename}')

                                    subs_file_path = save_file_path.rsplit('.', maxsplit=1)[0]
                                    subs_thread_name = f'subs_{Path(subs_file_path).name}'
                                    if create_time_file:
                                        create_var[subs_thread_name] = threading.Thread(
                                            target=generate_subtitles, args=(record_name, subs_file_path)
                                        )
                                        create_var[subs_thread_name].daemon = True
                                        create_var[subs_thread_name].start()

                                    try:
                                        flv_url = port_info.get('flv_url')
                                        if flv_url:
                                            recording.add(record_name)
                                            notify_recording_started()
                                            start_record_time = datetime.datetime.now()
                                            recording_time_list[record_name] = [start_record_time, record_quality_zh]

                                            download_success = direct_download_stream(
                                                flv_url, save_file_path, record_name, record_url, platform
                                            )

                                            if download_success:
                                                record_finished = True
                                                print(
                                                    f"\n{anchor_name} {time.strftime('%Y-%m-%d %H:%M:%S')} 直播录制完成\n")

                                            recording.discard(record_name)
                                        else:
                                            logger.debug("未找到FLV直播流，跳过录制")
                                    except Exception as e:
                                        clear_record_info(record_name, record_url)
                                        color_obj.print_colored(
                                            f"\n{anchor_name} {time.strftime('%Y-%m-%d %H:%M:%S')} 直播录制出错,请检查网络\n",
                                            color_obj.RED)
                                        logger.error(f"错误信息: {e} 发生错误的行数: {e.__traceback__.tb_lineno}")
                                        with max_request_lock:
                                            error_count += 1
                                            error_window.append(1)

                                elif record_save_type == "FLV":
                                    filename = anchor_name + f'_{title_in_name}' + now + ".flv"
                                    print(f'{rec_info}/{filename}')
                                    save_file_path = full_path + '/' + filename

                                    try:
                                        if split_video_by_time:
                                            now = recording_timestamp()
                                            save_file_path = f"{full_path}/{anchor_name}_{title_in_name}{now}_%03d.flv"
                                            command = [
                                                "-map", "0",
                                                "-c:v", "copy",
                                                "-c:a", "copy",
                                                "-bsf:a", "aac_adtstoasc",
                                                "-f", "segment",
                                                "-segment_time", split_time,
                                                "-segment_format", "flv",
                                                "-reset_timestamps", "1",
                                                save_file_path
                                            ]

                                        else:
                                            command = [
                                                "-map", "0",
                                                "-c:v", "copy",
                                                "-c:a", "copy",
                                                "-bsf:a", "aac_adtstoasc",
                                                "-f", "flv",
                                                "{path}".format(path=save_file_path),
                                            ]
                                        ffmpeg_command.extend(command)

                                        comment_end = check_subprocess(
                                            record_name,
                                            record_url,
                                            ffmpeg_command,
                                            record_save_type,
                                            custom_script,
                                            fallback_command=vr_audio_fallback_command,
                                            alternate_source_url=alternate_source_url,
                                            runtime_metadata=runtime_metadata,
                                            on_started=notify_recording_started,
                                            on_failure=notify_recording_failure,
                                        )
                                        if comment_end:
                                            return

                                    except subprocess.CalledProcessError as e:
                                        logger.error(f"错误信息: {e} 发生错误的行数: {e.__traceback__.tb_lineno}")
                                        with max_request_lock:
                                            error_count += 1
                                            error_window.append(1)

                                    try:
                                        if converts_to_mp4:
                                            seg_file_path = f"{full_path}/{anchor_name}_{title_in_name}{now}_%03d.mp4"
                                            if split_video_by_time:
                                                segment_video(
                                                    save_file_path, seg_file_path,
                                                    segment_format='mp4', segment_time=split_time,
                                                    is_original_delete=delete_origin_file
                                                )
                                            else:
                                                threading.Thread(
                                                    target=converts_mp4,
                                                    args=(save_file_path, delete_origin_file)
                                                ).start()

                                        else:
                                            seg_file_path = f"{full_path}/{anchor_name}_{title_in_name}{now}_%03d.flv"
                                            if split_video_by_time:
                                                segment_video(
                                                    save_file_path, seg_file_path,
                                                    segment_format='flv', segment_time=split_time,
                                                    is_original_delete=delete_origin_file
                                                )
                                    except Exception as e:
                                        logger.error(f"转码失败: {e} ")

                                elif record_save_type == "MKV":
                                    filename = anchor_name + f'_{title_in_name}' + now + ".mkv"
                                    print(f'{rec_info}/{filename}')
                                    save_file_path = full_path + '/' + filename

                                    try:
                                        if split_video_by_time:
                                            now = recording_timestamp()
                                            save_file_path = f"{full_path}/{anchor_name}_{title_in_name}{now}_%03d.mkv"
                                            command = [
                                                "-flags", "global_header",
                                                "-c:v", "copy",
                                                "-c:a", "aac",
                                                "-map", "0",
                                                "-f", "segment",
                                                "-segment_time", split_time,
                                                "-segment_format", "matroska",
                                                "-reset_timestamps", "1",
                                                save_file_path,
                                            ]

                                        else:
                                            command = [
                                                "-flags", "global_header",
                                                "-map", "0",
                                                "-c:v", "copy",
                                                "-c:a", "copy",
                                                "-f", "matroska",
                                                "{path}".format(path=save_file_path),
                                            ]
                                        ffmpeg_command.extend(command)

                                        comment_end = check_subprocess(
                                            record_name,
                                            record_url,
                                            ffmpeg_command,
                                            record_save_type,
                                            custom_script,
                                            fallback_command=vr_audio_fallback_command,
                                            alternate_source_url=alternate_source_url,
                                            runtime_metadata=runtime_metadata,
                                            on_started=notify_recording_started,
                                            on_failure=notify_recording_failure,
                                        )
                                        if comment_end:
                                            return

                                    except subprocess.CalledProcessError as e:
                                        logger.error(f"错误信息: {e} 发生错误的行数: {e.__traceback__.tb_lineno}")
                                        with max_request_lock:
                                            error_count += 1
                                            error_window.append(1)

                                elif record_save_type == "MP4":
                                    filename = anchor_name + f'_{title_in_name}' + now + ".mp4"
                                    print(f'{rec_info}/{filename}')
                                    save_file_path = full_path + '/' + filename

                                    try:
                                        if split_video_by_time:
                                            now = recording_timestamp()
                                            save_file_path = f"{full_path}/{anchor_name}_{title_in_name}{now}_%03d.mp4"
                                            command = [
                                                "-c:v", "copy",
                                                "-c:a", "aac",
                                                "-map", "0",
                                                "-f", "segment",
                                                "-segment_time", split_time,
                                                "-segment_format", "mp4",
                                                "-reset_timestamps", "1",
                                                "-movflags", "+frag_keyframe+empty_moov",
                                                save_file_path,
                                            ]

                                        else:
                                            command = [
                                                "-map", "0",
                                                "-c:v", "copy",
                                                "-c:a", "copy",
                                                "-f", "mp4",
                                                save_file_path,
                                            ]

                                        ffmpeg_command.extend(command)
                                        comment_end = check_subprocess(
                                            record_name,
                                            record_url,
                                            ffmpeg_command,
                                            record_save_type,
                                            custom_script,
                                            fallback_command=vr_audio_fallback_command,
                                            alternate_source_url=alternate_source_url,
                                            runtime_metadata=runtime_metadata,
                                            on_started=notify_recording_started,
                                            on_failure=notify_recording_failure,
                                        )
                                        if comment_end:
                                            return

                                    except subprocess.CalledProcessError as e:
                                        logger.error(f"错误信息: {e} 发生错误的行数: {e.__traceback__.tb_lineno}")
                                        with max_request_lock:
                                            error_count += 1
                                            error_window.append(1)

                                else:
                                    if split_video_by_time:
                                        now = recording_timestamp()
                                        filename = anchor_name + f'_{title_in_name}' + now + ".ts"
                                        print(f'{rec_info}/{filename}')

                                        try:
                                            save_file_path = f"{full_path}/{anchor_name}_{title_in_name}{now}_%03d.ts"
                                            command = [
                                                "-c:v", "copy",
                                                "-c:a", "copy",
                                                "-map", "0",
                                                "-f", "segment",
                                                "-segment_time", split_time,
                                                "-segment_format", 'mpegts',
                                                "-reset_timestamps", "1",
                                                save_file_path,
                                            ]

                                            ffmpeg_command.extend(command)
                                            comment_end = check_subprocess(
                                                record_name,
                                                record_url,
                                                ffmpeg_command,
                                                record_save_type,
                                                custom_script,
                                                fallback_command=vr_audio_fallback_command,
                                                alternate_source_url=alternate_source_url,
                                                live_title=str(port_info.get('title') or ''),
                                                cover_base=current_cover_base,
                                                runtime_metadata=runtime_metadata,
                                                on_started=notify_recording_started,
                                                on_failure=notify_recording_failure,
                                            )
                                            if comment_end:
                                                return

                                        except subprocess.CalledProcessError as e:
                                            logger.error(
                                                f"错误信息: {e} 发生错误的行数: {e.__traceback__.tb_lineno}")
                                            with max_request_lock:
                                                error_count += 1
                                                error_window.append(1)

                                    else:
                                        filename = anchor_name + f'_{title_in_name}' + now + ".ts"
                                        print(f'{rec_info}/{filename}')
                                        save_file_path = full_path + '/' + filename

                                        try:
                                            command = [
                                                "-c:v", "copy",
                                                "-c:a", "copy",
                                                "-map", "0",
                                                "-f", "mpegts",
                                                save_file_path,
                                            ]

                                            ffmpeg_command.extend(command)
                                            comment_end = check_subprocess(
                                                record_name,
                                                record_url,
                                                ffmpeg_command,
                                                record_save_type,
                                                custom_script,
                                                fallback_command=vr_audio_fallback_command,
                                                alternate_source_url=alternate_source_url,
                                                runtime_metadata=runtime_metadata,
                                                on_started=notify_recording_started,
                                                on_failure=notify_recording_failure,
                                            )
                                            if comment_end:
                                                return

                                        except subprocess.CalledProcessError as e:
                                            logger.error(f"错误信息: {e} 发生错误的行数: {e.__traceback__.tb_lineno}")
                                            with max_request_lock:
                                                error_count += 1
                                                error_window.append(1)

                                count_time = time.time()

                except Exception as e:
                    mark_monitor_probe(False, str(e), url=record_url)
                    logger.error(f"错误信息: {e} 发生错误的行数: {e.__traceback__.tb_lineno}")
                    with max_request_lock:
                        error_count += 1
                        error_window.append(1)

                num = random.randint(-5, 5) + delay_default
                if num < 0:
                    num = 0
                x = num

                # 这里是.如果录制结束后,循环时间会暂时变成30s后检测一遍. 这样一定程度上防止主播卡顿造成少录
                # 当30秒过后检测一遍后. 会回归正常设置的循环秒数
                if record_url in recently_finished:
                    recently_finished.discard(record_url)
                    record_finished = True
                if record_finished:
                    count_time_end = time.time() - count_time
                    if count_time_end < 60:
                        x = 30
                    record_finished = False

                else:
                    x = num

                if fast_retry_requested:
                    x = get_fast_retry_delay(recording_attempt_failures, delay_default)
                    logger.warning(
                        f"{anchor_name} 录制失败或中断，{x} 秒后重新获取最新地址并重试"
                        f"（第 {recording_attempt_failures} 次）"
                    )

                # 这里是正常循环
                while x:
                    x = x - 1
                    if loop_time:
                        print(f'\r{anchor_name}循环等待{x}秒 ', end="")
                    time.sleep(1)
                if loop_time:
                    print('\r检测直播间中...', end="")
        except Exception as e:
            logger.error(f"错误信息: {e} 发生错误的行数: {e.__traceback__.tb_lineno}")
            with max_request_lock:
                error_count += 1
                error_window.append(1)
            time.sleep(2)


def backup_file(file_path: str, backup_dir_path: str, limit_counts: int = 6) -> None:
    try:
        if not os.path.exists(backup_dir_path):
            os.makedirs(backup_dir_path)

        timestamp = datetime.datetime.now().strftime('%Y-%m-%d_%H-%M-%S')
        backup_file_name = os.path.basename(file_path) + '_' + timestamp
        backup_file_path = os.path.join(backup_dir_path, backup_file_name).replace("\\", "/")
        shutil.copy2(file_path, backup_file_path)

        files = os.listdir(backup_dir_path)
        _files = [f for f in files if f.startswith(os.path.basename(file_path))]
        _files.sort(key=lambda x: os.path.getmtime(os.path.join(backup_dir_path, x)))

        while len(_files) > limit_counts:
            oldest_file = _files[0]
            os.remove(os.path.join(backup_dir_path, oldest_file))
            _files = _files[1:]

    except Exception as e:
        logger.error(f'\r备份配置文件 {file_path} 失败：{str(e)}')


def backup_file_start() -> None:
    config_md5 = ''
    url_config_md5 = ''

    while True:
        try:
            if os.path.exists(config_file):
                new_config_md5 = utils.check_md5(config_file)
                if new_config_md5 != config_md5:
                    backup_file(config_file, backup_dir)
                    config_md5 = new_config_md5

            if os.path.exists(url_config_file):
                new_url_config_md5 = utils.check_md5(url_config_file)
                if new_url_config_md5 != url_config_md5:
                    backup_file(url_config_file, backup_dir)
                    url_config_md5 = new_url_config_md5
            time.sleep(600)
        except Exception as e:
            logger.error(f"备份配置文件失败, 错误信息: {e}")


def check_ffmpeg_existence() -> bool:
    try:
        result = subprocess.run(['ffmpeg', '-version'], check=True, capture_output=True, text=True,
                                timeout=10, creationflags=get_hidden_creationflags(os_type))
        if result.stdout.strip():
            for line in result.stdout.splitlines()[:2]:
                print(line)
            return True
    except subprocess.TimeoutExpired:
        logger.error('FFmpeg 版本检查超时')
        return False
    except subprocess.CalledProcessError as e:
        logger.error(e)
    except FileNotFoundError:
        pass
    logger.error('找不到可用的 FFmpeg。请按 docs/windows.md 配置后重新启动。')
    return False


# --------------------------初始化程序-------------------------------------
start_runtime_health()
print("-----------------------------------------------------")
print("|                DouyinLiveRecorder                 |")
print("-----------------------------------------------------")

print(f"版本号: {version}")
print("GitHub: https://github.com/ihmily/DouyinLiveRecorder")
print(f'支持平台: {platforms}')
print('.....................................................')
if not shutil.which("node"):
    logger.error("找不到 Node.js。请按 docs/windows.md 安装依赖后重试。")
    sys.exit(1)
if not check_ffmpeg_existence():
    logger.error("缺少ffmpeg无法进行录制，程序退出")
    sys.exit(1)
os.makedirs(os.path.dirname(config_file), exist_ok=True)
# Normalize the URL file before the backup thread reads it on Windows.
utils.remove_duplicate_lines(url_config_file)
t3 = threading.Thread(target=backup_file_start, args=(), daemon=True)
t3.start()


def read_config_value(config_parser: configparser.RawConfigParser, section: str, option: str, default_value: Any) \
        -> Any:
    # 保留参数以兼容上游调用签名；实际读取统一走带 mtime 失效的快照，
    # 避免每三个循环周期重复解析同一份 INI 一百余次。
    _ = config_parser
    return config_snapshot.get(section, option, default_value)


interactive = os.environ.get('DLR_HEADLESS') != '1' and sys.stdin is not None and sys.stdin.isatty()
options = {"是": True, "否": False}
config = configparser.RawConfigParser()
language = read_config_value(config, '录制设置', 'language(zh_cn/en)', "zh_cn")
skip_proxy_check = options.get(read_config_value(config, '录制设置', '是否跳过代理检测(是/否)', "否"), False)
if language and 'en' not in language.lower():
    from i18n import translated_print

    builtins.print = translated_print

try:
    if skip_proxy_check:
        global_proxy = True
    else:
        print('系统代理检测中，请耐心等待...')
        response_g = urllib.request.urlopen("https://www.google.com/", timeout=15)
        global_proxy = True
        print('\r全局/规则网络代理已开启√')
        pd = ProxyDetector()
        if pd.is_proxy_enabled():
            proxy_info = pd.get_proxy_info()
            print("System Proxy: http://{}:{}".format(proxy_info.ip, proxy_info.port))
except HTTPError as err:
    print(f"HTTP error occurred: {err.code} - {err.reason}")
except URLError:
    color_obj.print_colored("INFO：未检测到全局/规则网络代理，请检查代理配置（若无需录制海外直播请忽略此条提示）",
                            color_obj.YELLOW)
except Exception as err:
    print("An unexpected error occurred:", err)

while True:

    try:
        if not os.path.isfile(config_file):
            with open(config_file, 'w', encoding=text_encoding) as file:
                pass

        ini_URL_content = ''
        if os.path.isfile(url_config_file):
            with open(url_config_file, 'r', encoding=text_encoding) as file:
                ini_URL_content = file.read().strip()

        if not ini_URL_content.strip():
            if not interactive:
                mark_business_cycle(True)
                time.sleep(3)
                continue
            input_url = input('请输入要录制的主播直播间网址（尽量使用PC网页端的直播间地址）:\n')
            with open(url_config_file, 'w', encoding=text_encoding) as file:
                file.write(input_url)
    except OSError as err:
        logger.error(f"发生 I/O 错误: {err}")

    video_save_path = read_config_value(config, '录制设置', '直播保存路径(不填则默认)', "")
    folder_by_author = options.get(read_config_value(config, '录制设置', '保存文件夹是否以作者区分', "是"), False)
    folder_by_time = options.get(read_config_value(config, '录制设置', '保存文件夹是否以时间区分', "否"), False)
    folder_by_title = options.get(read_config_value(config, '录制设置', '保存文件夹是否以标题区分', "否"), False)
    filename_by_title = options.get(read_config_value(config, '录制设置', '保存文件名是否包含标题', "否"), False)
    clean_emoji = options.get(read_config_value(config, '录制设置', '是否去除名称中的表情符号', "是"), True)
    video_save_type = read_config_value(config, '录制设置', '视频保存格式ts|mkv|flv|mp4|mp3音频|m4a音频', "ts")
    video_record_quality = read_config_value(config, '录制设置', '原画|超清|高清|标清|流畅', "原画")
    use_proxy = options.get(read_config_value(config, '录制设置', '是否使用代理ip(是/否)', "是"), False)
    proxy_addr_bak = read_config_value(config, '录制设置', '代理地址', "")
    proxy_addr = None if not use_proxy else proxy_addr_bak
    configured_max_request = config_snapshot.get_number('录制设置', '同一时间访问网络的线程数', 3, minimum=1)
    # 不能每3秒替换 Semaphore，否则旧线程持有旧锁、新线程拿新锁，
    # 并发上限形同虚设。修改并发上限在下次正常启动生效。
    if 'semaphore' not in globals():
        max_request = max(1, configured_max_request)
        semaphore = threading.Semaphore(max_request)
    delay_default = config_snapshot.get_number('录制设置', '循环时间(秒)', 60, minimum=1)
    local_delay_default = config_snapshot.get_number('录制设置', '排队读取网址时间(秒)', 0)
    loop_time = options.get(read_config_value(config, '录制设置', '是否显示循环秒数', "否"), False)
    show_url = options.get(read_config_value(config, '录制设置', '是否显示直播源地址', "否"), False)
    split_video_by_time = options.get(read_config_value(config, '录制设置', '分段录制是否开启', "否"), False)
    enable_https_recording = options.get(read_config_value(config, '录制设置', '是否强制启用https录制', "否"), False)
    disk_space_limit = config_snapshot.get_number('录制设置', '录制空间剩余阈值(gb)', 1.0)
    split_time = str(read_config_value(config, '录制设置', '视频分段时间(秒)', 1800))
    converts_to_mp4 = options.get(read_config_value(config, '录制设置', '录制完成后自动转为mp4格式', "否"), False)
    converts_to_h264 = options.get(read_config_value(config, '录制设置', 'mp4格式重新编码为h264', "否"), False)
    delete_origin_file = options.get(read_config_value(config, '录制设置', '追加格式后删除原文件', "否"), False)
    create_time_file = options.get(read_config_value(config, '录制设置', '生成时间字幕文件', "否"), False)
    is_run_script = options.get(read_config_value(config, '录制设置', '是否录制完成后执行自定义脚本', "否"), False)
    custom_script = read_config_value(config, '录制设置', '自定义脚本执行命令', "") if is_run_script else None
    enable_proxy_platform = read_config_value(
        config, '录制设置', '使用代理录制的平台(逗号分隔)',
        'tiktok, soop, pandalive, winktv, flextv, popkontv, twitch, liveme, showroom, chzzk, shopee, shp, youtu, faceit'
    )
    enable_proxy_platform_list = enable_proxy_platform.replace('，', ',').split(',') if enable_proxy_platform else None
    extra_enable_proxy = read_config_value(config, '录制设置', '额外使用代理录制的平台(逗号分隔)', '')
    extra_enable_proxy_platform_list = extra_enable_proxy.replace('，', ',').split(',') if extra_enable_proxy else None
    live_status_push = read_config_value(config, '推送配置', '直播状态推送渠道', "")
    dingtalk_api_url = read_config_value(config, '推送配置', '钉钉推送接口链接', "")
    xizhi_api_url = read_config_value(config, '推送配置', '微信推送接口链接', "")
    bark_msg_api = read_config_value(config, '推送配置', 'bark推送接口链接', "")
    bark_msg_level = read_config_value(config, '推送配置', 'bark推送中断级别', "active")
    bark_msg_ring = read_config_value(config, '推送配置', 'bark推送铃声', "bell")
    dingtalk_phone_num = read_config_value(config, '推送配置', '钉钉通知@对象(填手机号)', "")
    dingtalk_is_atall = options.get(read_config_value(config, '推送配置', '钉钉通知@全体(是/否)', "否"), False)
    tg_token = read_config_value(config, '推送配置', 'tgapi令牌', "")
    tg_chat_id = read_config_value(config, '推送配置', 'tg聊天id(个人或者群组id)', "")
    email_host = read_config_value(config, '推送配置', 'SMTP邮件服务器', "")
    open_smtp_ssl = options.get(read_config_value(config, '推送配置', '是否使用SMTP服务SSL加密(是/否)', "是"), True)
    smtp_port = read_config_value(config, '推送配置', 'SMTP邮件服务器端口', "")
    login_email = read_config_value(config, '推送配置', '邮箱登录账号', "")
    email_password = read_config_value(config, '推送配置', '发件人密码(授权码)', "")
    sender_email = read_config_value(config, '推送配置', '发件人邮箱', "")
    sender_name = read_config_value(config, '推送配置', '发件人显示昵称', "")
    to_email = read_config_value(config, '推送配置', '收件人邮箱', "")
    ntfy_api = read_config_value(config, '推送配置', 'ntfy推送地址', "")
    ntfy_tags = read_config_value(config, '推送配置', 'ntfy推送标签', "tada")
    ntfy_email = read_config_value(config, '推送配置', 'ntfy推送邮箱', "")
    pushplus_token = read_config_value(config, '推送配置', 'pushplus推送token', "")
    feishu_webhook_url = read_config_value(config, '推送配置', '飞书推送Webhook地址', "")
    feishu_webhook_secret = read_config_value(config, '推送配置', '飞书推送Webhook签名密钥(可选)', "")
    feishu_app_id = read_config_value(config, '推送配置', '飞书应用AppID', "")
    feishu_app_secret = read_config_value(config, '推送配置', '飞书应用AppSecret', "")
    feishu_chat_id = read_config_value(config, '推送配置', '飞书群聊ChatID', "")
    feishu_mention_open_ids = read_config_value(config, '推送配置', '飞书@提醒open_id(可选)', "")
    push_message_title = read_config_value(config, '推送配置', '自定义推送标题', "直播间状态更新通知")
    begin_push_message_text = read_config_value(config, '推送配置', '自定义开播推送内容', "")
    over_push_message_text = read_config_value(config, '推送配置', '自定义关播推送内容', "")
    manual_pause = options.get(read_config_value(config, '推送配置', '只推送通知不录制(是/否)', "否"), False)
    disable_record = manual_pause or game_capture_paused(runtime_dir / 'dlr_game_pause.json')
    push_check_seconds = config_snapshot.get_number('推送配置', '直播推送检测频率(秒)', 60, minimum=1)
    begin_show_push = options.get(read_config_value(config, '推送配置', '开播推送开启(是/否)', "是"), True)
    over_show_push = options.get(read_config_value(config, '推送配置', '关播推送开启(是/否)', "否"), False)
    sooplive_username = read_config_value(config, '账号密码', 'sooplive账号', '')
    sooplive_password = read_config_value(config, '账号密码', 'sooplive密码', '')
    flextv_username = read_config_value(config, '账号密码', 'flextv账号', '')
    flextv_password = read_config_value(config, '账号密码', 'flextv密码', '')
    popkontv_username = read_config_value(config, '账号密码', 'popkontv账号', '')
    popkontv_partner_code = read_config_value(config, '账号密码', 'partner_code', 'P-00001')
    popkontv_password = read_config_value(config, '账号密码', 'popkontv密码', '')
    twitcasting_account_type = read_config_value(config, '账号密码', 'twitcasting账号类型', 'normal')
    twitcasting_username = read_config_value(config, '账号密码', 'twitcasting账号', '')
    twitcasting_password = read_config_value(config, '账号密码', 'twitcasting密码', '')
    popkontv_access_token = read_config_value(config, 'Authorization', 'popkontv_token', '')
    dy_cookie = read_config_value(config, 'Cookie', '抖音cookie', '')
    ks_cookie = read_config_value(config, 'Cookie', '快手cookie', '')
    tiktok_cookie = read_config_value(config, 'Cookie', 'tiktok_cookie', '')
    hy_cookie = read_config_value(config, 'Cookie', '虎牙cookie', '')
    douyu_cookie = read_config_value(config, 'Cookie', '斗鱼cookie', '')
    yy_cookie = read_config_value(config, 'Cookie', 'yy_cookie', '')
    bili_cookie = read_config_value(config, 'Cookie', 'B站cookie', '')
    xhs_cookie = read_config_value(config, 'Cookie', '小红书cookie', '')
    bigo_cookie = read_config_value(config, 'Cookie', 'bigo_cookie', '')
    blued_cookie = read_config_value(config, 'Cookie', 'blued_cookie', '')
    sooplive_cookie = read_config_value(config, 'Cookie', 'sooplive_cookie', '')
    netease_cookie = read_config_value(config, 'Cookie', 'netease_cookie', '')
    qiandurebo_cookie = read_config_value(config, 'Cookie', '千度热播_cookie', '')
    pandatv_cookie = read_config_value(config, 'Cookie', 'pandatv_cookie', '')
    maoerfm_cookie = read_config_value(config, 'Cookie', '猫耳fm_cookie', '')
    winktv_cookie = read_config_value(config, 'Cookie', 'winktv_cookie', '')
    flextv_cookie = read_config_value(config, 'Cookie', 'flextv_cookie', '')
    look_cookie = read_config_value(config, 'Cookie', 'look_cookie', '')
    twitcasting_cookie = read_config_value(config, 'Cookie', 'twitcasting_cookie', '')
    baidu_cookie = read_config_value(config, 'Cookie', 'baidu_cookie', '')
    weibo_cookie = read_config_value(config, 'Cookie', 'weibo_cookie', '')
    kugou_cookie = read_config_value(config, 'Cookie', 'kugou_cookie', '')
    twitch_cookie = read_config_value(config, 'Cookie', 'twitch_cookie', '')
    liveme_cookie = read_config_value(config, 'Cookie', 'liveme_cookie', '')
    huajiao_cookie = read_config_value(config, 'Cookie', 'huajiao_cookie', '')
    liuxing_cookie = read_config_value(config, 'Cookie', 'liuxing_cookie', '')
    showroom_cookie = read_config_value(config, 'Cookie', 'showroom_cookie', '')
    acfun_cookie = read_config_value(config, 'Cookie', 'acfun_cookie', '')
    changliao_cookie = read_config_value(config, 'Cookie', 'changliao_cookie', '')
    yinbo_cookie = read_config_value(config, 'Cookie', 'yinbo_cookie', '')
    yingke_cookie = read_config_value(config, 'Cookie', 'yingke_cookie', '')
    zhihu_cookie = read_config_value(config, 'Cookie', 'zhihu_cookie', '')
    chzzk_cookie = read_config_value(config, 'Cookie', 'chzzk_cookie', '')
    haixiu_cookie = read_config_value(config, 'Cookie', 'haixiu_cookie', '')
    vvxqiu_cookie = read_config_value(config, 'Cookie', 'vvxqiu_cookie', '')
    yiqilive_cookie = read_config_value(config, 'Cookie', '17live_cookie', '')
    langlive_cookie = read_config_value(config, 'Cookie', 'langlive_cookie', '')
    pplive_cookie = read_config_value(config, 'Cookie', 'pplive_cookie', '')
    six_room_cookie = read_config_value(config, 'Cookie', '6room_cookie', '')
    lehaitv_cookie = read_config_value(config, 'Cookie', 'lehaitv_cookie', '')
    huamao_cookie = read_config_value(config, 'Cookie', 'huamao_cookie', '')
    shopee_cookie = read_config_value(config, 'Cookie', 'shopee_cookie', '')
    youtube_cookie = read_config_value(config, 'Cookie', 'youtube_cookie', '')
    taobao_cookie = read_config_value(config, 'Cookie', 'taobao_cookie', '')
    jd_cookie = read_config_value(config, 'Cookie', 'jd_cookie', '')
    faceit_cookie = read_config_value(config, 'Cookie', 'faceit_cookie', '')
    migu_cookie = read_config_value(config, 'Cookie', 'migu_cookie', '')
    lianjie_cookie = read_config_value(config, 'Cookie', 'lianjie_cookie', '')
    laixiu_cookie = read_config_value(config, 'Cookie', 'laixiu_cookie', '')
    picarto_cookie = read_config_value(config, 'Cookie', 'picarto_cookie', '')

    video_save_type_list = ("FLV", "MKV", "TS", "MP4", "MP3音频", "M4A音频", "MP3", "M4A")
    if video_save_type and video_save_type.upper() in video_save_type_list:
        video_save_type = video_save_type.upper()
    else:
        video_save_type = "TS"

    if not _abandoned_recordings_recovered:
        try:
            recover_abandoned_recordings()
            recording_sessions.on_failed = notify_finalization_failure
            recording_sessions.start(finalize_recording_job, can_finalize_recording_job, cleanup_recording_job,
                                     prepare=lambda source: converts_mp4(source, False))
            feishu_outbox.start()
            live_alerts.start()
        except Exception as exc:
            # Recovery must never block live detection; every source segment
            # remains on disk for the next restart/manual repair.
            logger.exception(f'恢复异常中断录像失败，源文件保持不变: {exc}')
        else:
            _abandoned_recordings_recovered = True

    check_path = video_save_path or default_path
    disk_is_low = utils.check_disk_capacity(check_path, show=first_run) < disk_space_limit
    if disk_is_low:
        if not exit_recording:
            logger.warning(
                f"Disk space remaining is below {disk_space_limit} GB. "
                "Pausing new recordings until free space recovers."
            )
        exit_recording = True
    else:
        if exit_recording:
            logger.info('Disk space has recovered. New recordings are enabled again.')
        exit_recording = False


    def contains_url(string: str) -> bool:
        pattern = r"(https?://)?(www\.)?[a-zA-Z0-9-]+(\.[a-zA-Z0-9-]+)+(:\d+)?(/.*)?"
        return re.search(pattern, string) is not None


    try:
        url_comments, line_list, url_line_list = [[] for _ in range(3)]
        with (open(url_config_file, "r", encoding=text_encoding, errors='ignore') as file):
            for origin_line in file:
                if origin_line in line_list:
                    delete_line(url_config_file, origin_line)
                line_list.append(origin_line)
                line = origin_line.strip()
                if len(line) < 18:
                    continue

                line_spilt = line.split('主播: ')
                if len(line_spilt) > 2:
                    line = update_file(url_config_file, line, f'{line_spilt[0]}主播: {line_spilt[-1]}')

                is_comment_line = line.startswith("#")
                if is_comment_line:
                    line = line.lstrip('#')

                if URL_ENTRY_SEPARATOR_RE.search(line):
                    split_line = URL_ENTRY_SEPARATOR_RE.split(line)
                else:
                    split_line = [line, '']

                if len(split_line) == 1:
                    url = split_line[0]
                    quality, name = [video_record_quality, '']
                elif len(split_line) == 2:
                    if contains_url(split_line[0]):
                        quality = video_record_quality
                        url, name = split_line
                    else:
                        quality, url = split_line
                        name = ''
                else:
                    quality, url, name = split_line

                if quality not in ("原画", "蓝光", "超清", "高清", "标清", "流畅"):
                    quality = '原画'

                if url not in url_line_list:
                    url_line_list.append(url)
                else:
                    delete_line(url_config_file, origin_line)

                url = 'https://' + url if '://' not in url else url
                url_host = url.split('/')[2]

                if 'live.shopee.' in url_host or '.shp.ee' in url_host:
                    url_host = 'live.shopee.' if 'live.shopee.' in url_host else '.shp.ee'

                if url_host in PLATFORM_HOSTS or any(ext in url for ext in (".flv", ".m3u8")):
                    if url_host in CLEAN_URL_HOSTS:
                        url = update_file(url_config_file, old_str=url, new_str=url.split('?')[0])

                    if 'xiaohongshu' in url:
                        host_id = XIAOHONGSHU_HOST_ID_RE.search(url)
                        if host_id:
                            new_url = url.split('?')[0] + f'?host_id={host_id.group(1)}'
                            url = update_file(url_config_file, old_str=url, new_str=new_url)

                    url_comments = [i for i in url_comments if url not in i]
                    if is_comment_line:
                        url_comments.append(url)
                    else:
                        new_line = (quality, url, name)
                        url_tuples_list.append(new_line)
                else:
                    if not origin_line.startswith('#'):
                        color_obj.print_colored(f"\r{origin_line.strip()} 本行包含未知链接.此条跳过", color_obj.YELLOW)
                        update_file(url_config_file, old_str=origin_line, new_str=origin_line, start_str='#')

        while len(need_update_line_list):
            a = need_update_line_list.pop()
            replace_words = a.split('|')
            if replace_words[0] != replace_words[1]:
                if replace_words[1].startswith("#"):
                    start_with = '#'
                    new_word = replace_words[1][1:]
                else:
                    start_with = None
                    new_word = replace_words[1]
                update_file(url_config_file, old_str=replace_words[0], new_str=new_word, start_str=start_with)

        text_no_repeat_url = list(set(url_tuples_list))
        room_probes.configure(row[1] for row in text_no_repeat_url if row[1] not in not_record_list)

        if len(text_no_repeat_url) > 0:
            for url_tuple in text_no_repeat_url:
                monitoring = len(running_list)

                if url_tuple[1] in not_record_list:
                    continue

                if url_tuple[1] not in running_list:
                    print(f"\r{'新增' if not first_start else '传入'}地址: {url_tuple[1]}")
                    monitoring += 1
                    args = [url_tuple, monitoring]
                    create_var[f'thread_{monitoring}'] = threading.Thread(target=start_record, args=args)
                    create_var[f'thread_{monitoring}'].daemon = True
                    create_var[f'thread_{monitoring}'].start()
                    running_list.append(url_tuple[1])
                    time.sleep(local_delay_default)
        url_tuples_list = []
        first_start = False

        mark_business_cycle(True)
    except Exception as err:
        mark_business_cycle(False, str(err))
        logger.error(f"错误信息: {err} 发生错误的行数: {err.__traceback__.tb_lineno}")

    if first_run:
        t = threading.Thread(target=display_info, args=(), daemon=True)
        t.start()
        t2 = threading.Thread(target=adjust_max_request, args=(), daemon=True)
        t2.start()
        first_run = False

    time.sleep(3)
