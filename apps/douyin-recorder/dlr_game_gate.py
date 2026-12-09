# -*- coding: utf-8 -*-
"""
DouyinLiveRecorder 游戏门
─────────────────────────
前台在玩游戏（全屏游戏 / 命中游戏进程清单）时，暂停 DLR 录制：
  - 写入有有效期的游戏暂停信号，阻止新的拉流录制。
  - 请求 DLR 收尾当前拉流。游戏结束或暂停信号过期后按手动配置决定是否继续录制。

检测方式（可二选一/组合）：
  1. 全屏检测（默认开）：前台窗口铺满整个屏幕（覆盖任务栏）= 沉浸式 = 暂停
     用 0.98 阈值区分"真全屏"和"最大化窗口"（最大化窗口不覆盖任务栏，不触发）
  2. 游戏进程清单（默认空）：在 dlr_game_gate_config.json 的 game_exes 加 .exe 名
     用于窗口化游戏。不知道 .exe 名就留空，靠全屏检测兜底。

注意：全屏检测也会把"全屏看视频"判为暂停——符合"前台忙沉浸式就不录"的语义。
      若只想认特定游戏、不认全屏，把 fullscreen_threshold 设为 1.01 即可关闭全屏判定。

用法：常驻运行（计划任务开机自启）。
"""
import atexit
import ctypes
import json
import logging
import os
import re
import signal
import sys
import time
from ctypes import wintypes
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

LOG_DIR = SCRIPT_DIR / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)
# buffering=1：默认块缓冲会让日志长时间滞留在缓冲区里看不到。
_LOG_F = open(LOG_DIR / "dlr_game_gate.log", "a", encoding="utf-8", buffering=1)
sys.stdout = _LOG_F
sys.stderr = _LOG_F

# 第三方依赖必须在 stderr 重定向之后导入。pythonw.exe 丢弃真实 stderr，而
# start-all-hidden.ps1 又是 SilentlyContinue——迁移后 .runtime 漏装 psutil，
# 本脚本从 2026-07-13 起每次开机都在这一行静默崩溃，日志里一个字都没留下。
try:
    import psutil
except ImportError:
    print(
        "缺少依赖 psutil，游戏门无法启动。请执行：\n"
        f'  "{SCRIPT_DIR / ".runtime" / "Scripts" / "python.exe"}" -m pip install psutil',
        file=sys.stderr,
    )
    raise

CONFIG_INI = SCRIPT_DIR / "config" / "config.ini"
GATE_CFG = SCRIPT_DIR / "dlr_game_gate_config.json"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("dlr-gamegate")

RECORD_KEY = "只推送通知不录制(是/否)"

# ---- Win32 前台窗口 ----
user32 = ctypes.windll.user32
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL


def load_gate_cfg():
    default = {
        "game_exes": [],
        "whitelist_exes": ["explorer.exe", "pythonw.exe", "python.exe", "wscript.exe", "cmd.exe", "conhost.exe", "dwm.exe", "msedge.exe", "chrome.exe", "firefox.exe", "opera.exe", "brave.exe", "vivaldi.exe", "msedgewebview2.exe", "vlc.exe", "potplayer.exe", "potplayermini64.exe", "mpc-hc64.exe", "mpc-be64.exe", "mpv.exe", "wmplayer.exe", "winword.exe", "excel.exe", "powerpnt.exe", "onenote.exe", "outlook.exe", "code.exe", "code-insiders.exe", "devenv.exe", "windowsterminal.exe", "wezterm.exe", "alacritty.exe"],
        "fullscreen_threshold": 0.98,
        "check_interval_sec": 10,
        "feishu_notify": False,
        "notify_cooldown_sec": 600,
    }
    if GATE_CFG.exists():
        try:
            default.update(json.loads(GATE_CFG.read_text(encoding="utf-8")))
        except Exception as e:
            log.warning("读 gate 配置失败，用默认: %s", e)
    return default


def get_foreground_info():
    """返回 (pid, proc_name, rect) 或 None。"""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return None
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    name = ""
    try:
        name = psutil.Process(pid.value).name()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass
    return pid.value, name, (rect.left, rect.top, rect.right, rect.bottom)


def is_fullscreen(rect, threshold):
    sw = user32.GetSystemMetrics(0)  # SM_CXSCREEN
    sh = user32.GetSystemMetrics(1)  # SM_CYSCREEN
    if sw <= 0 or sh <= 0:
        return False
    l, t, r, b = rect
    w = r - l
    h = b - t
    return w >= sw * threshold and h >= sh * threshold


def is_gaming(cfg):
    """前台是否在玩游戏。"""
    info = get_foreground_info()
    if not info:
        return False
    _pid, name, rect = info
    name_lower = (name or "").lower()
    if name_lower and name_lower in [x.lower() for x in cfg.get("whitelist_exes", [])]:
        return False
    if name_lower and name_lower in [x.lower() for x in cfg.get("game_exes", [])]:
        return True
    if cfg.get("fullscreen_threshold", 0.98) <= 1.0 and is_fullscreen(rect, cfg.get("fullscreen_threshold", 0.98)):
        return True
    return False


def read_disable_record():
    if not CONFIG_INI.exists():
        return "否"
    try:
        text = CONFIG_INI.read_text(encoding="utf-8-sig", errors="ignore")
        m = re.search(r"^" + re.escape(RECORD_KEY) + r"\s*=\s*(\S+)", text, re.MULTILINE)
        return m.group(1) if m else "否"
    except Exception:
        return "否"


def set_disable_record(value):
    """原子写 config.ini 的「只推送通知不录制」行。value: '是' or '否'。"""
    if not CONFIG_INI.exists():
        log.warning("config.ini 不存在，无法翻转。")
        return False
    try:
        raw = CONFIG_INI.read_bytes()
        bom = b"\xef\xbb\xbf" if raw[:3] == b"\xef\xbb\xbf" else b""
        text = raw.decode("utf-8-sig", errors="ignore")
        pat = r"^(" + re.escape(RECORD_KEY) + r"\s*=\s*)[^\r\n]*"
        new_text, n = re.subn(pat, lambda m: m.group(1) + value, text, count=1, flags=re.MULTILINE)
        if n == 0:
            log.warning("config.ini 里没找到「%s」行。", RECORD_KEY)
            return False
        tmp = CONFIG_INI.with_suffix(".ini.tmp")
        tmp.write_bytes(bom + new_text.encode("utf-8"))
        # DLR 主进程和杀软会短暂持有 config.ini，os.replace 撞上就是 WinError 5。
        # 不重试的话失败率约 5%，而调用方一旦忽略返回值，录制状态就和日志对不上。
        for attempt in range(5):
            try:
                os.replace(tmp, CONFIG_INI)
                return True
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.3)
        return False
    except Exception as e:
        log.error("翻转 config.ini 失败: %s", e)
        try:
            CONFIG_INI.with_suffix(".ini.tmp").unlink(missing_ok=True)
        except OSError:
            pass
        return False


def _is_live_input_command(command_line):
    """Distinguish live capture FFmpeg from local package/transcode jobs."""
    args = [str(item) for item in (command_line or [])]
    for index, item in enumerate(args[:-1]):
        if item == "-i" and args[index + 1].lower().startswith(
                ("http://", "https://", "rtmp://", "rtmps://")):
            return True
    return False


def kill_dlr_ffmpeg():
    """Ask the owning recorder to flush first; hard-stop only unresponsive capture."""
    from src.recording_runtime import atomic_write_json
    killed = 0
    for p in psutil.process_iter(["pid", "cmdline"]):
        try:
            cl = " ".join(p.info.get("cmdline") or [])
            entry = str(SCRIPT_DIR / 'start_headless.py').lower().replace('/', '\\')
            if entry in cl.lower().replace('/', '\\'):
                captures = []
                for child in p.children(recursive=True):
                    try:
                        child_command = child.cmdline()
                        if (child.name().lower() == "ffmpeg.exe"
                                and _is_live_input_command(child_command)):
                            atomic_write_json(LOG_DIR / 'stop_capture' / f'{child.pid}.json', {
                                'created': child.create_time(), 'requested_at': time.time(),
                            })
                            captures.append(child)
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        continue
                stopped, remaining = psutil.wait_procs(captures, timeout=18)
                killed += len(stopped)
                for child in remaining:
                    try:
                        child.kill()
                        killed += 1
                        log.warning("优雅停止超时，强制结束拉流 pid=%s", child.pid)
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
                for child in captures:
                    try:
                        (LOG_DIR / 'stop_capture' / f'{child.pid}.json').unlink(missing_ok=True)
                    except OSError:
                        pass
                break
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return killed


def load_feishu_creds():
    creds = {"app_id": "", "app_secret": "", "chat_id": ""}
    try:
        import configparser
        cp = configparser.ConfigParser()
        cp.read(CONFIG_INI, encoding="utf-8-sig")
        if cp.has_section("推送配置"):
            creds["app_id"] = cp.get("推送配置", "飞书应用AppID", fallback="").strip()
            creds["app_secret"] = cp.get("推送配置", "飞书应用AppSecret", fallback="").strip()
            creds["chat_id"] = cp.get("推送配置", "飞书群聊ChatID", fallback="").strip()
    except Exception:
        pass
    return creds


def send_feishu(text):
    creds = load_feishu_creds()
    if not all(creds.values()):
        return
    try:
        import urllib.request
        req = urllib.request.Request(
            "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal",
            data=json.dumps({"app_id": creds["app_id"], "app_secret": creds["app_secret"]}).encode(),
            headers={"Content-Type": "application/json; charset=utf-8"},
        )
        tok = json.loads(urllib.request.urlopen(req, timeout=10).read()).get("tenant_access_token", "")
        if not tok:
            return
        req2 = urllib.request.Request(
            "https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type=chat_id",
            data=json.dumps({"receive_id": creds["chat_id"], "msg_type": "text",
                             "content": json.dumps({"text": text})}).encode(),
            headers={"Content-Type": "application/json; charset=utf-8", "Authorization": f"Bearer {tok}"},
        )
        urllib.request.urlopen(req2, timeout=10).read()
    except Exception as e:
        log.error("飞书通知失败: %s", e)


def publish_game_pause(paused, interval=10):
    from src.recording_runtime import atomic_write_json
    marker = LOG_DIR / "dlr_game_pause.json"
    if paused:
        atomic_write_json(marker, {"expires_at": time.time() + max(60, interval * 3)})
    else:
        marker.unlink(missing_ok=True)


def restore_on_exit():
    try:
        publish_game_pause(False)
    except OSError as exc:
        log.warning("游戏暂停信号未能清除，将自动过期：%s", type(exc).__name__)


def _term_handler(_signum, _frame):
    # atexit 不响应信号，转成 SystemExit 才能让 restore_on_exit 跑起来。
    sys.exit(0)


def main():
    cfg = load_gate_cfg()
    interval = max(int(cfg.get("check_interval_sec", 10)), 3)
    atexit.register(restore_on_exit)
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _term_handler)
        except (ValueError, OSError):
            pass
    log.info("DLR 游戏门启动：每 %ds 检测前台。全屏阈值=%.2f 游戏清单=%s",
             interval, cfg.get("fullscreen_threshold", 0.98), cfg.get("game_exes", []))
    gaming = None
    last_notify = 0.0
    while True:
        try:
            now_gaming = is_gaming(cfg)
            if now_gaming:
                publish_game_pause(True, interval)
                stopped = kill_dlr_ffmpeg()
                if not gaming:
                    log.warning("检测到游戏，已暂停拉流录制（本次结束 %d 个）。", stopped)
                    if cfg.get("feishu_notify") and time.time() - last_notify > cfg.get("notify_cooldown_sec", 600):
                        send_feishu("🎮 检测到游戏，已临时暂停抖音录制（仍会推送开播通知）。")
                        last_notify = time.time()
            elif gaming is not False:
                publish_game_pause(False)
                if gaming:
                    log.info("游戏暂停已解除，录制继续遵守手动设置。")
                    if cfg.get("feishu_notify") and time.time() - last_notify > cfg.get("notify_cooldown_sec", 600):
                        send_feishu("🎮 游戏暂停已解除，录制继续遵守手动设置。")
                        last_notify = time.time()
            gaming = now_gaming
        except Exception as e:
            log.exception("游戏门异常: %s", e)
        time.sleep(interval)


if __name__ == "__main__":
    main()
