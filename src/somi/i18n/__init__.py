"""Minimal i18n for user-facing CLI strings.

English (``en``) is canonical; missing keys fall back to English, then to the key.
"""

from __future__ import annotations

import json
from functools import cache
from importlib import resources
from typing import Any

DEFAULT_LANG = "en"
_current = DEFAULT_LANG


@cache
def _catalog(lang: str) -> dict[str, str]:
    path = resources.files("somi.i18n").joinpath("locales").joinpath(f"{lang}.json")
    if not path.is_file():
        return {}
    data: dict[str, str] = json.loads(path.read_text(encoding="utf-8"))
    return data


def set_lang(lang: str) -> None:
    global _current
    _current = lang


def get_lang() -> str:
    return _current


def t(key: str, **kwargs: Any) -> str:
    """Translate ``key`` in the current language and format with ``kwargs``."""
    text = _catalog(_current).get(key) or _catalog(DEFAULT_LANG).get(key) or key
    return text.format(**kwargs) if kwargs else text
