#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
B 站动态更新检测 → 飞书推送（增强版）

特性：
- 拉取指定 UP 主的空间动态，发现新动态即推送至飞书（富文本 post）。
- 增量去重（data/seen.json）；首次运行只记录不推送，避免历史刷屏。
- 内置定时循环 / --once 单次 / --init 仅记录 / --backfill N 回溯 N 条历史。
- 关键词过滤：any / all / regex 三模式 + exclude 黑名单。
- 推送聚合：同轮多条新动态合并为一条消息，避免刷屏。
- 静默时段：hold（累积补推）或 skip（丢弃）。
- 网络重试 + 指数退避；Cookie 失效自动飞书告警（带冷却）。
- 敏感信息支持环境变量；日志落盘轮转 + Cookie 脱敏。
- 转发动态嵌套解析、视频字段补全（BV号/时长/播放量）、图片张数统计。

用法：
    python bili_dynamic_watch.py                  # 常驻定时循环
    python bili_dynamic_watch.py --once           # 检测一轮后退出
    python bili_dynamic_watch.py --init           # 仅把当前最新动态写入 seen.json，不推送
    python bili_dynamic_watch.py --backfill 5     # 启动时把每个 UP 最近 5 条历史动态也推送一次
"""

# ── 强制禁用代理（脚本不需要走代理，避免 v2rayN 关闭后 requests 读系统代理导致连接失败）──
import os as _os
for _proxy_var in ('HTTP_PROXY', 'http_proxy', 'HTTPS_PROXY', 'https_proxy', 'ALL_PROXY', 'all_proxy'):
    _os.environ.pop(_proxy_var, None)

import argparse
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import signal
import uuid
import subprocess
import sys
import time
from datetime import datetime, time as dtime
from logging.handlers import RotatingFileHandler
from pathlib import Path

_MONITOR_SUITE_ROOT = Path(__file__).resolve().parents[2]
if str(_MONITOR_SUITE_ROOT) not in sys.path:
    sys.path.insert(0, str(_MONITOR_SUITE_ROOT))
from shared.robin_relay import notify_robin_async
from shared import bili_auth


def _reexec_project_venv():
    """Ensure legacy launchers hand execution to the project-owned runtime."""
    base_dir = Path(__file__).resolve().parent
    executable_name = "pythonw.exe" if Path(sys.executable).name.lower() == "pythonw.exe" else "python.exe"
    targets = [
        base_dir / ".runtime" / "Scripts" / executable_name,
        base_dir / ".venv" / "Scripts" / executable_name,
    ]
    for target in targets:
        try:
            if target.exists() and Path(sys.executable).resolve() != target.resolve():
                args = [str(target), str(Path(__file__).resolve()), *sys.argv[1:]]
                if os.name == "nt":
                    raise SystemExit(subprocess.call(args))
                os.execv(str(target), args)
        except OSError:
            continue


_reexec_project_venv()

import requests
import psutil
import yaml

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ai_judge as ai_judge_mod
from config_model import Config
from delivery_store import DeliveryStore

# ----------------------------- 路径 -----------------------------
BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.yaml"
DATA_DIR = BASE_DIR / "data"
SEEN_PATH = DATA_DIR / "seen.json"
CONTENT_FINGERPRINTS_PATH = DATA_DIR / "content_fingerprints.json"
EDIT_HISTORY_PATH = DATA_DIR / "edited_dynamics.jsonl"
UNKNOWN_SCHEMA_DIR = DATA_DIR / "unknown_dynamic_schemas"
ALERT_PATH = DATA_DIR / "alert_state.json"
PENDING_PATH = DATA_DIR / "pending.json"
HEARTBEAT_PATH = DATA_DIR / "heartbeat.txt"
LOCK_PATH = DATA_DIR / "bili_watch.lock"
STATE_DB_PATH = DATA_DIR / "delivery.db"
HEALTH_PATH = DATA_DIR / "health.json"
SELF_CHECK_PATH = DATA_DIR / "self_check.json"

# ----------------------------- 常量 -----------------------------
BILI_SPACE_API = "https://api.bilibili.com/x/polymer/web-dynamic/v1/feed/space"
DYNAMIC_URL_TMPL = "https://t.bilibili.com/{id_str}"

# 飞书 post 消息上限（经验值，防止触发接口限制）
FEISHU_POST_MAX_LINES = 50
FEISHU_POST_MAX_LINE_LEN = 800

# 视为「鉴权失效」的 B 站业务码（触发 Cookie 告警）
AUTH_FAIL_CODES = {-101}
RISK_CONTROL_CODES = {-412, -352}

# 开播类动态类型：B 站开播时会发一条"假动态"，已有直播间检测脚本的场景应跳过
LIVE_DYNAMIC_TYPES = {"DYNAMIC_TYPE_LIVE", "DYNAMIC_TYPE_LIVE_RCMD"}

# 动态类型 → 中文标签
DYNAMIC_TYPE_LABEL = {
    "DYNAMIC_TYPE_AV": "投稿视频",
    "DYNAMIC_TYPE_PGC": "番剧",
    "DYNAMIC_TYPE_COURSES": "课程",
    "DYNAMIC_TYPE_WORD": "纯文字",
    "DYNAMIC_TYPE_DRAW": "图片动态",
    "DYNAMIC_TYPE_ARTICLE": "专栏",
    "DYNAMIC_TYPE_MUSIC": "音乐",
    "DYNAMIC_TYPE_COMMON_SQUARE": "综合",
    "DYNAMIC_TYPE_LIVE_RCMD": "直播",
    "DYNAMIC_TYPE_LIVE": "直播",
    "DYNAMIC_TYPE_FORWARD": "转发",
}

log = logging.getLogger("bili-dynamic")


# ============================================================
# 工具：配置加载（支持 ${ENV:default} 占位符）
# ============================================================
_ENV_PATTERN = re.compile(r"\$\{([A-Z0-9_]+)(?::([^}]*))?\}")


def _expand_env(value):
    """递归把字符串里的 ${ENV:default} 替换成环境变量值。"""
    if isinstance(value, str):
        def _sub(m):
            name, default = m.group(1), m.group(2) or ""
            return os.environ.get(name, default)
        return _ENV_PATTERN.sub(_sub, value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


def load_config(validate: bool = True, fatal: bool = True):
    if not CONFIG_PATH.exists():
        message = f"配置文件不存在：{CONFIG_PATH}"
        if fatal:
            print(f"[FATAL] {message}")
            print("请参考模板创建配置后重试。")
            raise SystemExit(1)
        raise FileNotFoundError(message)
    try:
        with CONFIG_PATH.open("r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
    except Exception as exc:
        if fatal:
            print(f"[FATAL] 配置文件读取失败：{exc}")
            raise SystemExit(1) from exc
        raise
    cfg = _expand_env(raw)

    if validate:
        try:
            cfg = Config.model_validate(cfg).model_dump()
        except Exception as e:
            if fatal:
                print(f"[FATAL] 配置文件校验失败：{e}")
                raise SystemExit(1) from e
            raise ValueError(f"配置文件校验失败：{e}") from e

    if cfg.get("cookies_from_secure_store"):
        _load_backup_login(cfg)

    # 提示性校验
    feishu_cfg = cfg.get("feishu") or {}
    has_webhook = bool(feishu_cfg.get("webhook")) and "PUT_YOUR_TOKEN_HERE" not in feishu_cfg["webhook"]
    has_app = bool(feishu_cfg.get("app_id") and feishu_cfg.get("app_secret") and feishu_cfg.get("chat_id"))
    if not (has_webhook or has_app):
        log.warning("feishu.webhook 与 app 模式均未配置有效值，推送将被跳过（可用于干跑测试）。")
    if not cfg.get("watch_list"):
        log.warning("watch_list 为空，没有要监听的 UP 主。")
    cookies = cfg.get("cookies") or {}
    sessdata = cookies.get("SESSDATA") or ""
    if not sessdata or sessdata == "PUT_YOUR_SESSDATA_HERE":
        log.warning("未配置可用的备用 B 站登录态；本次仅尝试匿名抓取。")
    return cfg


def _load_backup_login(cfg):
    try:
        cfg['cookies'] = bili_auth.dynamic_cookies()
        cfg.pop('_backup_login_error', None)
    except Exception as error:
        cfg['_backup_login_error'] = type(error).__name__
        cfg.setdefault('cookies', {})


def _config_revision(path=CONFIG_PATH):
    """Return a cheap revision marker without reading or parsing the file."""
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size


class _HotConfigReloader:
    """Validate and publish config changes while retaining the last good copy."""

    def __init__(self, current_cfg, path=CONFIG_PATH, loader=None):
        self.current_cfg = current_cfg
        self.path = path
        self.loader = loader or (lambda: load_config(fatal=False))
        try:
            self.observed_revision = self._revision()
        except OSError:
            self.observed_revision = None

    def _revision(self):
        return (_config_revision(self.path),
                bili_auth.store_revision() if self.current_cfg.get("cookies_from_secure_store") else None)

    def reload_if_changed(self):
        try:
            revision = self._revision()
        except OSError as exc:
            revision = ("missing", str(exc))

        if revision == self.observed_revision:
            return None

        # Remember an invalid revision too, otherwise the same broken file
        # would fill the log every two seconds. A later edit gets a new marker.
        self.observed_revision = revision
        try:
            candidate = self.loader()
        except Exception as exc:
            log.error("配置热加载失败，继续使用上一份有效配置：%s", exc)
            return None

        if candidate == self.current_cfg:
            log.info("检测到配置文件更新，校验通过且有效内容未变化。")
            return None

        old_mids = {str(item.get("mid")) for item in self.current_cfg.get("watch_list", [])}
        new_mids = {str(item.get("mid")) for item in candidate.get("watch_list", [])}
        added = sorted(new_mids - old_mids)
        removed = sorted(old_mids - new_mids)
        self.current_cfg = candidate
        log.info(
            "配置变更校验通过，将在下一检测轮次应用：监听 %d 个 UP（新增 %d，移除 %d）。",
            len(candidate.get("watch_list", [])), len(added), len(removed),
        )
        if added:
            log.info("新增 UID 将先建立历史基线，不补推旧动态：%s", ", ".join(added))
        return candidate


# ============================================================
# 工具：日志
# ============================================================
def setup_logging(cfg, debug=False):
    log.setLevel(logging.DEBUG if debug else logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s", "%Y-%m-%d %H:%M:%S")

    # 控制台
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    log.addHandler(sh)

    # 文件（轮转）
    log_cfg = cfg.get("logging") or {}
    if log_cfg.get("to_file", True):
        file_path = BASE_DIR / (log_cfg.get("file_path") or "logs/bili.log")
        file_path.parent.mkdir(parents=True, exist_ok=True)
        max_bytes = int(log_cfg.get("max_mb", 10)) * 1024 * 1024
        backup = int(log_cfg.get("backup_count", 5))
        fh = RotatingFileHandler(file_path, maxBytes=max_bytes, backupCount=backup, encoding="utf-8")
        fh.setFormatter(fmt)
        log.addHandler(fh)


class SecretFilter(logging.Filter):
    """日志里对敏感串做脱敏（Cookie、webhook token 等）。"""
    SENSITIVE_KEYS = ("SESSDATA", "bili_jct", "buvid3", "secret", "app_secret", "app_id", "chat_id", "api_key")
    # 飞书 webhook: .../hook/xxxxxxxx-xxxx-xxxx
    WEBHOOK_TOKEN_RE = re.compile(r"(open-apis/bot/v2/hook/)([a-f0-9-]+)", re.IGNORECASE)
    # Bearer token 脱敏
    BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._-]+", re.IGNORECASE)

    def filter(self, record):
        try:
            msg = record.getMessage()
            for k in self.SENSITIVE_KEYS:
                if k in msg:
                    # 简单替换出现的等号赋值场景
                    msg = re.sub(rf"{k}['\"]?\s*[:=]\s*['\"]?[^'\"\s,]+", f"{k}=***", msg)
            # 脱敏 webhook URL 中的 token
            msg = self.WEBHOOK_TOKEN_RE.sub(r"\1***", msg)
            # 脱敏 Bearer token
            msg = self.BEARER_RE.sub(r"\1***", msg)
            record.msg = msg
            record.args = ()
        except Exception:
            pass
        return True


# ============================================================
# 工具：状态文件读写
# ============================================================
def _load_json(path, default):
    if not path.exists():
        return default
    try:
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        log.warning("%s 读取失败，当作默认值：%s", path.name, e)
        return default


def _save_json(path, data):
    """原子写：先写临时文件再替换，失败不抛异常（只记日志）。
    避免写盘异常冒泡杀死主循环（尤其在 finally 块里调用时）。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)  # 原子替换：要么完整新文件，要么保持旧文件
        return True
    except OSError as e:
        log.error("状态文件写入失败（%s）：%s", path, e)
        return False


def load_seen():
    return _load_json(SEEN_PATH, {})


def save_seen(seen):
    return _save_json(SEEN_PATH, seen)


def _schema_shape(value, depth=0):
    """只保留 JSON 结构和标量类型，不落盘正文、昵称等原始内容。"""
    if depth >= 6:
        return type(value).__name__
    if isinstance(value, dict):
        return {str(k): _schema_shape(v, depth + 1)
                for k, v in sorted(value.items(), key=lambda pair: str(pair[0]))[:80]}
    if isinstance(value, list):
        return [_schema_shape(value[0], depth + 1)] if value else []
    if value is None:
        return "null"
    return type(value).__name__


def snapshot_unknown_dynamic_schema(item, directory=None):
    """为未知动态类型保存脱敏结构样本；相同结构只保存并提醒一次。"""
    dyn_type = str((item or {}).get("type") or "UNKNOWN")
    if dyn_type in DYNAMIC_TYPE_LABEL:
        return None
    shape = _schema_shape(item or {})
    encoded = json.dumps(shape, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    schema_hash = hashlib.sha256(encoded.encode("utf-8")).hexdigest()[:12]
    safe_type = re.sub(r"[^A-Za-z0-9_-]+", "_", dyn_type)[:60] or "UNKNOWN"
    target_dir = Path(directory) if directory is not None else UNKNOWN_SCHEMA_DIR
    path = target_dir / f"{safe_type}_{schema_hash}.json"
    if path.exists():
        return path
    payload = {
        "schema_version": 1,
        "dynamic_type": dyn_type,
        "schema_hash": schema_hash,
        "first_seen_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "shape": shape,
    }
    if _save_json(path, payload):
        log.warning("发现未知动态结构 %s，已脱敏留样：%s", dyn_type, path)
        return path
    return None


def _fingerprint_payload(parsed):
    """选取真正代表内容的稳定字段，排除播放量和 AI 临时字段。"""
    if not parsed:
        return {}
    origin = parsed.get("origin")
    return {
        "type": parsed.get("type") or "",
        "author_name": parsed.get("author_name") or "",
        "desc_text": parsed.get("desc_text") or "",
        "major_title": parsed.get("major_title") or "",
        "bvid": parsed.get("bvid") or "",
        "duration": parsed.get("duration") or "",
        "tname": parsed.get("tname") or "",
        "pictures": list(parsed.get("pictures") or []),
        "origin": _fingerprint_payload(origin) if origin else None,
    }


def content_fingerprint(parsed):
    payload = _fingerprint_payload(parsed)
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _append_jsonl(path, payload):
    try:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")
            f.flush()
            os.fsync(f.fileno())
        return True
    except OSError as e:
        log.error("追加记录失败（%s）：%s", path, e)
        return False


def track_dynamic_edits(mid, watch_name, parsed_list, fingerprints,
                        history_path=EDIT_HISTORY_PATH, keep_recent=50,
                        persist_history=True):
    """更新内容指纹，并把已见动态的真实内容变化追加到审计记录。"""
    mid = str(mid)
    previous = fingerprints.get(mid)
    if not isinstance(previous, dict):
        previous = {}
    updated = {}
    changes = []
    for parsed in list(parsed_list or [])[:max(1, int(keep_recent or 50))]:
        dynamic_id = str(parsed.get("id_str") or "")
        if not dynamic_id:
            continue
        current = content_fingerprint(parsed)
        old = previous.get(dynamic_id)
        updated[dynamic_id] = current
        if old and old != current:
            entry = {
                "detected_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "mid": mid,
                "watch_name": watch_name or "",
                "dynamic_id": dynamic_id,
                "url": parsed.get("url") or "",
                "before_fingerprint": old,
                "after_fingerprint": current,
                "current_content": _fingerprint_payload(parsed),
            }
            changes.append(entry)
            if persist_history:
                _append_jsonl(history_path, entry)
    fingerprints[mid] = updated
    for entry in changes:
        log.warning("[%s/%s] 已见动态内容发生变化：%s", watch_name or mid, mid, entry["url"])
    return changes


# ============================================================
# HTTP：带重试的请求 + 风控识别
# ============================================================
class AuthExpiredError(RuntimeError):
    """B 站登录态失效（-101 未登录）。"""


class RiskControlError(RuntimeError):
    """B 站 HTTP/API 风控（412/-352）；不等同于 Cookie 过期。"""


def _is_retryable_http(resp):
    """是否值得对 HTTP 层重试。"""
    return resp.status_code in (500, 502, 503, 504, 429)


def http_get(url, headers, params, cookies, timeout, retry_cfg, session=None):
    """带指数退避重试的 GET；HTTP 412 是风控，不等于登录过期。"""
    max_attempts = max(int((retry_cfg or {}).get("max_attempts", 3)), 1)
    base_delay = float((retry_cfg or {}).get("base_delay", 2))
    backoff = float((retry_cfg or {}).get("backoff", 2.0))
    session = session or requests

    last_exc = None
    for attempt in range(1, max_attempts + 1):
        try:
            resp = session.get(url, headers=headers, params=params, cookies=cookies, timeout=timeout)
        except requests.RequestException as e:
            last_exc = e
            log.debug("HTTP 异常（第 %d 次）：%s", attempt, e)
        else:
            # 412：B站风控，交给上层兜底，不在同一身份上连续重试。
            if resp.status_code == 412:
                raise RiskControlError(
                    "B站返回 HTTP 412 风控（request was banned）；请检查请求频率、IP、UA 和登录态。"
                )
            if _is_retryable_http(resp) and attempt < max_attempts:
                log.debug("HTTP %d（第 %d 次），稍后重试。", resp.status_code, attempt)
            else:
                return resp
        # 退避
        if attempt < max_attempts:
            delay = base_delay * (backoff ** (attempt - 1))
            time.sleep(delay)
    # 全部失败
    if last_exc:
        raise last_exc
    return resp


# ============================================================
# B 站动态拉取
# ============================================================
BUVID_CACHE_PATH = DATA_DIR / "buvid.json"
# buvid3 有效期约 30 天，保守用 7 天
BUVID_TTL = 7 * 24 * 3600
ANONYMOUS_CACHE_PATH = DATA_DIR / "anonymous_session.json"
ANONYMOUS_COOKIE_KEYS = {"buvid3", "buvid4", "b_nut", "_uuid", "b_lsid", "buvid_fp",
                         "bili_ticket", "bili_ticket_expires"}
_anonymous_session = {}
_anonymous_reprobe_at = {}
ANONYMOUS_REPROBE_SECONDS = 3600


def anonymous_cookies(ua, timeout, persist_cache=True):
    """Cached visitor identity only; never reuse a logged-in Session/cookie jar.

    Uses the normal visitor fingerprint/ticket endpoints, as RSSHub does. No
    browser, captcha solving, account identifiers or per-request device rotation.
    """
    global _anonymous_session
    now = time.time()
    cached = _anonymous_session or _load_json(ANONYMOUS_CACHE_PATH, {})
    if cached.get('ua') == ua and cached.get('expires_at', 0) > now:
        visitor = {key: value for key, value in (cached.get('cookies') or {}).items()
                   if key in ANONYMOUS_COOKIE_KEYS and value}
        if visitor.get('buvid3'):
            return visitor
        raise RuntimeError('匿名访客会话初始化暂不可用')
    try:
        with requests.Session() as session:
            headers = {'User-Agent': ua, 'Referer': 'https://www.bilibili.com/'}
            response = session.get('https://api.bilibili.com/x/frontend/finger/spi',
                                   headers=headers, timeout=timeout)
            response.raise_for_status()
            payload = response.json()
            finger = payload.get('data') or {}
            if payload.get('code') != 0 or not finger.get('b_3'):
                raise RuntimeError('匿名访客标识未返回')
            from urllib.parse import quote
            visitor = {'buvid3': finger['b_3'], 'b_nut': str(int(now)),
                       '_uuid': str(uuid.uuid4()).upper() + 'infoc',
                       'b_lsid': uuid.uuid4().hex[:8].upper() + '_' + format(int(now * 1000), 'X'),
                       'buvid_fp': uuid.uuid4().hex}
            if finger.get('b_4'):
                visitor['buvid4'] = quote(finger['b_4'], safe='')
            expires_at = now + 6 * 3600
            try:
                timestamp = int(now)
                # Public Web-ticket protocol key, not an account credential.
                signature = hmac.new(b'XgwSnGZ1p', f'ts{timestamp}'.encode(), hashlib.sha256).hexdigest()
                ticket_response = session.post(
                    'https://api.bilibili.com/bapis/bilibili.api.ticket.v1.Ticket/GenWebTicket',
                    params={'key_id': 'ec02', 'hexsign': signature, 'context[ts]': timestamp, 'csrf': ''},
                    headers=headers, timeout=min(timeout, 5))
                ticket_response.raise_for_status()
                ticket_body = ticket_response.json()
                ticket = ticket_body.get('data') or {}
                expiration = float(ticket.get('created_at', now)) + float(ticket.get('ttl', 0))
                if ticket_body.get('code') == 0 and ticket.get('ticket') and expiration > now:
                    visitor.update(bili_ticket=ticket['ticket'], bili_ticket_expires=str(int(expiration)))
                    expires_at = min(expiration, now + 86400)
            except (requests.RequestException, ValueError, TypeError):
                log.debug('匿名票据暂不可用，仍可使用访客标识尝试一次。')
    except (requests.RequestException, ValueError, TypeError, RuntimeError):
        _anonymous_session = {'ua': ua, 'expires_at': now + 300, 'cookies': {}}
        raise RuntimeError('匿名访客会话初始化暂不可用') from None
    _anonymous_session = {'ua': ua, 'expires_at': expires_at, 'cookies': visitor}
    if persist_cache:
        _save_json(ANONYMOUS_CACHE_PATH, _anonymous_session)
    return dict(visitor)


class DynamicFetchResult(list):
    def __init__(self, items, mode, anonymous_failure=''):
        super().__init__(items)
        self.fetch_mode = mode
        self.anonymous_failure = anonymous_failure


def _ensure_buvid3(cookies, ua, timeout, persist_cache=True):
    """若缺少 buvid3，优先用落盘缓存，缓存过期或无缓存时访问 B 站首页获取。"""
    if cookies.get("buvid3"):
        return

    # 尝试读落盘缓存
    cached = _load_json(BUVID_CACHE_PATH, {})
    if cached.get("buvid3") and time.time() - cached.get("ts", 0) < BUVID_TTL:
        cookies["buvid3"] = cached["buvid3"]
        if cached.get("b_nut"):
            cookies["b_nut"] = cached["b_nut"]
        log.debug("使用缓存 buvid3")
        return

    try:
        session = requests.Session()
        headers = {"User-Agent": ua, "Referer": "https://www.bilibili.com/"}
        session.get("https://www.bilibili.com", headers=headers, timeout=timeout)
        extra = session.cookies.get_dict()
        if extra.get("buvid3"):
            cookies["buvid3"] = extra["buvid3"]
            if extra.get("b_nut"):
                cookies["b_nut"] = extra["b_nut"]
            if persist_cache:
                _save_json(BUVID_CACHE_PATH, {
                    "buvid3": extra["buvid3"],
                    "b_nut": extra.get("b_nut", ""),
                    "ts": time.time(),
                })
            log.debug("已获取并缓存 buvid3")
    except Exception as e:
        log.debug("自动获取 buvid3 失败：%s", e)


def _parse_feed_response(resp):
    """解析 feed/space 响应，返回 (items, next_offset, has_more)。"""
    ctype = resp.headers.get("Content-Type", "")
    if "json" not in ctype:
        raise RuntimeError(f"B站返回非 JSON 内容（Content-Type={ctype}，疑似风控页）。")
    data = resp.json()
    code = data.get("code")
    if code in AUTH_FAIL_CODES:
        raise AuthExpiredError(f"B站鉴权失败 code={code} msg={data.get('message')}")
    if code in RISK_CONTROL_CODES:
        raise RiskControlError(f"B站触发风控 code={code} msg={data.get('message')}")
    if code != 0:
        raise RuntimeError(f"B站接口错误 code={code} msg={data.get('message')}")
    feed_data = data.get("data")
    if not isinstance(feed_data, dict) or 'items' not in feed_data:
        raise RuntimeError('B站响应缺少动态列表，不能当作无动态')
    items = feed_data.get("items") or []
    if not isinstance(items, list):
        raise RuntimeError('B站动态列表类型异常')
    offset = feed_data.get("offset") or ""
    has_more = feed_data.get("has_more", False)
    return items, offset, has_more


def check_login_state(cfg):
    """Bounded login validation, independent of anonymous feeds and WBI cache.

    A public feed (or anonymous nav WBI keys) can succeed after SESSDATA expires.
    Network/risk-control failures are unknown, never evidence of an expired login.
    This does not block public-feed collection or change the polling interval.
    """
    result = {"ok": None, "checked_at_ts": time.time(), "error_type": ""}
    cookies = {key: value for key, value in (cfg.get("cookies") or {}).items()
               if value and value != "PUT_YOUR_SESSDATA_HERE"}
    if not cookies.get("SESSDATA"):
        return dict(result, ok=False, error_type="missing_cookie")
    try:
        response = http_get(
            "https://api.bilibili.com/x/web-interface/nav",
            {"User-Agent": cfg.get("user_agent") or "Mozilla/5.0",
             "Referer": "https://www.bilibili.com/"},
            {}, cookies, cfg.get("request_timeout") or 10, {"max_attempts": 1},
        )
        response.raise_for_status()
        payload = response.json()
        code = payload.get("code")
        result["code"] = code
        logged_in = (payload.get("data") or {}).get("isLogin")
        if code in AUTH_FAIL_CODES or (code == 0 and logged_in is False):
            return dict(result, ok=False, error_type="auth")
        if code == 0 and logged_in is True:
            return dict(result, ok=True)
        return dict(result, error_type="risk_control" if code in RISK_CONTROL_CODES else "invalid_response")
    except RiskControlError:
        return dict(result, error_type="risk_control")
    except (requests.RequestException, ValueError, TypeError, AttributeError):
        return dict(result, error_type="request_failed")


def login_state_for_cycle(cfg, cycle_health):
    """Anonymous success must not cause a logged-in nav request every round.

    Validate when the fallback was used, credentials changed, or once a day.
    An absent optional login is not a broken anonymous feed.
    """
    if not (cfg.get('cookies') or {}).get('SESSDATA'):
        return None
    previous = (_load_json(HEALTH_PATH, {}) or {}).get('login_state') or {}
    try:
        revision = (bili_auth.store_revision() if cfg.get('cookies_from_secure_store')
                    else _config_revision(CONFIG_PATH))
    except OSError:
        revision = None
    revision = list(revision) if revision else None
    fallback_used = any(item.get('fetch_mode') in ('cookie_fallback', 'cookie_failed')
                        and item.get('anonymous_failure') != 'anonymous_cooldown'
                        for item in (cycle_health.get('targets') or {}).values())
    if (fallback_used or not previous or time.time() - previous.get('checked_at_ts', 0) >= 86400
            or previous.get('credential_revision') != revision):
        return dict(check_login_state(cfg), credential_revision=revision, cached=False)
    return dict(previous, cached=True)


WBI_KEYS_CACHE_PATH = DATA_DIR / "wbi_keys.json"
# wbi keys 有效期约 1 天，保守用 12 小时
WBI_KEYS_TTL = 12 * 3600


def _get_wbi_keys(session, cookies, headers, timeout, persist_cache=True):
    """带 TTL 缓存的 WBI keys 获取：先读落盘，过期/无再请求 nav。"""
    cached = _load_json(WBI_KEYS_CACHE_PATH, {})
    if cached.get("img_key") and cached.get("sub_key") and time.time() - cached.get("ts", 0) < WBI_KEYS_TTL:
        return cached["img_key"], cached["sub_key"]

    import bili_sign
    try:
        img_key, sub_key = bili_sign.fetch_nav_keys(session, cookies=cookies, headers=headers, timeout=timeout)
    except AuthExpiredError:
        # Cookie 失效，旧缓存签名也无效，直接向上抛
        raise
    except Exception as e:
        # nav 请求失败（网络问题等）时若有旧缓存，降级用旧缓存继续
        if cached.get("img_key") and cached.get("sub_key"):
            cache_age = int(time.time() - cached.get("ts", 0))
            log.warning("nav 请求失败（%s），回退 %d 秒前的旧 WBI 缓存", e, cache_age)
            return cached["img_key"], cached["sub_key"]
        raise RuntimeError(f"获取 B 站 WBI keys 失败：{e}")
    if persist_cache:
        _save_json(WBI_KEYS_CACHE_PATH, {"img_key": img_key, "sub_key": sub_key, "ts": time.time()})
    return img_key, sub_key


def fetch_dynamics(mid, ua, timeout, cookies, retry_cfg, limit=None, persist_cache=True):
    """Anonymous first. One authenticated fallback, including empty responses.

    Never combine a partial anonymous pagination result with a logged-in result:
    restart the whole fetch with the fallback identity, then deduplicate normally.
    """
    visitor = {}
    anonymous_error = None
    retry_key = (str(mid), ua)
    if cookies.get('SESSDATA') and time.monotonic() < _anonymous_reprobe_at.get(retry_key, 0):
        try:
            fallback = dict(cookies)
            _ensure_buvid3(fallback, ua, timeout, persist_cache=persist_cache)
            items = _fetch_dynamics_once(mid, ua, timeout, fallback, retry_cfg,
                                         limit=limit, persist_cache=persist_cache)
            return DynamicFetchResult(items, 'cookie_fallback', 'anonymous_cooldown')
        except Exception as error:
            # A stale fallback is not permission to skip anonymous access.
            _anonymous_reprobe_at.pop(retry_key, None)
            previous_fallback_error = error
    else:
        previous_fallback_error = None
    try:
        visitor = anonymous_cookies(ua, timeout, persist_cache=persist_cache)
        items = _fetch_dynamics_once(mid, ua, timeout, visitor, {'max_attempts': 1},
                                     limit=limit, persist_cache=persist_cache)
        if items:
            return DynamicFetchResult(items, 'anonymous')
        reason = 'empty_response'
    except Exception as error:
        anonymous_error = error
        reason = type(error).__name__
    if previous_fallback_error is not None:
        previous_fallback_error.fetch_mode = 'cookie_failed'
        previous_fallback_error.anonymous_failure = reason
        raise previous_fallback_error
    if not cookies.get('SESSDATA'):
        if anonymous_error:
            raise anonymous_error
        raise RuntimeError('匿名返回空结果，且没有登录态可复核；本轮结果待确认')
    fallback = dict(visitor, **cookies)
    try:
        _ensure_buvid3(fallback, ua, timeout, persist_cache=persist_cache)
        items = _fetch_dynamics_once(mid, ua, timeout, fallback, retry_cfg,
                                     limit=limit, persist_cache=persist_cache)
    except Exception as error:
        error.fetch_mode = 'cookie_failed'
        error.anonymous_failure = reason
        raise
    log.info('[%s] 匿名%s，已用Cookie复核，返回 %d 条。', mid,
             '返回空结果' if reason == 'empty_response' else '访问未成功', len(items))
    if persist_cache and reason in ('empty_response', 'RiskControlError'):
        _anonymous_reprobe_at[retry_key] = time.monotonic() + ANONYMOUS_REPROBE_SECONDS
    return DynamicFetchResult(items, 'cookie_fallback', reason)


def _fetch_dynamics_once(mid, ua, timeout, cookies, retry_cfg, limit=None, persist_cache=True):
    """拉取 UP 主动态，带 WBI 签名与分页。limit 为 None 时只取第一页。"""
    import bili_sign

    headers = {
        "User-Agent": ua,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Origin": "https://t.bilibili.com",
        "Referer": "https://t.bilibili.com/",
        "sec-ch-ua": '"Chromium";v="130", "Google Chrome";v="130", "Not?A_Brand";v="99"',
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "sec-fetch-dest": "empty",
        "sec-fetch-mode": "cors",
        "sec-fetch-site": "same-site",
    }
    with requests.Session() as session:
        # A new cookie jar per identity; authentication cannot leak into visitor requests.
        img_key, sub_key = _get_wbi_keys(
            session, cookies, headers, timeout, persist_cache=persist_cache,
        )
        all_items = []
        offset = ""
        page = 0
        max_pages = min(max((int(limit) + 19) // 20, 1), 20) if limit else 1
        while page < max_pages:
            page += 1
            base_params = {"host_mid": str(mid), "offset": offset, "features": "itemOpusStyle"}
            params = bili_sign.get_wrid_wts(base_params, img_key, sub_key)
            resp = http_get(BILI_SPACE_API, headers, params, cookies, timeout, retry_cfg, session=session)
            items, offset, has_more = _parse_feed_response(resp)
            all_items.extend(items)
            if limit and len(all_items) >= limit:
                break
            if not has_more or not offset:
                break
    return all_items[:limit]


# ============================================================
# 动态解析（增强：转发嵌套 / 视频 / 图片）
# ============================================================
def _format_duration(seconds):
    try:
        seconds = int(seconds)
    except (TypeError, ValueError):
        return ""
    if seconds <= 0:
        return ""
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def _parse_archive(archive):
    """解析视频 major.archive，补全 BV号/时长/播放量/分区。"""
    if not archive:
        return {}
    out = {}
    bv = archive.get("bvid") or ""
    if bv:
        out["bvid"] = bv
    dur = _format_duration(archive.get("duration"))
    if dur:
        out["duration"] = dur
    stat = archive.get("stat") or {}
    # 接口里 play/view 是字符串
    play = stat.get("play") or stat.get("view")
    if play:
        out["play"] = str(play)
    tname = archive.get("tname") or archive.get("tid_text")
    if tname:
        out["tname"] = str(tname)
    return out


def _parse_pictures(draw):
    """解析图片动态的图片列表，返回 [url, ...]。"""
    if not draw:
        return []
    items = draw.get("items") or []
    pics = []
    for it in items:
        src = it.get("src") or ""
        if src:
            pics.append(src)
    return pics


def _parse_emotes(rich_text_nodes):
    """从 rich_text_nodes 里提取表情占位符→官方图标 URL 的映射（如 [tv_大哭] -> icon_url）。"""
    emotes = {}
    for node in rich_text_nodes or []:
        if node.get("type") != "RICH_TEXT_NODE_TYPE_EMOJI":
            continue
        text = node.get("text") or ""
        icon = (node.get("emoji") or {}).get("icon_url") or ""
        if text and icon.startswith("http"):
            emotes[text] = icon
    return emotes


def _parse_single(item):
    """解析单条动态（含转发原文嵌套解析）。"""
    modules = item.get("modules") or {}
    author = modules.get("module_author") or {}
    dyn = modules.get("module_dynamic") or {}

    parsed = {
        "id_str": item.get("id_str") or "",
        "author_name": author.get("name") or "",
        "desc_text": "",
        "major_title": "",
        "type": item.get("type") or "",
        "type_label": DYNAMIC_TYPE_LABEL.get(item.get("type") or "", item.get("type") or "动态"),
        "pub_time": "",
        "url": "",
        "bvid": "",
        "duration": "",
        "play": "",
        "tname": "",
        "pictures": [],
        "origin": None,
        "emotes": {},
    }
    if parsed["id_str"]:
        parsed["url"] = DYNAMIC_URL_TMPL.format(id_str=parsed["id_str"])

    desc = dyn.get("desc")
    if desc:
        parsed["desc_text"] = desc.get("text") or ""
        parsed["emotes"].update(_parse_emotes(desc.get("rich_text_nodes")))

    major = dyn.get("major")
    if major:
        parsed["major_title"] = major.get("title") or ""
        # 视频
        if major.get("archive"):
            parsed.update(_parse_archive(major.get("archive")))
            if not parsed["major_title"]:
                parsed["major_title"] = (major["archive"].get("title") or "")
        # 图片
        if major.get("draw"):
            # 图片动态的文本可能在 opus.summary.text 里
            if not parsed["desc_text"] and major.get("opus"):
                opus_summary = (major["opus"].get("summary") or {})
                if opus_summary.get("text"):
                    parsed["desc_text"] = opus_summary.get("text") or ""
                parsed["emotes"].update(_parse_emotes(opus_summary.get("rich_text_nodes")))
            parsed["pictures"] = _parse_pictures(major.get("draw"))

    pub_ts = author.get("pub_ts") or 0
    if pub_ts:
        try:
            parsed["pub_time"] = datetime.fromtimestamp(int(pub_ts)).strftime("%Y-%m-%d %H:%M")
            parsed["_pub_ts"] = int(pub_ts)
        except (ValueError, OSError):
            pass

    # 转发：嵌套解析原文
    dyn_type = item.get("type") or ""
    if dyn_type == "DYNAMIC_TYPE_FORWARD":
        orig_item = dyn.get("orig") or {}
        if orig_item:
            parsed["origin"] = _parse_single(orig_item)
            # 原文的表情并入顶层映射，前端渲染时只查一层
            if parsed["origin"] and parsed["origin"].get("emotes"):
                merged = dict(parsed["origin"]["emotes"])
                merged.update(parsed["emotes"])
                parsed["emotes"] = merged

    return parsed


def parse_item(item):
    """对外入口：解析单条动态（顶层 + 可能的转发原文）。"""
    try:
        return _parse_single(item)
    except Exception as e:
        log.warning("解析动态失败（id=%s）：%s", item.get("id_str"), e)
        return None


# ============================================================
# 关键词过滤：any / all / regex + exclude
# ============================================================
def matches_keywords(parsed, keywords, mode, exclude):
    if not parsed:
        return False
    haystack = f"{parsed.get('desc_text', '')} {parsed.get('major_title', '')} {parsed.get('bvid', '')}"
    if parsed.get("origin"):
        o = parsed["origin"]
        haystack += f" {o.get('desc_text', '')} {o.get('major_title', '')}"

    # 排除词优先：命中任一即不推
    if exclude:
        for w in exclude:
            if w and w in haystack:
                return False

    if not keywords:
        return True

    mode = (mode or "any").lower()
    if mode == "all":
        return all(k and k in haystack for k in keywords)
    if mode == "regex":
        for pattern in keywords:
            if not pattern:
                continue
            try:
                if re.search(pattern, haystack):
                    return True
            except re.error as e:
                log.warning("正则关键词无效「%s」：%s", pattern, e)
        return False
    # 默认 any
    return any(k and k in haystack for k in keywords)


# ============================================================
# 推送渠道：抽象基类 + 飞书实现（预留扩展）
# ============================================================
class Notifier:
    """推送渠道抽象基类。子类实现 send_payload。"""

    def __init__(self, cfg):
        self.cfg = cfg
        self.throttle = float((cfg.get("push") or {}).get("throttle_seconds", 1))
        self._next_send = 0.0

    def send(self, title, body_lines, link=None, template="blue", skip_robin=False):
        """统一接口：发送一条消息。body_lines 为 [str, ...]。"""
        payload = self.build_payload(title, body_lines, link, template=template)
        if skip_robin:
            payload["_skip_robin"] = True
        # Return immediately so the outbox can commit the receipt before any throttling.
        remaining = self._next_send - time.monotonic()
        if self.throttle > 0 and remaining > 0:
            time.sleep(remaining)
        self.send_payload(payload)
        self._next_send = time.monotonic() + max(0, self.throttle)
        return True

    def build_payload(self, title, body_lines, link):
        raise NotImplementedError

    def send_payload(self, payload):
        raise NotImplementedError


def _card_markdown(line):
    if len(line) > FEISHU_POST_MAX_LINE_LEN:
        line = line[:FEISHU_POST_MAX_LINE_LEN - 1] + "…"
    return re.sub(r"https?://\S+", lambda match: f"[{match[0]}]({match[0]})", line)


class FeishuNotifier(Notifier):
    def __init__(self, cfg):
        super().__init__(cfg)
        fcfg = cfg.get("feishu") or {}
        # mode: auto / webhook / app。auto = 有 webhook 用 webhook，否则降级 app
        self.mode = (fcfg.get("mode") or "auto").lower()
        self.webhook = fcfg.get("webhook") or ""
        self.secret = fcfg.get("secret") or ""
        self.timeout = cfg.get("request_timeout") or 10
        # 飞书 app 模式（复用 BiliLiveMonitor 的 app）
        self.app_id = fcfg.get("app_id") or ""
        self.app_secret = fcfg.get("app_secret") or ""
        self.chat_id = fcfg.get("chat_id") or ""
        self.receive_id_type = (fcfg.get("receive_id_type") or "chat_id").lower()
        self._token = None
        self._token_expire = 0

    @property
    def _has_webhook(self):
        return bool(self.webhook) and "PUT_YOUR_TOKEN_HERE" not in self.webhook

    @property
    def _has_app(self):
        return bool(self.app_id and self.app_secret and self.chat_id)

    @property
    def available(self):
        if self.mode == "app":
            return self._has_app
        if self.mode == "webhook":
            return self._has_webhook
        # auto
        return self._has_webhook or self._has_app

    @property
    def _use_app(self):
        """是否使用 app 模式。按 mode 显式决定，避免误判。"""
        if self.mode == "app":
            return self._has_app
        if self.mode == "webhook":
            return False
        # auto：无 webhook 且 app 可用才走 app
        return not self._has_webhook and self._has_app

    def _get_token(self):
        """获取 tenant_access_token（带缓存）"""
        now = time.time()
        # 提前 60 秒刷新，同时校验过期时间在未来（防止时钟回调）
        if self._token and now < self._token_expire - 60 and self._token_expire > now:
            return self._token
        url = "https://open.feishu.cn/open-apis/auth/v3/tenant_access_token/internal/"
        resp = requests.post(url, json={
            "app_id": self.app_id,
            "app_secret": self.app_secret,
        }, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()
        if data.get("code") != 0:
            raise RuntimeError(f"获取飞书 token 失败：{data}")
        self._token = data["tenant_access_token"]
        self._token_expire = now + data.get("expire", 7200)
        return self._token

    def _gen_sign(self):
        ts = str(int(time.time()))
        string_to_sign = f"{ts}\n{self.secret}"
        hmac_code = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
        return ts, base64.b64encode(hmac_code).decode("utf-8")

    def build_payload(self, title, body_lines, link, template="blue"):
        """构建飞书消息卡片（interactive），与直播通知视觉风格一致。"""
        md_lines = [_card_markdown(line) for line in body_lines[:FEISHU_POST_MAX_LINES]]
        if len(body_lines) > FEISHU_POST_MAX_LINES:
            md_lines.append("…（消息过长，剩余动态请查看原文链接）")
        content_md = "\n".join(md_lines)

        elements = [{"tag": "markdown", "content": content_md[:4000]}]
        # 底部「查看动态」按钮
        if link:
            elements.append({"tag": "action", "actions": [
                {"tag": "button", "text": {"tag": "plain_text", "content": "查看动态 →"},
                 "type": "primary", "url": link}
            ]})

        card = {
            "config": {"wide_screen_mode": True},
            "header": {
                "template": template,
                "title": {"tag": "plain_text", "content": title[:100]},
            },
            "elements": elements,
        }
        return {"msg_type": "interactive", "card": card}

    def send_payload(self, payload):
        payload = dict(payload)
        skip_robin = bool(payload.pop("_skip_robin", False))
        card = payload.get("card") or {}
        header = card.get("header") or {}
        title = ((header.get("title") or {}).get("content") or "B站新动态")
        body = "\n".join(
            str((element.get("content") or (element.get("text") or {}).get("content") or ""))
            for element in (card.get("elements") or [])
            if isinstance(element, dict)
        )
        if not skip_robin:
            notify_robin_async(title, body or "检测到新的 B 站动态", "bilibili-dynamic")
        if not self.available:
            raise RuntimeError("飞书推送未配置或当前 mode 的凭据不完整")
        if self._use_app:
            # app 模式：先获取 token，再发消息
            token = self._get_token()
            card = payload.get("card", {})
            msg_body = {
                "receive_id": self.chat_id,
                "msg_type": "interactive",
                "content": json.dumps(card, ensure_ascii=False),
            }
            resp = requests.post(
                f"https://open.feishu.cn/open-apis/im/v1/messages?receive_id_type={self.receive_id_type}",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json=msg_body,
                timeout=self.timeout,
            )
            resp.raise_for_status()
            result = resp.json()
            if result.get("code") != 0:
                raise RuntimeError(f"飞书 app 推送失败：{result}")
        else:
            # webhook 模式
            if self.secret:
                ts, sign = self._gen_sign()
                payload = dict(payload)
                payload["timestamp"] = ts
                payload["sign"] = sign
            resp = requests.post(self.webhook, json=payload, timeout=self.timeout)
            resp.raise_for_status()
            result = resp.json()
            if "code" in result:
                result_code = result.get("code")
            else:
                result_code = result.get("StatusCode")
            if type(result_code) is not int or result_code != 0:
                raise RuntimeError(
                    f"飞书 webhook 返回失败：code={result_code} "
                    f"msg={result.get('msg') or result.get('StatusMessage') or ''}"
                )


def build_notifier(cfg):
    """工厂：根据配置选择渠道。目前仅飞书，预留扩展位。"""
    return FeishuNotifier(cfg)


# ============================================================
# 消息构建（聚合 / 单条共用）
# ============================================================
def _line_for_parsed(p):
    """单条动态 → 一行摘要（聚合时用）。优先用 AI summary。"""
    # 优先用 AI summary 作为摘要（如果有的话）
    if p.get("_ai_summary"):
        return f"[{p['type_label']}] {p['_ai_summary']}"

    parts = [f"[{p['type_label']}]"]
    if p.get("major_title"):
        parts.append(p["major_title"])
    elif p.get("desc_text"):
        text = p["desc_text"].replace("\n", " ")
        if len(text) > 60:
            text = text[:60] + "…"
        parts.append(text)
    else:
        parts.append("（无文本内容）")
    extra = []
    if p.get("bvid"):
        extra.append(p["bvid"])
    if p.get("duration"):
        extra.append(f"{p['duration']}")
    if p.get("play"):
        extra.append(f"▶{p['play']}")
    if p.get("pictures") is not None and len(p.get("pictures") or []) > 0:
        extra.append(f"×{len(p['pictures'])}图")
    if p.get("origin"):
        o = p["origin"]
        origin_parts = ["↪"]
        if o.get("author_name"):
            origin_parts.append(o["author_name"])
        if o.get("type_label"):
            origin_parts.append(f"[{o['type_label']}]")
        origin_text = o.get("major_title") or o.get("desc_text", "")
        if origin_text:
            origin_text = origin_text.replace("\n", " ")
            if len(origin_text) > 30:
                origin_text = origin_text[:30] + "…"
            origin_parts.append(origin_text)
        if len(origin_parts) > 1:
            extra.append(":".join(origin_parts))
    if extra:
        parts.append("（" + " ".join(extra) + "）")
    return " ".join(parts)


def _detail_for_parsed(p, watch_name):
    """单条动态 → 详细多行（单条推送或正文展开）。"""
    lines = []
    if p.get("major_title"):
        lines.append(f"[{p['type_label']}] {p['major_title']}")
    if p.get("desc_text"):
        text = p["desc_text"]
        if len(text) > 300:
            text = text[:300] + "…"
        lines.append(text)
    if not lines:
        lines.append(f"[{p['type_label']}]（无文本内容）")

    meta = []
    if p.get("pub_time"):
        meta.append(f"发布：{p['pub_time']}")
    if p.get("bvid"):
        meta.append(p["bvid"])
    if p.get("duration"):
        meta.append(f"时长 {p['duration']}")
    if p.get("play"):
        meta.append(f"播放 {p['play']}")
    if p.get("tname"):
        meta.append(p["tname"])
    if p.get("pictures") and len(p["pictures"]) > 0:
        meta.append(f"{len(p['pictures'])} 张图")
    if watch_name and watch_name != p.get("author_name"):
        meta.append(f"备注：{watch_name}")
    if meta:
        lines.append(" ｜ ".join(meta))

    # 转发：展示原文摘要
    if p.get("origin"):
        o = p["origin"]
        origin_lines = ["↪ 转发原文："]
        if o.get("author_name"):
            origin_lines.append(f"  原 UP：{o['author_name']}")
        if o.get("type_label"):
            origin_lines.append(f"  类型：{o['type_label']}")
        origin_title = o.get("major_title") or o.get("desc_text", "")
        if origin_title:
            origin_title = origin_title.replace("\n", " ")
            if len(origin_title) > 120:
                origin_title = origin_title[:120] + "…"
            origin_lines.append(f"  内容：{origin_title}")
        if o.get("url"):
            origin_lines.append(f"  链接：{o['url']}")
        if len(origin_lines) > 1:
            lines.extend(origin_lines)
    return lines


# ============================================================
# 静默时段
# ============================================================
def _get_localized_now(cfg):
    """按配置时区返回当前时间。配置为空则用本机时区。"""
    tz_name = (cfg.get("timezone") or "").strip()
    if not tz_name:
        return datetime.now()
    try:
        from zoneinfo import ZoneInfo
        from datetime import timezone
        return datetime.now(ZoneInfo(tz_name)).replace(tzinfo=None)
    except Exception as e:
        log.warning("时区 %s 无效，回退本机时间：%s", tz_name, e)
        return datetime.now()


def in_quiet_hours(cfg, now=None):
    qh = (cfg.get("push") or {}).get("quiet_hours") or {}
    if not qh.get("enabled"):
        return False
    now = now or _get_localized_now(cfg)
    try:
        start = dtime.fromisoformat(qh.get("start", "00:00"))
        end = dtime.fromisoformat(qh.get("end", "08:00"))
    except ValueError:
        log.warning("quiet_hours 时间格式错误，已忽略。")
        return False
    cur = now.time()
    # 处理跨天，如 22:00-06:00
    if start <= end:
        return start <= cur < end
    return cur >= start or cur < end


def quiet_strategy(cfg):
    return ((cfg.get("push") or {}).get("quiet_hours") or {}).get("strategy", "hold")


# ============================================================
# 待推送队列（静默 hold 用）
# ============================================================
def load_pending():
    return _load_json(PENDING_PATH, [])


def save_pending(pending):
    return _save_json(PENDING_PATH, pending)


# ============================================================
# Cookie 失效告警（带冷却）
# ============================================================
def load_alert_state():
    return _load_json(ALERT_PATH, {})


def save_alert_state(state):
    return _save_json(ALERT_PATH, state)


def maybe_alert_cookie_expired(notifier, cfg, fail_count, *, confirmed=False, renewal_required=False):
    """连续失败达阈值则用飞书告警，带冷却。"""
    acfg = cfg.get("cookie_alert") or {}
    if not acfg.get("enabled"):
        return
    threshold = int(acfg.get("threshold", 3))
    cooldown = int(acfg.get("cooldown", 21600))
    if not confirmed and fail_count < threshold:
        return
    state = load_alert_state()
    last_ts = state.get("last_alert_ts") or 0
    if time.time() - last_ts < cooldown:
        log.debug("Cookie 告警冷却中，跳过。")
        return
    log.error("[ALERT] B站登录态失效，触发飞书告警（已确认=%s，失败轮数=%d）。", confirmed, fail_count)
    sent = False
    if isinstance(notifier, FeishuNotifier) and notifier.available:
        try:
            notifier.send(
                "⚠️ B站动态监控：登录需要更新",
                [
                    ("自动续期需要重新扫码授权；当前 Cookie 可能暂时仍可使用。" if renewal_required else
                     "登录态校验已确认未登录或缺少 Cookie（并非仅凭风控错误推断）。" if confirmed else
                     f"已连续 {fail_count} 轮鉴权失败（-101 未登录）。"),
                    "公开动态偶尔能获取不代表登录态有效；412/-352 风控不直接当作 Cookie 过期。",
                    ("请运行 tools/login_bilibili_qr.py，用 B站App 扫码确认；凭据会加密保存，更新后监控自动恢复。"
                     if cfg.get("cookies_from_secure_store") else
                     "请更新 B站登录态，或运行 tools/login_bilibili_qr.py 扫码授权。"),
                ],
            )
            sent = True
        except Exception as e:
            log.error("Cookie 失效告警发送失败：%s", e)
    if not sent:
        return
    state["last_alert_ts"] = time.time()
    state["fail_count"] = fail_count
    save_alert_state(state)


def reset_alert_state():
    """鉴权恢复后清零失败计数。"""
    if ALERT_PATH.exists():
        state = load_alert_state()
        if state.get("fail_count"):
            log.info("B站鉴权已恢复，告警计数清零。")
        save_alert_state({"last_alert_ts": 0, "fail_count": 0})


# ============================================================
# 心跳 & 崩溃告警
# ============================================================
def write_heartbeat():
    """每轮结束时写心跳时间戳。看门狗据此判断是否卡死。
    失败不抛异常（日志降级到 debug）。"""
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        HEARTBEAT_PATH.write_text(str(time.time()), encoding="utf-8")
    except OSError as e:
        log.debug("心跳写入失败（不影响运行）：%s", e)


def _delivery_health_fields(store):
    if store is None:
        return {}
    try:
        return store.health_snapshot()
    except Exception as e:
        log.warning("读取投递队列健康状态失败：%s", e)
        return {}


def _self_check_health_fields(cfg):
    self_cfg = cfg.get("self_check") or {}
    result = {"self_check_enabled": bool(self_cfg.get("enabled", True))}
    state = _load_json(SELF_CHECK_PATH, {})
    if not state:
        return result
    result.update({
        "last_self_check_ts": float(state.get("checked_at_ts") or 0),
        "self_check_ok": bool(state.get("ok")),
        "self_check_errors": list(state.get("errors") or []),
        "self_check_feishu_remote_verified": bool(
            (state.get("checks") or {}).get("feishu", {}).get("remote_verified")
        ),
    })
    return result


def write_health(cycle_health, store=None, delivery_cfg=None, cfg=None):
    """Persist business health separately from the process heartbeat."""
    previous = _load_json(HEALTH_PATH, {})
    now = time.time()
    successes = int((cycle_health or {}).get("fetch_successes", 0))
    failures = int((cycle_health or {}).get("fetch_failures", 0))
    watch_count = int((cycle_health or {}).get("watch_count", 0))
    if successes > 0:
        last_success = now
        consecutive_all_failed = 0
    else:
        last_success = previous.get("last_success_fetch_ts", 0)
        consecutive_all_failed = int(previous.get("consecutive_all_failed", 0))
        if watch_count > 0 and failures >= watch_count:
            consecutive_all_failed += 1
    state = {
        "last_cycle_ts": now,
        "last_success_fetch_ts": last_success,
        "consecutive_all_failed": consecutive_all_failed,
        "watch_count": watch_count,
        "fetch_successes": successes,
        "fetch_failures": failures,
        "auth_failed": bool((cycle_health or {}).get("auth_failed")),
        "login_state": (cycle_health or {}).get("login_state"),
        "auth_refresh": (cycle_health or {}).get("auth_refresh"),
        "backup_login_error": (cycle_health or {}).get("backup_login_error"),
        "anonymous_successes": sum(item.get('fetch_mode') == 'anonymous'
                                   for item in (cycle_health or {}).get('targets', {}).values()),
        "cookie_fallbacks": sum(item.get('fetch_mode') in ('cookie_fallback', 'cookie_failed')
                                for item in (cycle_health or {}).get('targets', {}).values()),
    }
    state["targets"] = {}
    for mid, result in (cycle_health or {}).get("targets", {}).items():
        old = (previous.get("targets") or {}).get(mid, {})
        ok = result.get("ok", False)
        state["targets"][mid] = dict(result, last_success_ts=now if ok else old.get("last_success_ts", 0),
            consecutive_failures=0 if ok else int(old.get("consecutive_failures", 0)) + 1,
            checked_at_ts=now)
    state.update(_delivery_health_fields(store))
    delivery_cfg = delivery_cfg or {}
    state["delivery_backlog_warn_seconds"] = int(
        delivery_cfg.get("backlog_warn_seconds") or 900
    )
    state["delivery_backlog_warn_attempts"] = int(
        delivery_cfg.get("backlog_warn_attempts") or 3
    )
    state.update(_self_check_health_fields(cfg or {}))
    _save_json(HEALTH_PATH, state)


def refresh_delivery_health(store, delivery_cfg=None):
    """Refresh only delivery fields; never pretend that a Bilibili fetch occurred."""
    state = _load_json(HEALTH_PATH, {})
    state.update(_delivery_health_fields(store))
    delivery_cfg = delivery_cfg or {}
    state["delivery_backlog_warn_seconds"] = int(
        delivery_cfg.get("backlog_warn_seconds") or 900
    )
    state["delivery_backlog_warn_attempts"] = int(
        delivery_cfg.get("backlog_warn_attempts") or 3
    )
    _save_json(HEALTH_PATH, state)


def _silent_feishu_check(notifier):
    if not isinstance(notifier, FeishuNotifier) or not notifier.available:
        raise RuntimeError("飞书通知配置不完整")
    if notifier._use_app:
        notifier._get_token()
        return {"ok": True, "mode": "app", "remote_verified": True}
    if not notifier.webhook.startswith("https://open.feishu.cn/"):
        raise RuntimeError("飞书 Webhook 地址格式无效")
    # Feishu webhooks have no read-only validation endpoint. Sending a probe
    # would violate the silent-check contract, so only local configuration is
    # validated here and the limitation is surfaced explicitly.
    return {"ok": True, "mode": "webhook", "remote_verified": False}


def maybe_run_daily_self_check(cfg, cycle_health, notifier, store, now=None):
    """Run once per configured local day; healthy checks never send a message."""
    self_cfg = cfg.get("self_check") or {}
    if not self_cfg.get("enabled", True):
        return None
    localized_now = now or _get_localized_now(cfg)
    check_day = localized_now.date().isoformat()
    previous = _load_json(SELF_CHECK_PATH, {})
    if previous.get("date") == check_day:
        return previous

    checked_at_ts = time.time()
    checks = {}
    errors = []
    watch_count = int((cycle_health or {}).get("watch_count", 0))
    if watch_count == 0:
        return None
    fetch_successes = int((cycle_health or {}).get("fetch_successes", 0))
    fetch_failures = int((cycle_health or {}).get("fetch_failures", 0))
    bili_ok = (watch_count > 0 and fetch_successes == watch_count and fetch_failures == 0
               and not (cycle_health or {}).get("auth_failed"))
    checks["bilibili"] = {
        "ok": bili_ok,
        "watch_count": watch_count,
        "successes": fetch_successes,
        "failures": fetch_failures,
    }
    if not bili_ok:
        errors.append("B站动态接口未完成全部目标的成功抓取")

    try:
        store.verify_writable()
        checks["delivery_db"] = {"ok": True}
    except Exception as e:
        checks["delivery_db"] = {"ok": False, "error": str(e)[:200]}
        errors.append("可靠投递数据库不可写或完整性异常")

    try:
        checks["feishu"] = _silent_feishu_check(notifier)
    except Exception as e:
        checks["feishu"] = {"ok": False, "remote_verified": False, "error": str(e)[:200]}
        errors.append("飞书通知配置或凭据异常")

    state = {
        "date": check_day,
        "checked_at_ts": checked_at_ts,
        "ok": not errors,
        "checks": checks,
        "errors": errors,
        "last_alert_ts": float(previous.get("last_alert_ts") or 0),
    }
    if errors:
        cooldown = max(int(self_cfg.get("alert_cooldown") or 86400), 3600)
        if checked_at_ts - state["last_alert_ts"] >= cooldown and isinstance(notifier, FeishuNotifier) and notifier.available:
            try:
                notifier.send(
                    "B站动态每日自检异常",
                    ["检测到以下问题：", *["- " + item for item in errors], "请打开本地监控中心查看健康详情。"],
                    template="red",
                )
                state["last_alert_ts"] = checked_at_ts
            except Exception as e:
                log.error("每日自检异常通知发送失败：%s", e)
        log.error("每日静默自检发现异常：%s", "；".join(errors))
    else:
        log.info("每日静默自检通过（B站抓取、投递数据库、飞书配置）。")
    _save_json(SELF_CHECK_PATH, state)
    return state


def read_heartbeat_ts():
    """读心跳时间戳，读不到返回 0。"""
    try:
        if HEARTBEAT_PATH.exists():
            return float(HEARTBEAT_PATH.read_text(encoding="utf-8").strip())
    except (ValueError, OSError):
        pass
    return 0.0


def send_crash_alert(cfg, error_msg):
    """进程崩溃前尽力发一条飞书告警。失败不抛异常。
    cfg 可能为 None（配置加载失败时），此时无法告警，只打日志。"""
    if not cfg:
        log.error("[CRASH] 配置未加载，无法发飞书告警：%s", error_msg)
        return
    try:
        notifier = build_notifier(cfg)
        if not (isinstance(notifier, FeishuNotifier) and notifier.available):
            log.error("[CRASH] 飞书未配置，崩溃告警无法发送：%s", error_msg)
            return
        notifier.throttle = 0  # 崩溃告警不等节流，立即发
        notifier.send(
            "B站动态监控：进程崩溃",
            [
                "监控脚本发生未捕获异常，进程已退出。",
                f"错误：{error_msg[:300]}",
                "看门狗会尝试自动重启；如未恢复请手动检查。",
            ],
        )
    except Exception as e:
        # 告警本身失败也不能影响退出流程
        log.error("[CRASH] 崩溃告警发送失败：%s", e)


# ============================================================
# 推送执行（聚合 / 单条 / 静默）
# ============================================================
def _push_immediate(notifier, cfg, watch_name, new_items, author_name, *, skip_robin=False):
    """立即推送（mode = aggregate / single）。"""
    mode = ((cfg.get("push") or {}).get("mode") or "aggregate").lower()
    if mode == "single":
        for p in new_items:
            title = f"📺 B站动态 · {p['author_name'] or author_name or watch_name}"
            notifier.send(
                title,
                _detail_for_parsed(p, watch_name),
                link=p["url"],
                skip_robin=skip_robin,
            )
        return

    author = author_name or (new_items[0].get("author_name") if new_items else "") or watch_name
    for page, body in _aggregate_pages(((item.get("id_str"), item) for item in new_items), watch_name):
        notifier.send(f"📺 B站动态 · {author}（{len(page)} 条更新）", body, link=None, skip_robin=skip_robin)


def _aggregate_lines(p, watch_name):
    body = []
    body.append(_line_for_parsed(p))
    # 只补关键元信息，避免和 summary 重复标题
    meta = []
    if p.get("pub_time"):
        meta.append(f"发布：{p['pub_time']}")
    if p.get("tname"):
        meta.append(p["tname"])
    if watch_name and watch_name != p.get("author_name"):
        meta.append(f"备注：{watch_name}")
    if meta:
        body.append(" ｜ ".join(meta))
    body.append(p["url"])
    return body


def _aggregate_pages(items, watch_name, on_invalid=None):
    page, body = [], []
    size = 0
    for dynamic_id, item in items:
        try:
            lines = _aggregate_lines(item, watch_name)
            length = sum(len(_card_markdown(line)) for line in lines) + len(lines) - 1
            if length > 4000:
                lines = [item["type_label"][:80], item["url"]]
                length = sum(len(_card_markdown(line)) for line in lines) + 1
        except (KeyError, TypeError, AttributeError) as error:
            if on_invalid is None:
                raise
            on_invalid([dynamic_id], error)
            continue
        if page and (len(body) + len(lines) > FEISHU_POST_MAX_LINES or size + 1 + length > 4000):
            yield page, body
            page, body, size = [], [], 0
        size += length + bool(page)
        page.append(dynamic_id)
        body.extend(lines)
    if page:
        yield page, body


MAX_PENDING_ITEMS = 200


def deliver(notifier, cfg, watch_name, author_name, new_items):
    """根据静默策略决定立即推 / 暂存 / 丢弃。返回已推送条数。"""
    if not new_items:
        return 0
    if in_quiet_hours(cfg):
        strat = quiet_strategy(cfg)
        log.info("处于静默时段，策略=%s，本批 %d 条动态。", strat, len(new_items))
        if strat == "skip":
            return 0
        # hold：暂存，去重 + 上限
        pending = load_pending()
        existing_ids = {(it.get("watch_name"), it["parsed"].get("id_str")) for it in pending}
        added = 0
        for p in new_items:
            key = (watch_name, p.get("id_str"))
            if key in existing_ids:
                continue
            pending.append({"watch_name": watch_name, "author_name": author_name, "parsed": p})
            existing_ids.add(key)
            added += 1
        if len(pending) > MAX_PENDING_ITEMS:
            pending = pending[-MAX_PENDING_ITEMS:]
            log.warning("pending 队列超过 %d 条，已丢弃最早的部分。", MAX_PENDING_ITEMS)
        save_pending(pending)
        log.info("静默期已暂存 %d 条新动态（队列共 %d 条）。", added, len(pending))
        return 0
    _push_immediate(notifier, cfg, watch_name, list(new_items), author_name)
    return len(new_items)


def flush_pending(notifier, cfg):
    """迁移前兼容：逐组确认旧 pending.json，避免部分成功后重复。"""
    pending = load_pending()
    if not pending:
        return
    if in_quiet_hours(cfg):
        return
    log.info("释放 %d 条静默期累积的待推送动态。", len(pending))
    # 按 watch_name 分组合并推送
    groups = {}
    for item in pending:
        key = item.get("watch_name") or item.get("author_name") or "未知UP"
        groups.setdefault(key, []).append(item)
    remaining = list(pending)
    for key, items in groups.items():
        parsed_list = [it["parsed"] for it in items]
        author = items[0].get("author_name") or key
        try:
            _push_immediate(notifier, cfg, key, parsed_list, author)
        except Exception as e:
            log.error("释放待推送失败（%s）：%s", key, e)
            return
        item_ids = {id(item) for item in items}
        remaining = [item for item in remaining if id(item) not in item_ids]
        if not save_pending(remaining):
            log.error("待推送已发送，但 pending.json 确认写入失败；停止继续释放以降低重复风险。")
            return


def migrate_legacy_pending(store):
    """Move the old pending.json queue into SQLite once, without sending it."""
    pending = load_pending()
    if not pending:
        return 0
    migrated = 0
    for item in pending:
        parsed = item.get("parsed") or {}
        stored = store.enqueue(
            item.get("watch_name") or "",
            item.get("author_name") or "",
            "normal",
            [parsed],
        )
        migrated += len(stored)
    if migrated == len(pending) and save_pending([]):
        log.info("已将旧 pending.json 的 %d 条记录迁移到 delivery.db。", migrated)
    else:
        log.warning("旧 pending.json 迁移未完整确认，保留原文件供下次重试。")
    return migrated


def enqueue_delivery(
    store, watch_name, author_name, priority, parsed_items, force=False, relay_notify=None,
):
    """Durably enqueue notifications and return the stored dynamic IDs."""
    if not parsed_items:
        return []
    try:
        stored = store.enqueue(watch_name, author_name, priority, parsed_items, force=force)
    except Exception as e:
        log.error("写入可靠投递队列失败（%s/%s）：%s", watch_name, priority, e)
        return []
    if len(stored) != len(parsed_items):
        log.error(
            "可靠投递队列写入数量异常（%s/%s）：期望 %d，确认 %d",
            watch_name, priority, len(parsed_items), len(stored),
        )
    if relay_notify:
        parsed_by_id = {str(item.get("id_str") or ""): item for item in parsed_items}
        for dynamic_id in stored:
            parsed = parsed_by_id.get(str(dynamic_id))
            if not parsed:
                continue
            relay_title = f"📺 B站动态 · {parsed.get('author_name') or author_name or watch_name}"
            relay_body = "\n".join(_detail_for_parsed(parsed, watch_name))
            relay_notify(
                relay_title,
                relay_body,
                "bilibili-dynamic",
                f"bilibili-dynamic:{dynamic_id}",
            )
    return stored


def flush_delivery_outbox(notifier, cfg, store):
    """Send due outbox rows and acknowledge only groups confirmed by Feishu."""
    if not (isinstance(notifier, FeishuNotifier) and notifier.available):
        return 0

    priorities = ["urgent"]
    if not in_quiet_hours(cfg):
        priorities.append("normal")
    rows = store.pending(priorities=priorities)
    if not rows:
        return 0

    sent = 0
    urgent_rows = [row for row in rows if row["priority"] == "urgent"]
    for row in urgent_rows:
        dynamic_id = row["dynamic_id"]
        try:
            _push_single(
                notifier, cfg, row["parsed"], row["watch_name"], urgent=True,
                raise_on_error=True, skip_robin=True,
            )
            store.mark_delivered([dynamic_id])
            sent += 1
        except Exception as e:
            store.mark_failed([dynamic_id], e)
            log.error("紧急动态投递失败，已进入重试（%s）：%s", dynamic_id, e)

    normal_groups = {}
    for row in rows:
        if row["priority"] != "normal":
            continue
        key = (row["watch_name"], row["author_name"])
        normal_groups.setdefault(key, []).append(row)
    single_mode = ((cfg.get("push") or {}).get("mode") or "aggregate").lower() == "single"
    for (watch_name, author_name), group in normal_groups.items():
        if single_mode:
            for row in group:
                dynamic_id = row["dynamic_id"]
                try:
                    _push_immediate(
                        notifier, cfg, watch_name, [row["parsed"]], author_name,
                        skip_robin=True,
                    )
                    store.mark_delivered([dynamic_id])
                    sent += 1
                except Exception as e:
                    store.mark_failed([dynamic_id], e)
                    log.error("单条动态投递失败，已进入重试（%s）：%s", dynamic_id, e)
            continue
        entries = ((row["dynamic_id"], row["parsed"]) for row in group)
        for ids, body in _aggregate_pages(entries, watch_name, on_invalid=store.mark_failed):
            author = author_name or watch_name
            try:
                notifier.send(f"📺 B站动态 · {author}（{len(ids)} 条更新）", body, link=None, skip_robin=True)
                store.mark_delivered(ids)
                sent += len(ids)
            except Exception as e:
                store.mark_failed(ids, e)
                log.error("聚合动态投递失败，已进入重试（%s）：%s", watch_name, e)

    return sent


# ============================================================
# 检测一轮
# ============================================================
def _mark_seen(seen, mid, completed_ids, keep_recent, current_order=None):
    """Add only terminal or durably queued IDs to the bounded seen set."""
    completed = {str(x) for x in completed_ids if x}
    if not completed and mid in seen:
        return
    merged = []
    for dynamic_id in list(current_order or []) + list(seen.get(mid, [])):
        dynamic_id = str(dynamic_id)
        if dynamic_id in completed or dynamic_id in seen.get(mid, []):
            if dynamic_id not in merged:
                merged.append(dynamic_id)
    seen[mid] = merged[:keep_recent]


def check_once(
    cfg, seen, notifier, push=True, backfill=0, ai=None, *,
    store=None, record_seen=True, force_backfill=False, health=None, relay_notify=None,
):
    """对所有 UP 主各检测一次。返回 (推送条数, 本轮是否鉴权失败, 发现新动态数)。"""
    ua = cfg.get("user_agent") or "Mozilla/5.0"
    timeout = cfg.get("request_timeout") or 10
    keep_recent = cfg.get("keep_recent") or 50
    retry_cfg = cfg.get("retry") or {}
    global_mode = cfg.get("keywords_mode") or "any"

    cookies_raw = cfg.get("cookies") or {}
    cookies = {k: v for k, v in cookies_raw.items() if v and v != "PUT_YOUR_SESSDATA_HERE"}

    # UP 等级默认值
    default_level = (cfg.get("watch_default_level") or "L2").upper()
    # 开播假动态是否跳过（默认跳过，避免与直播间检测脚本重复通知）
    default_skip_live = cfg.get("skip_live_dynamics")
    if default_skip_live is None:
        default_skip_live = True

    pushed_count = 0
    auth_failed = False
    total_new = 0
    fetch_successes = 0
    fetch_failures = 0
    target_health = {}
    fingerprints = _load_json(CONTENT_FINGERPRINTS_PATH, {}) if record_seen else {}
    if not isinstance(fingerprints, dict):
        fingerprints = {}
    fingerprints_dirty = False

    for entry in cfg.get("watch_list", []):
        mid = str(entry.get("mid", ""))
        name = entry.get("name") or ""
        level = (entry.get("level") or default_level).upper()
        keywords = entry.get("keywords") or []
        mode = entry.get("keywords_mode") or global_mode
        exclude = entry.get("exclude") or []
        skip_live = entry.get("skip_live_dynamics")
        if skip_live is None:
            skip_live = default_skip_live
        if not mid:
            continue

        try:
            items = fetch_dynamics(
                mid, ua, timeout, cookies, retry_cfg, limit=keep_recent,
                persist_cache=record_seen,
            )
        except AuthExpiredError as e:
            target_health[mid] = dict(name=name or mid, ok=False, error_type="auth",
                fetch_mode=getattr(e, 'fetch_mode', 'unknown'))
            auth_failed = True
            fetch_failures += 1
            log.error("[%s/%s] 鉴权失败：%s", name or mid, mid, e)
            continue
        except RiskControlError as e:
            target_health[mid] = dict(name=name or mid, ok=False, error_type="risk_control",
                fetch_mode=getattr(e, 'fetch_mode', 'unknown'))
            fetch_failures += 1
            log.error("[%s/%s] B站风控：%s", name or mid, mid, e)
            continue
        except Exception as e:
            fetch_failures += 1
            target_health[mid] = dict(name=name or mid, ok=False, error_type=type(e).__name__,
                fetch_mode=getattr(e, 'fetch_mode', 'unknown'))
            log.error("[%s/%s] 拉取失败：%s", name or mid, mid, e)
            continue
        fetch_successes += 1
        target_health[mid] = dict(name=name or mid, ok=True, error_type="",
            fetch_mode=getattr(items, 'fetch_mode', 'unknown'),
            anonymous_failure=getattr(items, 'anonymous_failure', ''), item_count=len(items))
        if target_health[mid]['fetch_mode'] == 'anonymous':
            log.info('[%s/%s] 匿名抓取成功，返回 %d 条（未使用账号Cookie）。', name or mid, mid, len(items))

        if record_seen:
            for raw_item in items:
                snapshot_unknown_dynamic_schema(raw_item)

        parsed_list = [parse_item(it) for it in items]
        parsed_list = [p for p in parsed_list if p and p["id_str"]]
        if not parsed_list:
            log.info("[%s/%s] 本轮无动态。", name or mid, mid)
            continue

        # Record when this response became visible to the monitor. This timestamp
        # follows the item into the durable outbox and does not change poll rate.
        detected_at_ts = time.time()
        for parsed in parsed_list:
            parsed["_detected_at_ts"] = detected_at_ts

        if record_seen:
            track_dynamic_edits(
                mid, name, parsed_list, fingerprints,
                keep_recent=keep_recent, persist_history=True,
            )
            fingerprints_dirty = True

        known = set(seen.get(mid, []))
        is_first_run = mid not in seen

        # 增量
        new_items = [p for p in parsed_list if p["id_str"] not in known]

        # 回溯默认也是幂等的；只有显式 force_backfill 才重复处理已见记录。
        if backfill > 0:
            candidate_items = parsed_list[:backfill]
            if not force_backfill:
                candidate_items = [p for p in candidate_items if p["id_str"] not in known]
            log.info("[%s/%s] 回溯模式：候选 %d 条。", name or mid, mid, len(candidate_items))
        else:
            candidate_items = new_items

        current_order = [p["id_str"] for p in parsed_list]
        terminal_ids = set()

        # 开播假动态过滤：跳过 DYNAMIC_TYPE_LIVE / DYNAMIC_TYPE_LIVE_RCMD
        if skip_live:
            before_items = list(candidate_items)
            candidate_items = [p for p in candidate_items if p.get("type") not in LIVE_DYNAMIC_TYPES]
            kept_ids = {p["id_str"] for p in candidate_items}
            terminal_ids.update(p["id_str"] for p in before_items if p["id_str"] not in kept_ids)
            if len(before_items) != len(candidate_items):
                log.info("[%s/%s] 跳过 %d 条开播假动态（交给直播间检测脚本）。",
                         name or mid, mid, len(before_items) - len(candidate_items))

        # 关键词过滤（any/all/regex + exclude）
        before_items = list(candidate_items)
        candidate_items = [p for p in candidate_items if matches_keywords(p, keywords, mode, exclude)]
        kept_ids = {p["id_str"] for p in candidate_items}
        terminal_ids.update(p["id_str"] for p in before_items if p["id_str"] not in kept_ids)

        if is_first_run and backfill <= 0:
            if record_seen:
                _mark_seen(seen, mid, current_order, keep_recent, current_order)
            log.info(
                "[%s/%s] 首次运行：已记录 %d 条历史动态，本轮不推送。",
                name or mid, mid, len(current_order[:keep_recent]),
            )
            continue

        new_items = candidate_items
        # 日常防旧消息刷屏；用户明确要求的历史回溯不受年龄限制。
        _now_ts = int(time.time())
        _max_age = max(0, int(cfg.get("max_age_days", 7))) * 86400
        before_items = list(new_items)
        if backfill <= 0 and _max_age:
            new_items = [p for p in new_items if not p.get("_pub_ts") or (_now_ts - p["_pub_ts"]) < _max_age]
        kept_ids = {p["id_str"] for p in new_items}
        terminal_ids.update(p["id_str"] for p in before_items if p["id_str"] not in kept_ids)
        if len(before_items) != len(new_items):
            log.warning("[%s/%s] 年龄过滤：跳过 %d 条超过 %d 天的动态；可通过 --backfill 回溯。",
                        name or mid, mid, len(before_items) - len(new_items), _max_age // 86400)
            # 不能把年龄过滤的记录永久标记已处理，允许将来调整策略后补发。
            terminal_ids.difference_update(p["id_str"] for p in before_items if p["id_str"] not in kept_ids)
        if record_seen and terminal_ids:
            _mark_seen(seen, mid, terminal_ids, keep_recent, current_order)
        if backfill > 0:
            log.info("[%s/%s] 回溯模式：过滤后推送 %d 条。", name or mid, mid, len(new_items))

        if not new_items:
            log.info("[%s/%s] 本轮无新动态。", name or mid, mid)
            continue

        total_new += len(new_items)
        log.info("[%s/%s] 发现 %d 条新动态。", name or mid, mid, len(new_items))

        if not push:
            for p in new_items:
                log.info("  → %s", _line_for_parsed(p))
            if record_seen:
                _mark_seen(seen, mid, [p["id_str"] for p in new_items], keep_recent, current_order)
            continue
        if not (isinstance(notifier, FeishuNotifier) and notifier.available):
            log.error("[%s/%s] 飞书不可用，本批动态保留为未处理，下一轮重试。", name or mid, mid)
            continue

        # ---- 按 UP 等级路由 + AI 判定，分成 urgent / normal / skip 三组 ----
        #   L1 核心 UP：全部按 normal 推（跳过 AI，省钱省时）
        #   L2 关注 UP：过 AI 判定（urgent / normal / skip）
        #   L3 跟踪 UP：过 AI，但只推 urgent，其余强制 skip
        urgent_items = []
        normal_items = []
        skipped_ids = set()
        for p in sorted(new_items, key=lambda x: x["id_str"]):
            p["_ai_summary"] = ""
            p["_ai_action"] = ai_judge_mod.ACTION_NORMAL
            p["_level"] = level

            if level == "L1":
                # 核心 UP：不走 AI，直接当 normal
                action, summary = ai_judge_mod.ACTION_NORMAL, ""
                log.info("  [L1][NORMAL] %s", _line_for_parsed(p))
                normal_items.append(p)
                continue

            # L2 / L3：过 AI
            action, summary = _decide_action(ai, p)
            p["_ai_summary"] = summary
            p["_ai_action"] = action
            p["_ai_confidence"] = getattr(ai, "last_confidence", None)

            # 记录到反馈文件（供人工 review 调优提示词）
            if record_seen:
                record_ai_feedback(cfg, p, name, level)

            if action == ai_judge_mod.ACTION_URGENT:
                log.info("  [%s][URGENT] %s", level, _line_for_parsed(p))
                urgent_items.append(p)
            elif action == ai_judge_mod.ACTION_SKIP:
                log.info("  [%s][SKIP]   %s", level, _line_for_parsed(p))
                skipped_ids.add(p["id_str"])
                continue
            else:
                # normal
                if level == "L3" and not p.get("_ai_unavailable"):
                    # L3 跟踪 UP：非 urgent 一律不推
                    log.info("  [L3][SKIP]   %s（L3 仅推 urgent）", _line_for_parsed(p))
                    skipped_ids.add(p["id_str"])
                    continue
                log.info("  [%s][NORMAL] %s", level, _line_for_parsed(p))
                normal_items.append(p)

        author_name = new_items[0]["author_name"] if new_items else ""
        if in_quiet_hours(cfg) and quiet_strategy(cfg) == "skip":
            skipped_ids.update(p["id_str"] for p in normal_items)
            normal_items = []
        if record_seen and skipped_ids:
            _mark_seen(seen, mid, skipped_ids, keep_recent, current_order)

        if store is not None:
            stored_ids = []
            stored_ids.extend(enqueue_delivery(
                store, name, author_name, "urgent", urgent_items, force=force_backfill,
                relay_notify=relay_notify,
            ))
            stored_ids.extend(enqueue_delivery(
                store, name, author_name, "normal", normal_items, force=force_backfill,
                relay_notify=relay_notify,
            ))
            if record_seen and stored_ids:
                _mark_seen(seen, mid, stored_ids, keep_recent, current_order)
            pushed_count += flush_delivery_outbox(notifier, cfg, store)
            continue

        try:
            # urgent：立即单推，可破静默时段
            for p in urgent_items:
                pushed_count += _push_single(notifier, cfg, p, watch_name=name, urgent=True)
            # normal：聚合推（走静默逻辑）
            if normal_items:
                delivered = deliver(notifier, cfg, name, author_name, normal_items)
                pushed_count += delivered
                if record_seen and (delivered == len(normal_items) or in_quiet_hours(cfg)):
                    _mark_seen(
                        seen, mid, [p["id_str"] for p in normal_items], keep_recent, current_order,
                    )
        except Exception as e:
            log.error("[%s/%s] 推送编排异常：%s", name or mid, mid, e)

    if health is not None:
        health.update({
            "watch_count": len(cfg.get("watch_list", [])),
            "fetch_successes": fetch_successes,
            "fetch_failures": fetch_failures,
            "auth_failed": auth_failed,
            "targets": target_health,
        })
    if record_seen and fingerprints_dirty:
        _save_json(CONTENT_FINGERPRINTS_PATH, fingerprints)
    return pushed_count, auth_failed, total_new


def _build_ai_text(parsed):
    """把动态结构化信息拼接成 AI 判定用的文本。"""
    parts = []
    if parsed.get("author_name"):
        parts.append(f"UP：{parsed['author_name']}")
    if parsed.get("type_label"):
        parts.append(f"类型：{parsed['type_label']}")
    if parsed.get("major_title"):
        parts.append(f"标题：{parsed['major_title']}")
    if parsed.get("desc_text"):
        parts.append(f"正文：{parsed['desc_text']}")
    if parsed.get("origin"):
        o = parsed["origin"]
        parts.append("【转发原文】")
        if o.get("author_name"):
            parts.append(f"  原 UP：{o['author_name']}")
        if o.get("type_label"):
            parts.append(f"  类型：{o['type_label']}")
        if o.get("major_title"):
            parts.append(f"  标题：{o['major_title']}")
        if o.get("desc_text"):
            parts.append(f"  正文：{o['desc_text']}")
    return "\n".join(parts).strip()


def _decide_action(ai, parsed):
    """对单条动态做 AI 判定。返回 (action, summary)。
    无 AI 实例或 AI 返回 fallback 时，按 fallback_action 处理。"""
    if ai is None:
        parsed["_ai_unavailable"] = True
        log.warning("AI 不可用：动态 %s 不按 L3 非 urgent 规则丢弃，降级普通投递。", parsed.get("id_str"))
        return ai_judge_mod.ACTION_NORMAL, ""
    text = _build_ai_text(parsed)
    if not text:
        # 没文字（如纯视频/纯图），AI 判不了 → 默认 normal
        parsed["_ai_unavailable"] = True
        return ai_judge_mod.ACTION_NORMAL, ""
    result = ai.judge(text)
    parsed["_ai_unavailable"] = result.get("source") == "fallback"
    if parsed["_ai_unavailable"]:
        log.warning("AI 判定失败：动态 %s 暂不分级，降级普通投递。", parsed.get("id_str"))
        result = dict(result, action=ai_judge_mod.ACTION_NORMAL)
    ai.last_confidence = result.get("confidence")
    ai.last_event = result.get("event") or {}
    parsed["_ai_confidence"] = result.get("confidence")
    parsed["_ai_event"] = result.get("event") or {}
    return result.get("action") or ai_judge_mod.ACTION_NORMAL, result.get("summary") or ""


def record_ai_feedback(cfg, parsed, watch_name, level):
    """把 AI 判定结果追加到 TSV，供人工 review 调优提示词。
    格式：时间 | UP名 | 等级 | 动态id | AI判定 | 摘要 | 正文预览 | 你的标注(初始空)
    失败不影响主流程。"""
    fcfg = cfg.get("ai_feedback") or {}
    if not fcfg.get("enabled", True):
        return
    try:
        path = BASE_DIR / (fcfg.get("file_path") or "data/ai_decisions.tsv")
        path.parent.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        expected_header = (
            "时间\tUP名\t等级\t动态id\tAI判定\t置信度\t摘要\t地点\t事件时间\t"
            "活动类型\t证据\t正文预览\t你的标注(y/n,初始-)"
        )
        if path.exists() and path.stat().st_size:
            with path.open("r", encoding="utf-8") as existing:
                current_header = existing.readline().rstrip("\r\n")
            if current_header != expected_header:
                legacy = path.with_name(
                    f"{path.stem}.legacy-{datetime.now().strftime('%Y%m%d-%H%M%S')}{path.suffix}"
                )
                path.replace(legacy)
                log.info("AI 反馈表结构已升级，旧文件保留为 %s。", legacy.name)
        write_header = not path.exists() or path.stat().st_size == 0
        # 正文预览（去掉制表符/换行，截断）
        text = (parsed.get("desc_text") or parsed.get("major_title") or "").replace("\t", " ").replace("\n", " ")
        if len(text) > 80:
            text = text[:80] + "…"
        summary = (parsed.get("_ai_summary") or "").replace("\t", " ").replace("\n", " ")
        # 用 tab 分隔；最后一列是用户标注位，用 "-" 占位（避免行尾空字段被工具 trim 丢列）
        # 用户 review 时把 "-" 改成 y（判对）/ n（判错）
        event = parsed.get("_ai_event") or {}
        row = [
            ts, watch_name, level, parsed.get("id_str", ""),
            parsed.get("_ai_action", ""), str(parsed.get("_ai_confidence") or ""),
            summary, str(event.get("location") or ""), str(event.get("time_text") or ""),
            str(event.get("event_type") or ""), str(event.get("evidence") or ""), text, "-",
        ]
        row = [str(value).replace("\t", " ").replace("\n", " ") for value in row]
        with path.open("a", encoding="utf-8") as f:
            if write_header:
                f.write(expected_header + "\n")
            f.write("\t".join(row) + "\n")
    except Exception as e:
        log.debug("AI 反馈记录失败（不影响运行）：%s", e)


def _push_single(
    notifier, cfg, parsed, watch_name, urgent=False, raise_on_error=False, *, skip_robin=False,
):
    """立即单推一条（urgent 用，破静默）。返回 1。"""
    if urgent:
        prefix = "🔴【可能值得立即关注】"
    else:
        prefix = "📺"
    author = parsed.get("author_name") or watch_name
    title = f"{prefix} B站动态 · {author}"
    lines = _detail_for_parsed(parsed, watch_name)
    # 优先用 AI summary 做开头
    ai_summary = parsed.get("_ai_summary")
    if ai_summary:
        lines.insert(0, f"💡 {ai_summary}")
    try:
        notifier.send(title, lines, link=parsed.get("url"),
                      template="red" if urgent else "blue", skip_robin=skip_robin)
        return 1
    except Exception as e:
        log.error("立即推送失败（%s）：%s", parsed.get("url"), e)
        if raise_on_error:
            raise
        return 0


# ============================================================
# 入口
# ============================================================
class _SingleInstance:
    """单实例锁（PID 文件 + 进程身份核对，允许回收 PID 复用留下的孤儿锁）。"""

    def __init__(self, path):
        self.path = path
        self.pid = None
        self.guard = None

    @staticmethod
    def _is_monitor_process(pid):
        try:
            process = psutil.Process(pid)
            command = [str(item).strip('"') for item in process.cmdline()]
            expected = Path(__file__).resolve()
            normalized_expected = str(expected).replace("\\", "/").lower()
            normalized_command = [item.replace("\\", "/").lower() for item in command]
            if normalized_expected in normalized_command:
                return True
            if any(Path(item).name.lower() == expected.name.lower() for item in command[1:]):
                return Path(process.cwd()).resolve() == expected.parent
            return False
        except (psutil.NoSuchProcess, psutil.ZombieProcess, OSError):
            return False
        except psutil.AccessDenied:
            # 无法检查身份时宁可保留现有进程，避免并发启动第二份监控。
            return True

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # A separate stable inode remains locked while the watchdog reads the PID file.
        guard = self.path.with_suffix(".guard").open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                guard.seek(0)
                msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            guard.close()
            return False
        try:
            try:
                old_pid = int(self.path.read_text(encoding="utf-8").strip())
            except (FileNotFoundError, ValueError):
                old_pid = 0
            if old_pid and old_pid != os.getpid() and self._is_monitor_process(old_pid):
                guard.close()
                return False
            self.path.write_text(str(os.getpid()), encoding="utf-8")
        except BaseException:
            guard.close()
            raise
        self.guard = guard
        self.pid = os.getpid()
        return True

    def release(self):
        try:
            if not self.path.exists() or self.pid is None:
                return
            written_pid = int(self.path.read_text(encoding="utf-8").strip())
            if written_pid == self.pid:
                self.path.unlink()
        except (OSError, ValueError):
            pass
        finally:
            if self.guard:
                self.guard.close()
                self.guard = None
            self.pid = None


def main():
    parser = argparse.ArgumentParser(description="B站动态更新检测 → 飞书推送")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="只检测一轮后退出")
    mode.add_argument("--init", action="store_true", help="仅初始化 seen.json，不推送")
    parser.add_argument("--backfill", type=int, default=0, metavar="N",
                        help="启动时把每个 UP 最近 N 条历史动态也推送一次")
    parser.add_argument("--force-backfill", action="store_true",
                        help="允许回溯已处理过的动态；默认回溯也是幂等的")
    parser.add_argument("--validate-config", action="store_true",
                        help="校验 config.yaml 后退出")
    parser.add_argument("--dry-run", action="store_true",
                        help="只检测、判定、打印，不实际推送")
    parser.add_argument("--test-push", action="store_true",
                        help="发一条测试消息到飞书后退出")
    parser.add_argument("--debug", action="store_true",
                        help="开启 DEBUG 级别日志")
    args = parser.parse_args()
    if args.dry_run and args.test_push:
        parser.error("--dry-run 与 --test-push 不能同时使用")
    if args.force_backfill and args.backfill <= 0:
        parser.error("--force-backfill 必须与 --backfill N 一起使用")

    if args.validate_config:
        cfg = load_config()
        print("配置校验通过。")
        return

    if args.dry_run and not args.once:
        print("--dry-run 已启用，按单次检测运行（不进入常驻循环）。")
        args.once = True

    # 优雅处理 SIGTERM（服务/容器场景）
    def _handle_signal(signum, frame):
        raise KeyboardInterrupt()

    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_signal)

    cfg = None
    seen = {}
    try:
        cfg = load_config()
        setup_logging(cfg, debug=args.debug)
        log.addFilter(SecretFilter())
        log.info("===== B站动态监控启动 =====")

        DATA_DIR.mkdir(parents=True, exist_ok=True)

        # 单实例锁：避免看门狗重启时双实例并发写状态文件
        locker = _SingleInstance(LOCK_PATH)
        if not locker.acquire():
            log.error("检测到已有实例在运行（%s），本次启动退出。", LOCK_PATH)
            return

        try:
            log.info("获取到运行锁")
            seen = load_seen()
            notifier = build_notifier(cfg)
            ai = ai_judge_mod.AIJudge(cfg)
            if args.dry_run:
                ai._cache_persist = False
            store = None if args.dry_run else DeliveryStore(STATE_DB_PATH)
            if store is not None:
                migrate_legacy_pending(store)
            if ai.available:
                log.info("AI 内容判定已启用（模型 %s）。urgent 立即推 / skip 不推 / normal 聚合推。", ai.model)
            else:
                log.info("AI 判定未生效（无 key 或 disabled），动态按 fallback=%s 处理。", ai.fallback_action)

            if args.test_push:
                notifier.send(
                    "📢 B站动态监控测试消息",
                    ["如果你收到这条消息，说明飞书 webhook 配置正确。"],
                )
                log.info("测试消息已发送。")
                return

            if args.init:
                check_once(cfg, seen, notifier, push=False, ai=ai)
                save_seen(seen)
                log.info("初始化完成，已写入 %s。", SEEN_PATH)
                return

            if args.once:
                if store is not None:
                    flushed = flush_delivery_outbox(notifier, cfg, store)
                else:
                    flushed = 0
                newly_pushed, _, total_new = check_once(
                    cfg, seen, notifier, push=not args.dry_run,
                    backfill=args.backfill, ai=ai, store=store,
                    record_seen=not args.dry_run,
                    force_backfill=args.force_backfill,
                    relay_notify=notify_robin_async if not args.dry_run else None,
                )
                pushed = flushed + newly_pushed
                if not args.dry_run:
                    save_seen(seen)
                log.info("单次检测完成：发现新动态 %d 条，推送 %d 条。", total_new, pushed)
                return

            _run_loop(cfg, seen, notifier, ai, args, store)

        finally:
            locker.release()

    except KeyboardInterrupt:
        log.info("收到退出信号，保存状态并退出……")
        if not args.dry_run:
            save_seen(seen)
        log.info("已退出。")
    except SystemExit:
        # argparse 错误等，正常退出不打告警
        raise
    except Exception as e:
        # 全局兜底：任何漏网异常 → 飞书告警 + 非零退出码（看门狗据此重启）
        log.exception("致命错误，进程即将退出：%s", e)
        try:
            if not args.dry_run:
                save_seen(seen)
        except Exception:
            pass
        if not args.dry_run:
            send_crash_alert(cfg, repr(e))
        raise SystemExit(1)


def _run_loop(cfg, seen, notifier, ai, args, store):
    """常驻主循环。独立出来便于全局 try/except 包裹。"""
    reloader = _HotConfigReloader(cfg)
    interval = max(int(cfg.get("interval") or 300), 30)
    log.info(
        "常驻循环：间隔 %d 秒，监听 %d 个 UP；配置热加载已启用。",
        interval, len(cfg.get("watch_list", [])),
    )

    def activate(candidate):
        """Build dependent objects before publishing a new config snapshot."""
        nonlocal cfg, notifier, ai, interval
        try:
            candidate_notifier = build_notifier(candidate)
            candidate_ai = ai_judge_mod.AIJudge(candidate)
        except Exception as exc:
            # Config validation succeeded but a dependent runtime component did
            # not. Keep every component on the same previous snapshot.
            reloader.current_cfg = cfg
            log.error("配置热加载运行时初始化失败，继续使用上一份有效配置：%s", exc)
            return False
        cfg = candidate
        notifier = candidate_notifier
        ai = candidate_ai
        interval = max(int(cfg.get("interval") or 300), 30)
        return True

    consecutive_auth_fail = 0
    # 首次启动若要回溯，先 flush + backfill
    if args.backfill > 0:
        try:
            check_once(
                cfg, seen, notifier, push=True, backfill=args.backfill, ai=ai,
                store=store, force_backfill=args.force_backfill,
                relay_notify=notify_robin_async,
            )
            save_seen(seen)
            log.info("启动回溯推送完成。")
        except Exception as e:
            log.exception("启动回溯异常：%s", e)

    while True:
        reloaded = reloader.reload_if_changed()
        if reloaded is not None:
            activate(reloaded)

        started = time.time()
        cycle_health = {}
        try:
            if cfg.get("cookies_from_secure_store"):
                try:
                    cycle_health["auth_refresh"] = bili_auth.maintain_session()
                except Exception as error:
                    cycle_health["auth_refresh"] = {"status": "error", "last_error": type(error).__name__}
                    log.warning("登录续期暂未完成，保留当前登录态继续检查：%s", type(error).__name__)
                _load_backup_login(cfg)
                cycle_health['backup_login_error'] = cfg.get('_backup_login_error')
            flush_delivery_outbox(notifier, cfg, store)
            _, auth_failed, _ = check_once(
                cfg, seen, notifier, push=True, ai=ai, store=store,
                health=cycle_health, relay_notify=notify_robin_async,
            )
            login_state = login_state_for_cycle(cfg, cycle_health)
            cycle_health["login_state"] = login_state
            if login_state and login_state['ok'] is False:
                log.warning('备用登录态失效；匿名抓取仍按正常结果处理，请扫码更新备用登录态。')
            elif login_state and login_state['ok'] is None:
                log.warning('备用登录态暂无法校验（%s），不判为Cookie过期。', login_state['error_type'])
            auth_failed = auth_failed or bool(login_state and login_state["ok"] is False)
            cycle_health["auth_failed"] = auth_failed
            if auth_failed:
                consecutive_auth_fail += 1
                maybe_alert_cookie_expired(notifier, cfg, consecutive_auth_fail,
                                           confirmed=bool(login_state and login_state["ok"] is False))
            else:
                renewal_required = bool((cycle_health.get("auth_refresh") or {}).get("needs_login"))
                if renewal_required:
                    maybe_alert_cookie_expired(notifier, cfg, 0, confirmed=True, renewal_required=True)
                # An unavailable nav probe is not confirmed recovery. Retain
                # cooldown/failure history until a real logged-in result arrives.
                if login_state and login_state["ok"] is True and not renewal_required:
                    if consecutive_auth_fail > 0:
                        reset_alert_state()
                    consecutive_auth_fail = 0
            maybe_run_daily_self_check(cfg, cycle_health, notifier, store)
        except Exception as e:
            log.exception("本轮检测出现未预期异常：%s", e)
        finally:
            save_seen(seen)
            write_health(cycle_health, store, cfg.get("delivery") or {}, cfg)
            write_heartbeat()  # 心跳：供看门狗判断是否卡死
            try:
                store.prune_delivered()
            except Exception as exc:
                log.warning("旧投递记录清理失败，保留记录并继续监控：%s", exc)
        elapsed = time.time() - started
        sleep_secs = max(interval - int(elapsed), 5)
        log.info("本轮完成，等待 %d 秒……", sleep_secs)
        reloaded = _wait_with_delivery_retries(
            sleep_secs, notifier, cfg, store, reloader=reloader,
        )
        if reloaded is not None and activate(reloaded):
            log.info("配置已在原定检测边界在线切换，开始下一轮检测。")


def _wait_with_delivery_retries(sleep_secs, notifier, cfg, store, reloader=None):
    """Wait for the next Bilibili poll while retrying only the local delivery outbox."""
    delivery_cfg = cfg.get("delivery") or {}
    retry_interval = max(int(delivery_cfg.get("retry_interval") or 60), 10)
    deadline = time.monotonic() + max(float(sleep_secs), 0)
    next_delivery_retry = time.monotonic() + retry_interval
    pending_reload = None

    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return pending_reload
        now = time.monotonic()
        until_delivery_retry = max(next_delivery_retry - now, 0)
        time.sleep(min(2.0, remaining, until_delivery_retry or 0.05))

        if reloader is not None:
            reloaded = reloader.reload_if_changed()
            if reloaded is not None:
                # Keep the original Bilibili polling deadline. Configuration
                # edits must never become an extra network request.
                pending_reload = reloaded

        now = time.monotonic()
        if now >= deadline:
            return pending_reload
        if now < next_delivery_retry:
            continue
        try:
            delivered = flush_delivery_outbox(notifier, cfg, store)
            if delivered:
                log.info("等待期间补投成功 %d 条动态通知。", delivered)
        except Exception as e:
            log.error("等待期间刷新投递队列失败：%s", e)
        finally:
            refresh_delivery_health(store, delivery_cfg)
            write_heartbeat()
            next_delivery_retry = time.monotonic() + retry_interval


if __name__ == "__main__":
    main()
