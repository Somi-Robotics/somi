"""Optional lifecycle hooks for trusted capability factories."""

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass
from typing import Any

Handlers = dict[str, Callable[[dict[str, Any]], dict[str, Any]]]


@dataclass(frozen=True)
class ManagedCapability:
    handlers: Handlers
    close: Callable[[], None]
    start: Callable[[], None] | None = None


def prepare_provider(stack: ExitStack, provider: Any) -> Callable[[], None] | None:
    """Register rollback before validating or starting a trusted provider."""
    close = getattr(provider, "close", None)
    if close is not None:
        if not callable(close):
            raise TypeError("Invalid plugin close hook")
        stack.callback(close)
    start = getattr(provider, "start", None)
    if start is not None and not callable(start):
        raise TypeError("Invalid plugin start hook")
    return start
