# -*- coding: utf-8 -*-
"""Pydantic 配置模型，用于校验 config.yaml。"""

import re
from datetime import time as dtime
from typing import Any, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator


class StrictModel(BaseModel):
    model_config = {"extra": "forbid"}


class FeishuCfg(StrictModel):
    # auto / webhook / app
    mode: Literal["auto", "webhook", "app"] = "auto"
    webhook: str = ""
    secret: str = ""
    # app 企业应用机器人模式
    app_id: str = ""
    app_secret: str = ""
    chat_id: str = ""
    # app 模式收件人 id 类型：chat_id / open_id / user_id / email
    receive_id_type: Literal["chat_id", "open_id", "user_id", "email"] = "chat_id"


class CookieCfg(StrictModel):
    SESSDATA: str = ""
    bili_jct: str = ""
    buvid3: str = ""


class RetryCfg(StrictModel):
    max_attempts: int = Field(3, ge=1, le=10)
    base_delay: float = Field(2.0, ge=0, le=300)
    backoff: float = Field(2.0, ge=1, le=10)


class DeliveryCfg(StrictModel):
    # 飞书投递重试独立于 B 站抓取间隔，避免临时故障后等待整轮轮询。
    retry_interval: int = Field(60, ge=10, le=600)
    backlog_warn_seconds: int = Field(900, ge=60)
    backlog_warn_attempts: int = Field(3, ge=1)


class SelfCheckCfg(StrictModel):
    enabled: bool = True
    alert_cooldown: int = Field(86400, ge=3600)


class CookieAlertCfg(StrictModel):
    enabled: bool = True
    threshold: int = Field(3, ge=1)
    cooldown: int = Field(21600, ge=0)


class QuietHoursCfg(StrictModel):
    enabled: bool = False
    start: str = "00:00"
    end: str = "08:00"
    strategy: Literal["hold", "skip"] = "hold"

    @field_validator("start", "end")
    @classmethod
    def _valid_time(cls, value: str) -> str:
        try:
            dtime.fromisoformat(value)
        except ValueError as e:
            raise ValueError("must use HH:MM or HH:MM:SS format") from e
        return value


class PushCfg(StrictModel):
    mode: Literal["aggregate", "single"] = "aggregate"
    quiet_hours: QuietHoursCfg = Field(default_factory=QuietHoursCfg)
    throttle_seconds: float = Field(1.0, ge=0, le=3600)


class LoggingCfg(StrictModel):
    to_file: bool = True
    file_path: str = "logs/bili.log"
    max_mb: int = Field(10, ge=1)
    backup_count: int = Field(5, ge=0)


class AICfg(StrictModel):
    enabled: bool = True
    api_key: str = ""
    model: str = "glm-4-flash"
    base_url: str = "https://open.bigmodel.cn/api/paas/v4"
    timeout: int = Field(8, ge=1, le=120)
    fallback_action: Literal["urgent", "normal", "skip"] = "normal"
    prompt_version: str = "2026-07-13-v2"
    # AI 判定结果缓存落盘
    cache_persist: bool = True
    cache_path: str = "data/ai_cache.json"
    cache_max: int = Field(2000, ge=0, le=100000)


class WatchEntry(StrictModel):
    mid: str
    name: str = ""
    # Dashboard-only free-form note. The monitor intentionally does not parse
    # or act on it, but it must remain a valid part of the shared config.
    note: str = Field("", max_length=1200)
    level: Literal["L1", "L2", "L3"] = "L2"
    keywords: List[str] = Field(default_factory=list)
    keywords_mode: Literal["any", "all", "regex"] = "any"
    exclude: List[str] = Field(default_factory=list)
    # 单 UP 覆盖全局 skip_live_dynamics
    skip_live_dynamics: Optional[bool] = None

    @field_validator("mid")
    @classmethod
    def _valid_mid(cls, value: str) -> str:
        value = str(value).strip()
        if not value.isdigit() or int(value) <= 0:
            raise ValueError("mid must be a positive numeric Bilibili user id")
        return value

    @model_validator(mode="after")
    def _valid_regexes(self):
        if self.keywords_mode == "regex":
            for pattern in self.keywords:
                try:
                    re.compile(pattern)
                except re.error as e:
                    raise ValueError(f"invalid regex keyword {pattern!r}: {e}") from e
        return self


class AIFeedbackCfg(StrictModel):
    enabled: bool = True
    file_path: str = "data/ai_decisions.tsv"


class WatchdogCfg(StrictModel):
    enabled: bool = True
    interval: int = Field(180, ge=60)
    stale_seconds: int = Field(900, ge=60)
    business_stale_seconds: int = Field(1800, ge=60)
    max_consecutive_all_failed: int = Field(3, ge=1)
    restart_base_delay: int = Field(30, ge=0)
    restart_max_delay: int = Field(1800, ge=0)
    alert_enabled: bool = True
    alert_cooldown: int = Field(3600, ge=0)


class Config(StrictModel):
    interval: int = Field(300, ge=30)
    max_age_days: int = Field(7, ge=0, le=3650)  # 0=不按年龄过滤；主动回溯不受此限制
    keep_recent: int = Field(50, ge=1, le=400)
    # 时区，用于 quiet_hours 等时间判断。空=本机时区
    timezone: str = ""
    feishu: FeishuCfg = Field(default_factory=FeishuCfg)
    cookies: CookieCfg = Field(default_factory=CookieCfg)
    cookies_from_secure_store: bool = False
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
    )
    request_timeout: int = Field(10, ge=1, le=120)
    retry: RetryCfg = Field(default_factory=RetryCfg)
    delivery: DeliveryCfg = Field(default_factory=DeliveryCfg)
    self_check: SelfCheckCfg = Field(default_factory=SelfCheckCfg)
    cookie_alert: CookieAlertCfg = Field(default_factory=CookieAlertCfg)
    push: PushCfg = Field(default_factory=PushCfg)
    logging: LoggingCfg = Field(default_factory=LoggingCfg)
    ai: AICfg = Field(default_factory=AICfg)
    watch_list: List[WatchEntry] = Field(default_factory=list)
    watch_default_level: Literal["L1", "L2", "L3"] = "L2"
    keywords_mode: Literal["any", "all", "regex"] = "any"
    # 开播假动态是否跳过（已有直播间检测脚本时建议 true，默认 true）
    skip_live_dynamics: bool = True
    ai_feedback: AIFeedbackCfg = Field(default_factory=AIFeedbackCfg)
    watchdog: WatchdogCfg = Field(default_factory=WatchdogCfg)

    @field_validator("watch_list", mode="before")
    @classmethod
    def _ensure_watch_list(cls, v: Any) -> Any:
        return v or []

    @model_validator(mode="after")
    def _unique_watch_mids(self):
        mids = [entry.mid for entry in self.watch_list]
        duplicates = sorted({mid for mid in mids if mids.count(mid) > 1})
        if duplicates:
            raise ValueError(f"duplicate watch_list mid values: {', '.join(duplicates)}")
        return self
