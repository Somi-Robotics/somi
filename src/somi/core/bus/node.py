"""Bus adapter attaching a single SomiRuntime to a SomiBus."""

from __future__ import annotations

from dataclasses import asdict
from threading import RLock, Thread
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from somi.contracts.control import Priority
from somi.core.audit.logger import AuditEvent
from somi.core.bus.base import SomiBus
from somi.core.bus.models import BusMessage, NodeDescriptor
from somi.core.errors import ConfigError, GuardRejectionError, SomiError
from somi.core.runtime.lifecycle import startup

if TYPE_CHECKING:
    from somi.core.runtime.assembly import SomiRuntime


class SomiNode:
    """Exposes a :class:`SomiRuntime` on a :class:`SomiBus` while keeping local safety intact.

    Every incoming remote tool call goes through the robot's own
    ``IdentityScope -> Arbiter.dispatch -> Guard -> AuditLogger`` pipeline.
    """

    def __init__(self, runtime: SomiRuntime, bus: SomiBus) -> None:
        robot_id = runtime.identity.robot.robot_id
        if "__" in robot_id:
            raise ConfigError(
                f"robot_id must not contain '__': {robot_id!r}",
                robot_id=robot_id,
            )
        self._generation = uuid4().hex
        self._runtime = runtime
        self._bus = bus
        self._robot_id = robot_id
        self._world_id = runtime.identity.robot.world_id
        self._lock = RLock()

        self._paused_tasks: set[str] = set()
        self._closed = False

        with startup() as cleanup:
            self._bus.register_node(self.descriptor())
            cleanup.callback(self._bus.unregister_node, robot_id)
            for operation, handler in (
                ("call", self._handle_call),
                ("state", self._handle_state),
                ("pause_task", self._handle_pause),
                ("resume_task", self._handle_resume),
                ("finish_task", self._handle_finish),
            ):
                service = self._bus.advertise_service(f"robots/{robot_id}/{operation}", handler)
                cleanup.callback(service.unsubscribe)
            self._bus.observe_task(robot_id, lambda: runtime.arbiter.active_task_id)
            loss = self._bus.subscribe_control(
                f"worlds/{self._world_id}/events/heartbeat_lost", self._on_loss
            )
            cleanup.callback(loss.unsubscribe)
            sub = self._bus.subscribe_control(
                f"worlds/{self._world_id}/events/takeover", self._on_peer_takeover
            )
            cleanup.callback(sub.unsubscribe)
            runtime.arbiter.add_takeover_listener(self._on_local_takeover)
            cleanup.callback(runtime.arbiter.remove_takeover_listener, self._on_local_takeover)
            runtime.arbiter.add_release_listener(self._on_local_release)
            cleanup.callback(runtime.arbiter.remove_release_listener, self._on_local_release)
            self._events = runtime.events.subscribe()
            self.event_errors = 0
            cleanup.callback(self._events.close)
            self._publisher = Thread(
                target=self._forward_events, daemon=True, name=f"somi-events-{robot_id}"
            )
            self._publisher.start()
            self._cleanup = cleanup

    def _forward_events(self) -> None:
        # Never forward into the retained control topics or call observers under an arbiter lock.
        while self._events.wait():
            for event in self._events.poll():
                if self._closed:
                    return
                if event.robot_id != self._robot_id or event.world_id != self._world_id:
                    continue
                try:
                    self._bus.publish(
                        f"worlds/{self._world_id}/robots/{self._robot_id}/events",
                        dict(
                            event=asdict(event),
                            generation=self._generation,
                            dropped=self._events.dropped,
                            errors=self.event_errors,
                        ),
                        sender_id=self._robot_id,
                        world_id=self._world_id,
                        task_id=event.task_id,
                        run_id=event.run_id,
                    )
                except Exception:
                    self.event_errors += 1

    @property
    def robot_id(self) -> str:
        return self._robot_id

    @property
    def world_id(self) -> str:
        return self._world_id

    def refresh(self) -> None:
        if not self._closed:
            self._bus.update_node(self.descriptor())

    def descriptor(self) -> NodeDescriptor:
        rt = self._runtime
        tools = rt.registry.list_tools()
        return NodeDescriptor(
            generation=self._generation,
            robot_id=self._robot_id,
            world_id=self._world_id,
            embodiment_id=rt.backend.embodiment_id,
            mount_pose=rt.identity.robot.mount_pose,
            tools=tools,
            capabilities=sorted({tool.capability for tool in tools if tool.capability}),
            human_active=rt.arbiter.human_active,
            active_task_id=rt.arbiter.active_task_id,
        )

    @property
    def paused_task_ids(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._paused_tasks))

    def _record_paused_task(self, task_id: str) -> None:
        with self._lock:
            self._paused_tasks.add(task_id)

    def _is_task_paused(self, task_id: str | None) -> bool:
        if task_id is None:
            return False
        with self._lock:
            return task_id in self._paused_tasks

    def resume_task(self, task_id: str) -> bool:
        """Explicitly clear a paused task latch once no peer remains in human takeover mode."""
        if not task_id:
            return False
        for peer in self._bus.discover_nodes(world_id=self._world_id):
            if peer.human_active:
                raise GuardRejectionError(
                    f"Cannot resume task {task_id!r} while {peer.robot_id!r} is in human takeover",
                    rule="bus.peer_human_active",
                )
        self._bus.clear_pause(self._world_id, task_id)
        with self._lock:
            if task_id not in self._paused_tasks:
                return False
            self._paused_tasks.discard(task_id)
            return True

    def _on_local_takeover(self, interrupted_task_id: str | None, reason: str) -> None:
        if self._closed:
            return
        self._bus.announce_takeover(self.descriptor(), interrupted_task_id, reason)

    def _on_local_release(self) -> None:
        if self._closed:
            return
        self._bus.update_node(self.descriptor())

    def _on_loss(self, message: BusMessage) -> None:
        if not self._closed and message.world_id == self.world_id and message.task_id:
            self._record_paused_task(message.task_id)
            self._runtime.arbiter.pause_task(
                message.task_id, reason=f"heartbeat lost on {message.sender_id}"
            )

    def _on_peer_takeover(self, message: BusMessage) -> None:
        if self._closed or message.sender_id == self._robot_id:
            return
        if message.world_id != self._world_id:
            return
        if not self._runtime.guard.charter.coordination.peer_pause_on_takeover:
            return
        task_id = message.payload.get("task_id") or message.task_id
        if not isinstance(task_id, str) or not task_id:
            return
        self._record_paused_task(task_id)
        self._runtime.arbiter.pause_task(
            task_id,
            reason=f"peer takeover on {message.sender_id}",
        )

    def _handle_call(self, request: dict[str, Any]) -> dict[str, Any]:
        if self._closed or request.get("generation", self._generation) != self._generation:
            raise GuardRejectionError("Expired node", rule="bus.stale_node")
        tool = str(request["tool"])
        args = dict(request.get("args", {}))
        actor = str(request.get("actor", request.get("caller_id", "coordinator")))
        priority = Priority(int(request.get("priority", Priority.BRAIN)))
        task_id_raw = request.get("task_id")
        task_id = str(task_id_raw) if task_id_raw is not None else None

        rt = self._runtime
        try:
            # Capture before checking the binding so a takeover invalidates queued calls.
            token = rt.arbiter.token
            run_id = request.get("bound_run_id")
            run = rt.identity.new_run(task_id)
            if run_id is not None:
                if not rt.arbiter.is_bound(run.task_id, run_id):
                    raise GuardRejectionError("Expired session action", rule="bus.stale_session")
                run = run.model_copy(update={"run_id": run_id})
            with rt.identity.run(ids=run) as ids:
                if tool not in ("stop_motion", "estop") and self._is_task_paused(task_id):
                    reason = f"Task {task_id!r} paused by coordination policy"
                    rt.audit.record(
                        AuditEvent(
                            event_type="guard_reject",
                            actor=actor,
                            tool=tool,
                            args=args,
                            outcome="rejected",
                            reason=reason,
                            rule="bus.peer_takeover",
                            embodiment_id=rt.backend.embodiment_id,
                            task_id=ids.task_id,
                            run_id=ids.run_id,
                        )
                    )
                    raise GuardRejectionError(
                        reason,
                        rule="bus.peer_takeover",
                        tool=tool,
                    )
                result = rt.arbiter.dispatch(
                    tool,
                    args,
                    actor=actor,
                    priority=priority,
                    token=token,
                    action_id=request.get("action_id"),
                    expected_seq=request.get("expected_seq"),
                    deadline=request.get("_deadline"),
                    watchdog=request.get("_watchdog"),
                    path_margin_m=request.get("path_margin_m", 0.0),
                )
                resp: dict[str, Any] = {
                    "ok": True,
                    "result": result,
                    "ids": ids.model_dump(),
                }
        except SomiError as exc:
            resp = {
                "ok": False,
                "error": exc.to_dict(),
                "code": exc.code,
                "rule": getattr(exc, "rule", None),
            }

        self._bus.publish(
            f"worlds/{self._world_id}/robots/{self._robot_id}/tool_call",
            {
                "action_id": request.get("action_id"),
                "tool": tool,
                "actor": actor,
                "ok": resp["ok"],
                "code": resp.get("code"),
            },
            sender_id=self._robot_id,
            world_id=self._world_id,
            task_id=task_id,
        )
        return resp

    def _handle_state(self, _request: dict[str, Any]) -> dict[str, Any]:
        rt = self._runtime
        state = rt.arbiter.dispatch("get_body_state", {}, actor="bus")
        return {
            **state,
            "human_active": rt.arbiter.human_active,
            "active_task_id": rt.arbiter.active_task_id,
            "paused_task_ids": self.paused_task_ids,
        }

    def _handle_pause(self, request: dict[str, Any]) -> dict[str, Any]:
        task_id = str(request.get("task_id", ""))
        reason = str(request.get("reason", "peer takeover"))
        if not task_id:
            return {"paused": False, "reason": "missing task_id"}
        self._record_paused_task(task_id)
        paused = self._runtime.arbiter.pause_task(task_id, reason=reason)
        return {"paused": paused, "task_id": task_id}

    def _handle_resume(self, request: dict[str, Any]) -> dict[str, Any]:
        task_id = str(request.get("task_id", ""))
        if not task_id:
            return {"ok": False, "resumed": False, "reason": "missing task_id"}
        try:
            resumed = self.resume_task(task_id)
            return {"ok": True, "resumed": resumed, "task_id": task_id}
        except SomiError as exc:
            return {
                "ok": False,
                "resumed": False,
                "error": exc.to_dict(),
                "code": exc.code,
                "rule": getattr(exc, "rule", None),
            }

    def _handle_finish(self, request: dict[str, Any]) -> dict[str, Any]:
        task_id_raw = request.get("task_id")
        task_id = str(task_id_raw) if task_id_raw else None
        self._runtime.arbiter.unbind_task(task_id)
        return {"ok": True, "task_id": task_id}

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._cleanup.close()
