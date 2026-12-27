"""Control arbiter: enforces ``Human > Guard > Cache > Brain`` and single exit."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from threading import Event, RLock
from time import monotonic, monotonic_ns
from typing import Any

from somi.contracts.control import Priority
from somi.contracts.driver import RobotBackend
from somi.core.audit.logger import AuditEvent, AuditLogger
from somi.core.errors import GuardRejectionError
from somi.core.events import EventStream
from somi.core.events.timeline import CLOCK_DOMAIN
from somi.core.identity import IdentityScope
from somi.core.registry.registry import CapabilityRegistry
from somi.core.scheduler.leases import Leases
from somi.safety.guard.guard import Guard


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
        self.events = audit.events if audit else EventStream()
        self._execution = RLock()
        self.action_seq = 0
        self.leases = Leases()
        self._transition = RLock()
        self._token = Event()
        self._human_active = False
        self._active_action_id: str | None = None
        self._in_flight_task_id: str | None = None
        self._in_flight_run_id: str | None = None
        self._attached_task_id: str | None = None
        self._attached_run_id: str | None = None
        self._takeover_listeners: list[Callable[[str | None, str], None]] = []
        self._release_listeners: list[Callable[[], None]] = []
        self._closed = False
        self._activity = RLock()
        self._active_handler: str | None = None
        self._revoked: set[str] = set()
        self._handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {}

    @property
    def audit_path(self) -> Path | None:
        return self._audit.path if self._audit else None

    def idle(self) -> bool:
        return (
            not (
                self._closed
                or self.human_active
                or self.active_action_id
                or self.active_task_id
                or self._active_handler
            )
            and self.leases.idle()
        )

    @property
    def active_action_id(self) -> str | None:
        return self._active_action_id

    @property
    def active_task_id(self) -> str | None:
        return self._in_flight_task_id or self._attached_task_id

    def is_bound(self, task_id: str, run_id: str) -> bool:
        with self._transition:
            return self._attached_task_id == task_id and self._attached_run_id == run_id

    def bind_task(self, task_id: str, run_id: str | None = None) -> None:
        """Keep ``task_id`` attached across tool-call gaps (e.g. while waiting for an LLM)."""
        with self._transition:
            self._attached_task_id = task_id
            self._attached_run_id = run_id

    def unbind_task(self, task_id: str | None = None) -> None:
        """Detach an open autonomous task once it completes or is aborted."""
        with self._transition:
            if task_id is None or self._attached_task_id == task_id:
                self._attached_task_id = None
                self._attached_run_id = None

    @contextmanager
    def task_context(self, task_id: str, run_id: str | None = None) -> Iterator[None]:
        """Bind ``task_id`` for the duration of a multi-step task, including LLM wait gaps."""

        def notify(name: str) -> None:
            ids = self.identity.current
            self.events.emit(
                name,
                robot_id=ids.robot_id,
                world_id=ids.world_id,
                task_id=task_id,
                run_id=run_id or ids.run_id,
            )

        self.bind_task(task_id, run_id)
        try:
            notify("task.started")
            yield
        except BaseException:
            notify("task.failed")
            raise
        else:
            notify("task.ended")
        finally:
            self.unbind_task(task_id)

    def add_takeover_listener(self, listener: Callable[[str | None, str], None]) -> None:
        """Register a callback invoked as ``listener(interrupted_task_id, reason)`` on takeover."""
        with self._transition:
            self._takeover_listeners.append(listener)

    def remove_takeover_listener(self, listener: Callable[[str | None, str], None]) -> None:
        with self._transition:
            if listener in self._takeover_listeners:
                self._takeover_listeners.remove(listener)

    def add_release_listener(self, listener: Callable[[], None]) -> None:
        """Register a callback invoked when human takeover is released."""
        with self._transition:
            self._release_listeners.append(listener)

    def remove_release_listener(self, listener: Callable[[], None]) -> None:
        with self._transition:
            if listener in self._release_listeners:
                self._release_listeners.remove(listener)

    def register_handlers(
        self, handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]]
    ) -> None:
        """Register non-HAL capability tool handlers (still Guard & Audit protected)."""
        with self._execution:
            self._handlers.update(handlers)

    def revoke_handlers(self, names: set[str]) -> None:
        # Signal a cooperative handler before waiting for its execution lock.
        with self._transition:
            with self._activity:
                self._revoked.update(names)
                cancelled = self._active_handler in names
                if cancelled:
                    self._token.set()
            with self._execution:
                for name in names:
                    self._handlers.pop(name, None)
                if cancelled and not self._closed:
                    self._token = Event()

    def shutdown(self) -> None:
        """Cancel cooperative work and drain dispatch before freeing the backend."""
        with self._transition:
            self._closed = True
            self._takeover_listeners.clear()
            self._release_listeners.clear()
            self._token.set()
            with self._execution:
                self._handlers.clear()

    @property
    def human_active(self) -> bool:
        return self._human_active

    @property
    def token(self) -> Event:
        return self._token

    def takeover(self, reason: str = "manual preemption") -> None:
        # 先发取消信号，再等当前仿真步退出，避免两个线程同时写控制量。
        with self._transition:
            if self._closed:
                return
            interrupted_task = self._in_flight_task_id or self._attached_task_id
            interrupted_run = self._in_flight_run_id or self._attached_run_id
            interrupted_action = self._active_action_id
            self._attached_task_id = None
            self._attached_run_id = None
            self._human_active = True
            self._token.set()
            listeners = list(self._takeover_listeners)
            with self._execution:
                self._backend.estop()
                self.action_seq += 1
                self._token = Event()
                if self._audit:
                    self._audit.record(
                        AuditEvent(
                            event_type="human_takeover",
                            actor="human",
                            reason=reason,
                            embodiment_id=self._backend.embodiment_id,
                            task_id=interrupted_task,
                            run_id=interrupted_run,
                            action_id=interrupted_action,
                        )
                    )
        # Notify listeners outside locks to prevent AB-BA lock inversion across peer robots.
        for listener in listeners:
            listener(interrupted_task, reason)

    def pause_task(self, task_id: str, reason: str = "peer takeover") -> bool:
        """Abort ``task_id`` if in-flight or attached between actions, without human takeover."""
        with self._transition:
            if self._closed:
                return False
            in_flight_match = self._in_flight_task_id == task_id
            attached_match = self._attached_task_id == task_id
            if not in_flight_match and not attached_match:
                return False
            matched_run = self._in_flight_run_id if in_flight_match else self._attached_run_id
            matched_action = self._active_action_id if in_flight_match else None
            if attached_match:
                self._attached_task_id = None
                self._attached_run_id = None
            self._token.set()
            with self._execution:
                self._backend.estop()
                self.action_seq += 1
                self._token = Event()
                if self._audit:
                    self._audit.record(
                        AuditEvent(
                            event_type="peer_pause",
                            actor="bus",
                            reason=reason,
                            embodiment_id=self._backend.embodiment_id,
                            task_id=task_id,
                            run_id=matched_run,
                            action_id=matched_action,
                        )
                    )
            return True

    def release(self) -> None:
        with self._transition:
            if self._closed:
                return
            if not self._human_active:
                return
            self._token.set()
            listeners = list(self._release_listeners)
            with self._execution:
                self._token = Event()
                self.action_seq += 1  # Discard queued plans using pre-takeover state.
                self._human_active = False
                if self._audit:
                    self._audit.record(
                        AuditEvent(
                            event_type="human_release",
                            actor="human",
                            embodiment_id=self._backend.embodiment_id,
                        )
                    )
        for listener in listeners:
            listener()

    def ensure_active(self, token: Event, *, manual: bool = False) -> None:
        if (
            self._closed
            or token.is_set()
            or token is not self._token
            or (self._human_active and not manual)
        ):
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
        action_id: str | None = None,
        expected_seq: int | None = None,
        deadline: float | None = None,
        watchdog: Callable[[], None] | None = None,
        path_margin_m: float = 0,
    ) -> dict[str, Any]:
        token = token or self._token
        manual = priority == Priority.HUMAN
        current_ids = self.identity.current
        action_id = action_id or self.identity.new_action_id()
        error = ""
        rejected = False
        reached: tuple[float, float, float] | None = None
        confirmed: bool | None = None
        tip_only: bool | None = None
        try:
            self.ensure_active(token, manual=manual)
            if tool_name in self._revoked:
                raise GuardRejectionError("Capability revoked", rule="plugin.revoked")
            spec = self._registry.get_tool(tool_name)
            validated = self._guard.check(tool_name, args, tool_spec=spec, actor=actor)
            with self._execution:
                self.ensure_active(token, manual=manual)
                if tool_name in self._revoked:
                    raise GuardRejectionError("Capability revoked", rule="plugin.revoked")
                if deadline is not None and monotonic() >= deadline:
                    raise GuardRejectionError("Expired action", rule="bus.deadline")
                if expected_seq is not None and expected_seq != self.action_seq:
                    raise GuardRejectionError("Stale action sequence", rule="bus.stale_state")
                if not manual and tool_name not in (
                    "get_body_state",
                    "check_reachability",
                    "estop",
                    "stop_motion",
                    "detect_objects_vision",
                ):
                    self.leases.admit_write(f"body/{current_ids.robot_id}", current_ids.run_id)
                self.action_seq += 1
                args = validated
                if tool_name in ("move_to_pose", "check_reachability") and (
                    self._guard.charter.forbidden_zones or path_margin_m
                ):
                    if tool_name == "move_to_pose":
                        self._guard.check_path(
                            self._backend.state()["ee_pos_m"], args, actor, margin=path_margin_m
                        )
                    self._backend.check_segment = lambda start, end: self._guard.check_path(
                        start,
                        dict(zip("xyz", end, strict=True)),
                        actor,
                        margin=path_margin_m,
                        workspace=False,
                    )
                    self._backend.check_point = lambda pt: (
                        self._guard.check_path(
                            pt,
                            dict(zip("xyz", pt, strict=True)),
                            actor,
                            margin=path_margin_m,
                            workspace=False,
                        )
                        if path_margin_m
                        else self._guard.check_point(pt, actor)
                    )

                if (
                    tool_name
                    not in (
                        "get_body_state",
                        "check_reachability",
                        "detect_objects_vision",
                        "stop_motion",
                        "estop",
                    )
                    and not manual
                ):
                    # Recheck occupancy on every cooperative driver step.
                    upstream = watchdog

                    def check_motion() -> None:
                        if upstream is not None:
                            upstream()
                        self.leases.admit_write(f"body/{current_ids.robot_id}", current_ids.run_id)

                    watchdog = check_motion
                self._backend.watchdog = watchdog
                self._backend.cancel_event = token
                self._active_action_id = action_id
                self._in_flight_task_id = current_ids.task_id
                self._in_flight_run_id = current_ids.run_id
                if not manual and (
                    self._attached_task_id is None
                    or self._attached_task_id == current_ids.task_id
                    or tool_name
                    not in ("get_body_state", "check_reachability", "detect_objects_vision")
                ):
                    self._attached_task_id = current_ids.task_id
                    self._attached_run_id = current_ids.run_id
                try:
                    if watchdog is not None:
                        watchdog()
                    sampled = monotonic_ns()
                    signals = self._backend.signal_access
                    before = signals.versions() if signals else {}
                    access = self._backend.camera_access
                    camera = args.get("camera", "top_cam")
                    version = None
                    if tool_name == "detect_objects_vision" and access is not None:
                        version = access.require(camera)
                    handler = self._handlers.get(tool_name)
                    if handler is not None:
                        with self._activity:
                            if tool_name in self._revoked:
                                raise GuardRejectionError(
                                    "Capability revoked", rule="plugin.revoked"
                                )
                            self._active_handler = tool_name
                        result = handler(args)
                    else:
                        try:
                            result = self._backend.execute(tool_name, args)
                        except GuardRejectionError as exc:
                            if tool_name != "check_reachability":
                                raise
                            result = {
                                "reachable": True,
                                "path_allowed": False,
                                "reason": str(exc),
                                "failure_kind": exc.rule,
                            }
                    if version is not None and access is not None:
                        access.require(camera, version)
                    if tool_name == "get_body_state":
                        result = {
                            **result,
                            **({"cameras": list(access.allowed)} if access is not None else {}),
                            "body_seq": self.action_seq,
                            "sampled_ns": sampled,
                            "clock_domain": CLOCK_DOMAIN,
                            "action_id": action_id,
                        }
                    if tool_name == "check_reachability":
                        allowed, c_reason = self._guard.evaluate_pose(
                            float(args["x"]), float(args["y"]), float(args["z"])
                        )
                        speed = float(args.get("speed_scale", 0.3))
                        speed_margin = self._guard.charter.limits.max_speed_scale - speed
                        if speed_margin < 0:
                            allowed = False
                            c_reason = "Requested speed exceeds charter limit"
                            result["failure_kind"] = "limits.max_speed_scale"
                        path_ok = result.get("path_allowed", True)
                        if (self._guard.charter.forbidden_zones or path_margin_m) and allowed:
                            try:
                                self._guard.check_path(
                                    self._backend.state()["ee_pos_m"],
                                    args,
                                    actor,
                                    margin=path_margin_m,
                                )
                            except GuardRejectionError as exc:
                                path_ok = False
                                result.update(reason=str(exc), failure_kind=exc.rule)
                        kin_ok = bool(result.get("reachable"))
                        result = {
                            **result,
                            "kinematic_reachable": kin_ok,
                            "feasible": kin_ok and allowed and path_ok,
                            "body_seq": self.action_seq,
                            "action_id": action_id,
                            "speed_margin": speed_margin,
                            "prediction": {
                                "nominal_duration_s": result.get("nominal_duration_s")
                                if kin_ok and allowed and path_ok
                                else None,
                                "ik_residual_m": result.get("estimated_error_m"),
                                "tracking_error_bound_m": None,
                            },
                            "charter_allowed": allowed,
                            "reachable": kin_ok and allowed and path_ok,
                            "path_allowed": path_ok,
                            "reason": result.get("reason", "") if allowed else c_reason,
                        }
                    self.ensure_active(token, manual=manual)
                    if handler is None and isinstance(result, dict):
                        grasp = result.get("grasp_state")
                        if (
                            tool_name in ("move_to_pose", "set_gripper")
                            and isinstance(grasp, dict)
                            and grasp.get("contact") == "bilateral"
                        ):
                            tip_only = grasp.get("stability") == "tip_only"
                        pos = result.get("reached_pos_m")
                        if (
                            tool_name == "move_to_pose"
                            and result.get("frame") == "base_link"
                            and isinstance(pos, (list, tuple))
                            and len(pos) == 3
                            and all(type(v) in (int, float) and abs(v) < 1e6 for v in pos)
                        ):
                            reached = (pos[0], pos[1], pos[2])
                        if (
                            tool_name == "set_gripper"
                            and args.get("state") == "close"
                            and type(result.get("sustained_contact")) is bool
                        ):
                            confirmed = result["sustained_contact"]
                    if signals and tool_name in ("get_body_state", "move_to_pose", "set_gripper"):
                        denied = signals.denied(before)
                        if denied:
                            hidden = set(denied)
                            if "end_effector" in denied:
                                hidden.update(("reached_pos_m", "gripper_yaw_rad"))
                            if "gripper" in denied:
                                hidden.update(("grasp_state", "opening_m", "holding_object"))
                            result = {k: v for k, v in result.items() if k not in hidden}
                            result["withheld_signals"] = sorted(denied)
                    return result
                except BaseException:
                    self._backend.estop()
                    raise
                finally:
                    with self._activity:
                        self._active_handler = None
                    self._active_action_id = None
                    self._in_flight_task_id = None
                    self._in_flight_run_id = None
                    self._backend.watchdog = None
                    self._backend.cancel_event = None
                    self._backend.check_segment = None
                    self._backend.check_point = None
        except BaseException as exc:
            rejected = isinstance(exc, GuardRejectionError)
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
                        outcome="rejected" if rejected else ("error" if error else "ok"),
                        reached_pos_m=reached,
                        grasp_confirmed=confirmed,
                        tip_only=tip_only,
                        reason=error,
                        embodiment_id=self._backend.embodiment_id,
                        task_id=current_ids.task_id,
                        run_id=current_ids.run_id,
                        action_id=action_id,
                    )
                )
