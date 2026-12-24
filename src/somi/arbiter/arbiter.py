"""Control arbiter: enforces ``Human > Guard > Cache > Brain`` and single exit."""

from __future__ import annotations

from collections.abc import Callable
from enum import IntEnum
from threading import Event, RLock
from typing import Any

from somi.audit.logger import AuditEvent, AuditLogger
from somi.core.errors import GuardRejectionError
from somi.core.identity import IdentityScope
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

    Every call passes Guard. Takeover cancels outstanding autonomous work.
    """

    def __init__(
        self,
        backend: RobotBackend,
        guard: Guard,
        registry: CapabilityRegistry,
        audit: AuditLogger | None = None,
    ) -> None:
        self._backend = backend
        if not hasattr(backend, "identity"):
            backend.identity = IdentityScope()
        self.identity = backend.identity
        if audit:
            audit.identity = self.identity
        self._guard = guard
        self._registry = registry
        self._audit = audit
        self._execution = RLock()
        self._transition = RLock()
        self._token = Event()
        self._human_active = False
        self._handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {}

    def register_handlers(
        self, handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]]
    ) -> None:
        """Register non-HAL capability tool handlers (still Guard & Audit protected)."""
        self._handlers.update(handlers)

    @property
    def human_active(self) -> bool:
        return self._human_active

    @property
    def token(self) -> Event:
        return self._token

    def takeover(self, reason: str = "manual preemption") -> None:
        # 先发取消信号，再等当前仿真步退出，避免两个线程同时写控制量。
        with self._transition:
            self._human_active = True
            self._token.set()
            with self._execution:
                self._backend.estop()
                self._token = Event()
                if self._audit:
                    self._audit.record(
                        AuditEvent(
                            event_type="human_takeover",
                            actor="human",
                            reason=reason,
                            embodiment_id=self._backend.embodiment_id,
                        )
                    )

    def release(self) -> None:
        with self._transition:
            if not self._human_active:
                return
            self._token.set()
            with self._execution:
                self._token = Event()
                self._human_active = False
                if self._audit:
                    self._audit.record(
                        AuditEvent(
                            event_type="human_release",
                            actor="human",
                            embodiment_id=self._backend.embodiment_id,
                        )
                    )

    def ensure_active(self, token: Event, *, manual: bool = False) -> None:
        if token.is_set() or token is not self._token or (self._human_active and not manual):
            raise GuardRejectionError(
                "Control changed; task cancelled", rule="arbiter.human_preempted"
            )

    def dispatch(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        actor: str = "brain",
        priority: Priority = Priority.BRAIN,
        token: Event | None = None,
    ) -> dict[str, Any]:
        token = token or self._token
        manual = priority == Priority.HUMAN
        error = ""
        try:
            self.ensure_active(token, manual=manual)
            spec = self._registry.get_tool(tool_name)
            validated = self._guard.check(tool_name, args, tool_spec=spec, actor=actor)
            with self._execution:
                self.ensure_active(token, manual=manual)
                args = validated
                if tool_name == "move_to_pose" and self._guard.charter.forbidden_zones:
                    self._guard.check_path(self._backend.state()["ee_pos_m"], args, actor)
                    self._backend.check_segment = lambda start, end: self._guard.check_path(
                        start, dict(zip("xyz", end, strict=True)), actor
                    )
                    self._backend.check_point = lambda pt: self._guard.check_point(pt, actor)

                self._backend.cancel_event = token
                try:
                    handler = self._handlers.get(tool_name)
                    if handler is not None:
                        result = handler(args)
                    else:
                        result = self._backend.execute(tool_name, args)
                    if tool_name == "check_reachability":
                        allowed, c_reason = self._guard.evaluate_pose(
                            float(args["x"]), float(args["y"]), float(args["z"])
                        )
                        kin_ok = bool(result.get("reachable"))
                        result = {
                            **result,
                            "kinematic_reachable": kin_ok,
                            "charter_allowed": allowed,
                            "reachable": kin_ok and allowed,
                            "reason": result.get("reason", "") if allowed else c_reason,
                        }
                    self.ensure_active(token, manual=manual)
                    return result
                except BaseException:
                    self._backend.estop()
                    raise
                finally:
                    self._backend.cancel_event = None
                    self._backend.check_segment = None
                    self._backend.check_point = None
        except BaseException as exc:
            error = str(exc) or type(exc).__name__
            raise
        finally:
            if self._audit:
                self._audit.record(
                    AuditEvent(
                        event_type="tool_call",
                        tool=tool_name,
                        actor=actor,
                        args=args,
                        outcome="error" if error else "ok",
                        reason=error,
                        embodiment_id=self._backend.embodiment_id,
                    )
                )
