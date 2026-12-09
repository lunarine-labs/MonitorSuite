# -*- coding: utf-8 -*-
"""
AI 内容判定模块（纯文本，极简三档）

输入一条动态的文字内容，输出三档判定之一：
- urgent : 文字提到外出/室外/线下活动/签售 等 → 立即推
- skip   : 纯日常碎碎念（天气/情绪/吃饭等无信息量）→ 不推
- normal : 其他有价值内容（新作品/公告等）→ 聚合推

设计原则：
- 无 API key 或 enabled=false → 返回 None（调用方按 fallback 决定，默认推）
- AI 超时/失败/返回非 JSON → 返回 None（同上，不漏推）
- 判断宽松，沾边室外即 urgent，宁可误推不可漏
- 本地缓存：相同正文 hash 不重复调用
"""

import hashlib
import json
import logging
import re
from pathlib import Path

import requests

log = logging.getLogger("bili-dynamic")

# 动作枚举
ACTION_URGENT = "urgent"
ACTION_SKIP = "skip"
ACTION_NORMAL = "normal"
VALID_ACTIONS = {ACTION_URGENT, ACTION_SKIP, ACTION_NORMAL}

# 智谱 GLM 默认接入参数
DEFAULT_BASE_URL = "https://open.bigmodel.cn/api/paas/v4"
DEFAULT_MODEL = "glm-4-flash"

# Bump this when the output contract or decision policy changes.
DEFAULT_PROMPT_VERSION = "2026-07-13-v2"

# 系统提示词（针对"室外/线下"场景宽松判定）
SYSTEM_PROMPT = """你是 B 站动态推送助手。用户关心：UP 主是否外出/在室外/参加线下活动，以便有机会线下接触。

我会把动态的结构化信息发给你，可能包括：UP 名、类型、标题、正文，以及转发原文的对应信息。

请根据这些信息判断推送优先级：

- "urgent"：文字提到外出/室外/出门/在外面/逛街/拍摄/到某地/在某地/活动现场/签售/见面会/线下活动/路演 等。判定宽松，沾边即 urgent，宁可多推。
- "skip"：纯日常碎碎念，如天气、情绪、自拍、吃饭、起床、晚安等无信息量内容。
- "normal"：其他有价值内容，如新作品发布、公告、抽奖、有价值的信息。

注意：图片看不见，只依据文字判断。只要文字里能感觉到"人在外面/要去外面/在外参加活动"，就判 urgent。

只输出 JSON，不要任何解释：
{"action":"urgent 或 skip 或 normal","summary":"25字以内中文摘要","confidence":0到1,"event":{"is_offline":true或false,"location":"地点或空字符串","time_text":"原文中的时间或空字符串","event_type":"活动类型或空字符串","evidence":"支持判断的简短原文证据"}}"""


class AIJudge:
    """AI 内容判定器。无 key 时返回 None，由调用方 fallback。"""

    def __init__(self, cfg):
        ai_cfg = cfg.get("ai") or {}
        self.enabled = bool(ai_cfg.get("enabled", True))
        self.api_key = ai_cfg.get("api_key") or ""
        self.model = ai_cfg.get("model") or DEFAULT_MODEL
        self.base_url = ai_cfg.get("base_url") or DEFAULT_BASE_URL
        self.timeout = int(ai_cfg.get("timeout", 8))
        self.prompt_version = ai_cfg.get("prompt_version") or DEFAULT_PROMPT_VERSION
        # AI 不可用时，规则没拦的动态默认推（normal）还是不推（skip）
        self.fallback_action = ai_cfg.get("fallback_action", ACTION_NORMAL)

        # 缓存（避免同样正文重复调用）+ 落盘持久化
        self._cache = {}
        # 缓存文件路径：相对主脚本目录。cache_persist=false 可关闭
        self._cache_persist = bool(ai_cfg.get("cache_persist", True))
        base_dir = Path(__file__).resolve().parent
        self._cache_path = base_dir / (ai_cfg.get("cache_path") or "data/ai_cache.json")
        self._cache_max = int(ai_cfg.get("cache_max", 2000))
        if self._cache_persist:
            self._load_cache()

        self.available = bool(self.enabled and self.api_key)
        if self.enabled and not self.api_key:
            log.info("AI 判定已启用但未配置 api_key，将走 fallback（默认 %s）。", self.fallback_action)

    def _load_cache(self):
        try:
            if self._cache_path.exists():
                data = json.loads(self._cache_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._cache = {
                        key: value for key, value in data.items()
                        if len(key) == 64 and isinstance(value, dict)
                    }
                    log.debug("AI 缓存已加载 %d 条", len(self._cache))
        except Exception as e:
            log.debug("AI 缓存加载失败（忽略）：%s", e, exc_info=True)

    def _persist_cache(self):
        if not self._cache_persist:
            return
        try:
            self._cache_path.parent.mkdir(parents=True, exist_ok=True)
            # 超过上限时只保留最近加入的部分
            if self._cache_max == 0:
                self._cache = {}
            elif len(self._cache) > self._cache_max:
                items = list(self._cache.items())[-self._cache_max:]
                self._cache = dict(items)
            tmp = self._cache_path.with_suffix(self._cache_path.suffix + ".tmp")
            tmp.write_text(
                json.dumps(self._cache, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            tmp.replace(self._cache_path)
        except Exception as e:
            log.debug("AI 缓存写入失败（忽略）：%s", e, exc_info=True)

    # ---------------- 对外接口 ----------------
    def judge(self, text):
        """
        判定一条动态文字。
        text: 动态正文（必要时拼接标题，外部传入）
        返回 dict：{"action": str, "summary": str, "source": "ai|fallback"}
          - source=ai   表示 AI 真实判定
          - source=fallback 表示 AI 没生效，用 fallback_action
        """
        text = (text or "").strip()
        if not self.available:
            return self._fallback()

        # 缓存命中
        key_material = f"{self.prompt_version}\0{self.model}\0{SYSTEM_PROMPT}\0{text}"
        key = hashlib.sha256(key_material.encode("utf-8")).hexdigest()
        if key in self._cache:
            cached = dict(self._cache[key])
            cached["source"] = "ai-cache"
            return cached

        try:
            result = self._call_api(text)
            if result and result.get("action") in VALID_ACTIONS:
                result = self._normalize_result(result)
                self._cache[key] = result
                self._persist_cache()
                return {**result, "source": "ai"}
        except Exception as e:
            log.warning("AI 判定异常（fallback=%s）：%s", self.fallback_action, e)

        return self._fallback()

    # ---------------- 内部 ----------------
    def _fallback(self):
        return {
            "action": self.fallback_action,
            "summary": "",
            "confidence": 0.0,
            "event": {},
            "source": "fallback",
        }

    @staticmethod
    def _normalize_result(result):
        event = result.get("event") if isinstance(result.get("event"), dict) else {}
        try:
            confidence = min(max(float(result.get("confidence", 0.5)), 0.0), 1.0)
        except (TypeError, ValueError):
            confidence = 0.5
        return {
            "action": result.get("action"),
            "summary": str(result.get("summary") or "")[:50],
            "confidence": confidence,
            "event": {
                "is_offline": bool(event.get("is_offline", False)),
                "location": str(event.get("location") or "")[:100],
                "time_text": str(event.get("time_text") or "")[:100],
                "event_type": str(event.get("event_type") or "")[:100],
                "evidence": str(event.get("evidence") or "")[:200],
            },
        }

    def _call_api(self, text):
        """调用智谱 GLM。返回解析后的 dict 或 None。"""
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"动态内容：\n{text}"},
            ],
            "temperature": 0.1,   # 判定类任务要稳定
            "max_tokens": 100,
        }
        try:
            resp = requests.post(url, headers=headers, json=body, timeout=self.timeout)
            resp.raise_for_status()
        except requests.RequestException as e:
            # 不记录原始异常（可能含 headers/api_key），只记录异常类型
            raise RuntimeError(f"AI API 调用失败: {e.__class__.__name__}") from None
        data = resp.json()
        # 标准 OpenAI 兼容格式
        choices = data.get("choices") or []
        if not choices:
            return None
        content = (choices[0].get("message") or {}).get("content") or ""
        return self._parse_json(content)

    @staticmethod
    def _parse_json(content):
        """从模型回复里提取 JSON（容错：可能带 ```json 代码块或多余文字）。"""
        if not content:
            return None
        # 尝试直接解析
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            pass
        # 尝试提取代码块
        m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", content, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(1))
            except json.JSONDecodeError:
                pass
        # 尝试提取第一个 {...}
        m = re.search(r"\{[^{}]*\}", content, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(0))
            except json.JSONDecodeError:
                pass
        return None
