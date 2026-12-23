"""Runtime settings resolved from CLI flags, environment and defaults.

Precedence: explicit argument > environment variable (``SOMI_*``) > default.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path

from somi.core.errors import ConfigError

SUPPORTED_LANGS = ("en", "zh-CN")
_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")


def _normalize_lang(value: str) -> str:
    v = value.strip().replace("_", "-").split(".")[0]
    lowered = v.lower()
    if lowered.startswith("zh"):
        return "zh-CN"
    if lowered.startswith("en") or lowered in ("", "c", "posix"):
        return "en"
    raise ConfigError(f"unsupported language: {value!r}", supported=list(SUPPORTED_LANGS))


@dataclass(frozen=True)
class Settings:
    lang: str = "en"
    log_level: str = "INFO"
    home: Path = field(default_factory=lambda: Path.home() / ".somi")

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Settings:
        e = dict(os.environ) if env is None else env
        s = cls()
        if lang := e.get("SOMI_LANG"):
            s = replace(s, lang=_normalize_lang(lang))
        if level := e.get("SOMI_LOG_LEVEL"):
            s = s.with_log_level(level)
        if home := e.get("SOMI_HOME"):
            s = replace(s, home=Path(home).expanduser())
        return s

    def with_lang(self, lang: str) -> Settings:
        return replace(self, lang=_normalize_lang(lang))

    def with_log_level(self, level: str) -> Settings:
        up = level.upper()
        if up not in _LOG_LEVELS:
            raise ConfigError(f"invalid log level: {level!r}", supported=list(_LOG_LEVELS))
        return replace(self, log_level=up)
