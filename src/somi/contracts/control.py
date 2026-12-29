from __future__ import annotations

from collections.abc import Callable
from enum import IntEnum
from threading import Event
from typing import Protocol

from somi.contracts.observation import XYZ
from somi.contracts.skill import PerformanceKey
from somi.core.identity import RunIds


class Priority(IntEnum):
    BRAIN = 10
    CACHE = 20
    GUARD = 30
    HUMAN = 100


class Controller(Protocol):
    def profile(self, name: str) -> PerformanceKey: ...
    def performance(self, name: str) -> dict[str, int | float | None]: ...
    def move(
        self,
        name: str,
        offset: XYZ,
        *,
        ids: RunIds,
        payload: str,
        calibration: str,
        holding: str | None = None,
        cancel: Event | None = None,
        interlock: Callable[[], bool] | None = None,
    ) -> XYZ: ...
