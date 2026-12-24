"""Structured JSONL audit black-box logger."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from somi.core.identity import IdentityScope

AuditEventType = Literal[
    "tool_call",
    "guard_allow",
    "guard_reject",
    "human_takeover",
    "human_release",
    "estop",
]


class AuditEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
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


class AuditLogger:
    """Append-only JSONL audit log."""

    def __init__(self, path: Path, identity: IdentityScope | None = None) -> None:
        self.identity = identity
        self._path = path
        self._path.parent.mkdir(parents=True, exist_ok=True)

    @property
    def path(self) -> Path:
        return self._path

    def record(self, event: AuditEvent) -> None:
        if self.identity:
            event = event.model_copy(update=self.identity.current.model_dump())
        with self._path.open("a", encoding="utf-8") as f:
            f.write(event.model_dump_json() + "\n")
            f.flush()

    def read_all(self) -> list[AuditEvent]:
        if not self._path.exists():
            return []
        lines = self._path.read_text(encoding="utf-8").splitlines()
        return [AuditEvent.model_validate_json(line) for line in lines if line.strip()]
