"""Optional operator display contracts. These never grant a brain access to data."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field


class Signal(BaseModel):
    """A finite scalar or vector in a top-level, separately revocable state group."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    field: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_]*$")
    group: str = Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_]*$")
    key: str = ""
    label: str
    unit: str = Field(min_length=1)
    scale: float = Field(default=1, gt=0, allow_inf_nan=False)
    axes: tuple[str, ...] = ()
    frame: str = ""


class ViewSource(Protocol):
    def open_view(self, sample: Callable[[], dict[str, Any]]) -> View: ...


class View(Protocol):
    cameras: set[str]
    failed: bool

    def start(self) -> None: ...
    def close(self) -> None: ...
    def snapshot(self) -> dict[str, Any]: ...
    def seek(self, tick: object) -> Any: ...
    def get(
        self, name: str, view: object = None, at: int | None = None
    ) -> tuple[int, bytes] | None: ...
