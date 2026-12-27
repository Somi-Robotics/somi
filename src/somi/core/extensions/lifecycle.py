"""Optional lifecycle hooks for trusted capability factories."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

Handlers = dict[str, Callable[[dict[str, Any]], dict[str, Any]]]


@dataclass(frozen=True)
class ManagedCapability:
    handlers: Handlers
    close: Callable[[], None]
    start: Callable[[], None] | None = None
