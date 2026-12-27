"""Data models for the Somi communication bus."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from types import TracebackType
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from somi.contracts.capability import ToolSpec
from somi.core.identity import MountPose


class Subscription:
    """Idempotent handle returned by bus subscribe/advertise calls."""

    def __init__(self, unsubscribe: Callable[[], None]) -> None:
        self._unsubscribe = unsubscribe
        self._closed = False

    def unsubscribe(self) -> None:
        if not self._closed:
            self._closed = True
            self._unsubscribe()

    def close(self) -> None:
        self.unsubscribe()

    def __enter__(self) -> Subscription:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.unsubscribe()


class BusMessage(BaseModel):
    """Immutable envelope for Topic pub/sub messages."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    sequence: int = 0
    clock_domain: str = ""
    sampled_ns: int = 0
    msg_id: str = Field(default_factory=lambda: uuid4().hex)
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    topic: str
    sender_id: str
    world_id: str = "local"
    task_id: str | None = None
    run_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class NodeDescriptor(BaseModel):
    """Published metadata describing a robot node attached to the bus."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    generation: str = Field(default_factory=lambda: uuid4().hex)
    robot_id: str
    world_id: str
    embodiment_id: str
    mount_pose: MountPose = Field(default_factory=MountPose)
    tools: list[ToolSpec] = Field(default_factory=list)
    capabilities: list[str] = Field(default_factory=list)
    human_active: bool = False
    active_task_id: str | None = None
