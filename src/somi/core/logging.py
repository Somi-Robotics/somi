"""Logging setup. Library code only uses ``get_logger``; the CLI calls ``setup``."""

from __future__ import annotations

import logging

from rich.logging import RichHandler

_ROOT = "somi"


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name if name.startswith(_ROOT) else f"{_ROOT}.{name}")


def setup(level: str = "INFO") -> None:
    root = logging.getLogger(_ROOT)
    root.setLevel(level)
    if not any(isinstance(h, RichHandler) for h in root.handlers):
        root.addHandler(RichHandler(rich_tracebacks=True, show_path=False))
    root.propagate = False
