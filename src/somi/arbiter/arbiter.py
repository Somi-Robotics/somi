"""Control arbiter: enforces ``Human > Guard > Cache > Brain`` and single exit."""

from __future__ import annotations

from enum import IntEnum
from typing import Any

from somi.audit.logger import AuditEvent, AuditLogger
from somi.core.errors import GuardRejectionError
from somi.guard.guard import Guard
from somi.hal.base import RobotBackend
from somi.registry.registry import CapabilityRegistry


class Priority(IntEnum):
    BRAIN = 10
    CACHE = 20
    GUARD = 30
    HUMAN = 100


class Arbiter:
    """Single exit point to :class:`RobotBackend`.

    Every non-human call must pass :class:`Guard` and is rejected immediately
    whenever a human has preempted control.
    """

    def __init__(
        self,
        backend: RobotBackend,
        guard: Guard,
        registry: CapabilityRegistry,
        audit: AuditLogger | None = None,
    ) -> None:
        self._backend = backend
        self._guard = guard
        self._registry = registry
        self._audit = audit
        self._human_active = False

    @property
    def human_active(self) -> bool:
        return self._human_active

    def takeover(self, reason: str = "manual preemption") -> None:
        """Human immediately preempts control and halts active motion."""
        self._human_active = True
        self._backend.estop()
        if self._audit is not None:
            self._audit.record(
                AuditEvent(
                    event_type="human_takeover",
                    actor="human",
                    outcome="ok",
                    reason=reason,
                    embodiment_id=self._backend.embodiment_id,
                )
            )

    def release(self) -> None:
        """Human hands control back to autonomous callers."""
        self._human_active = False

    def dispatch(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        actor: str = "brain",
        priority: Priority = Priority.BRAIN,
    ) -> dict[str, Any]:
        """Validate and execute ``tool_name(args)`` on the backend."""
        if self._human_active and priority < Priority.HUMAN:
            msg = "human has taken over control; autonomous commands are paused"
            if self._audit is not None:
                self._audit.record(
                    AuditEvent(
                        event_type="guard_reject",
                        actor=actor,
                        tool=tool_name,
                        args=args,
                        outcome="rejected",
                        reason=msg,
                        rule="arbiter.human_preempted",
                        embodiment_id=self._backend.embodiment_id,
                    )
                )
            raise GuardRejectionError(msg, rule="arbiter.human_preempted", tool=tool_name)

        tool_spec = self._registry.get_tool(tool_name)
        if priority < Priority.HUMAN:
            self._guard.check(tool_name, args, tool_spec=tool_spec, actor=actor)

        return self._backend.execute(tool_name, args)
