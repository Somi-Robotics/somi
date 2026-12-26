"""Structured JSONL audit black-box logger."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from time import monotonic_ns
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from somi.core.identity import IdentityScope
from somi.core.timeline import CLOCK_DOMAIN

AuditEventType = Literal[
    "tool_call",
    "guard_allow",
    "guard_reject",
    "human_takeover",
    "human_release",
    "peer_pause",
    "plugin_permission",
    "estop",
]


class AuditEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    domain: str = ""
    monotonic_ns: int = 0
    sequence: int = 0
    event_type: AuditEventType
    actor: str
    tool: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)
    outcome: Literal["ok", "rejected", "error"] = "ok"
    reason: str = ""
    rule: str | None = None
    embodiment_id: str | None = None
    robot_id: str | None = None
    world_id: str | None = None
    task_id: str | None = None
    run_id: str | None = None
    action_id: str | None = None


# Share locks across logger instances without retaining every benchmark path.
_FILE_LOCKS = tuple(Lock() for _ in range(64))


class AuditLogger:
    """Append-only JSONL audit log."""

    def __init__(self, path: Path, identity: IdentityScope | None = None) -> None:
        self.identity = identity
        self._seq = 0
        self._path = path.absolute()
        self._lock = _FILE_LOCKS[hash(self._path.resolve()) % len(_FILE_LOCKS)]
        self._path.parent.mkdir(parents=True, exist_ok=True)

    @property
    def path(self) -> Path:
        return self._path

    def record(self, event: AuditEvent) -> None:
        if self.identity:
            # Always keep robot/world pinned to the owning runtime, while preserving
            # explicit task_id/run_id passed by cross-thread events (e.g. peer_pause).
            updates: dict[str, Any] = {
                "robot_id": event.robot_id or self.identity.robot.robot_id,
                "world_id": event.world_id or self.identity.robot.world_id,
            }
            if event.task_id is None:
                updates["task_id"] = self.identity.current.task_id
            if event.run_id is None:
                updates["run_id"] = self.identity.current.run_id
            event = event.model_copy(update=updates)

        # Windows append handles can race between seeking to EOF and writing.
        # Hold through close so buffered bytes are visible to the next reader.
        with self._lock, self._path.open("a", encoding="utf-8") as f:
            self._seq += 1
            stamped = event.model_copy(
                update=dict(domain=CLOCK_DOMAIN, sequence=self._seq, monotonic_ns=monotonic_ns())
            )
            f.write(stamped.model_dump_json() + "\n")

    def read_all(self) -> list[AuditEvent]:
        with self._lock:
            if not self._path.exists():
                return []
            lines = self._path.read_text(encoding="utf-8").splitlines()
        return [AuditEvent.model_validate_json(line) for line in lines if line.strip()]
