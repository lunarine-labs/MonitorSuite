"""Small, thread-safe INI snapshot cache for the recorder runtime."""

from __future__ import annotations

import configparser
import math
import os
import threading
import time
from pathlib import Path
from typing import Callable


class ConfigSnapshotCache:
    """Cache a parsed INI file until its size or modification time changes."""

    def __init__(
        self,
        file_path: str | Path,
        *,
        encoding: str = "utf-8-sig",
        check_interval_seconds: float = 0.5,
        default_sections: tuple[str, ...] = (),
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self.path = Path(file_path)
        self.encoding = encoding
        self.check_interval_seconds = max(0.0, check_interval_seconds)
        self.default_sections = default_sections
        self.on_error = on_error
        self._lock = threading.RLock()
        self._parser: configparser.RawConfigParser | None = None
        self._signature: tuple[int, int] | None = None
        self._last_check = 0.0
        self._last_reported_error = ""
        self._numeric_values: dict[tuple[str, str], int | float] = {}
        self._invalid_numbers: set[tuple[str, str]] = set()
        self.reload_count = 0

    def _file_signature(self) -> tuple[int, int] | None:
        try:
            stat = self.path.stat()
            return stat.st_mtime_ns, stat.st_size
        except FileNotFoundError:
            return None

    def _report_error(self, error: Exception) -> None:
        message = f"读取配置快照失败，继续使用上一份有效配置：{error}"
        if message == self._last_reported_error:
            return
        self._last_reported_error = message
        if self.on_error:
            self.on_error(message)

    def _load_locked(self, *, force: bool = False) -> configparser.RawConfigParser | None:
        now = time.monotonic()
        if not force and self._parser is not None and now - self._last_check < self.check_interval_seconds:
            return self._parser
        self._last_check = now

        try:
            signature = self._file_signature()
        except OSError as error:
            self._report_error(error)
            return self._parser

        if not force and self._parser is not None and signature == self._signature:
            return self._parser

        candidate = configparser.RawConfigParser()
        try:
            if signature is not None:
                with self.path.open("r", encoding=self.encoding) as stream:
                    candidate.read_file(stream)
        except (OSError, configparser.Error) as error:
            self._report_error(error)
            return self._parser

        self._parser = candidate
        self._signature = signature
        self._last_reported_error = ""
        self.reload_count += 1
        return candidate

    def _persist_locked(self, parser: configparser.RawConfigParser) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(
            f"{self.path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
        )
        try:
            with temporary.open("w", encoding=self.encoding) as stream:
                parser.write(stream)
            os.replace(temporary, self.path)
            self._signature = self._file_signature()
            self._last_check = time.monotonic()
            self._last_reported_error = ""
        finally:
            try:
                temporary.unlink(missing_ok=True)
            except OSError:
                pass

    def get(self, section: str, option: str, default_value: object) -> object:
        with self._lock:
            parser = self._load_locked()
            if parser is None:
                return default_value

            for required in (*self.default_sections, section):
                if not parser.has_section(required):
                    parser.add_section(required)

            if parser.has_option(section, option):
                return parser.get(section, option)

            parser.set(section, option, str(default_value))
            try:
                self._persist_locked(parser)
            except OSError as error:
                self._report_error(error)
            return default_value

    def get_number(self, section: str, option: str, default: int | float, *, minimum: int = 0):
        with self._lock:
            raw = self.get(section, option, default)
            key = (section, option)
            try:
                value = type(default)(raw)
                if not math.isfinite(value) or value < minimum:
                    raise ValueError
            except (TypeError, ValueError, OverflowError):
                value = self._numeric_values.get(key, default)
                if key not in self._invalid_numbers and self.on_error:
                    self.on_error(f"「{option}」数值无效，继续使用 {value}。")
                self._invalid_numbers.add(key)
                return value
            self._invalid_numbers.discard(key)
            self._numeric_values[key] = value
            return value

