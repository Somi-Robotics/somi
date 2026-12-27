"""Thread-safe zero-dependency in-memory SomiBus implementation."""

from __future__ import annotations

import fnmatch
import math
from collections.abc import Callable
from concurrent.futures import Future, wait
from contextvars import copy_context
from copy import deepcopy
from threading import TIMEOUT_MAX, Event, RLock, Thread, Timer
from time import monotonic, monotonic_ns
from typing import Any
from uuid import uuid4

from somi.core.bus.base import MessageCallback, ServiceHandler, SomiBus
from somi.core.bus.models import BusMessage, NodeDescriptor, Subscription
from somi.core.errors import GuardRejectionError, PluginError
from somi.core.events.timeline import CLOCK_DOMAIN
from somi.core.scheduler.leases import Leases


class _Receipt(Future[dict[str, Any]]):
    """Compare arrival, not the time a waiter happened to regain the CPU."""

    arrived: float = math.inf


class InMemoryBus(SomiBus):
    """In-process bus supporting Topic pub/sub, Services, and Node discovery."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._sequence = 0
        self.leases = Leases()
        self._pending = 0
        self._cancel: dict[str, Event] = {}
        self._receipts: dict[str, tuple[str, dict[str, Any], _Receipt]] = {}
        self._control: dict[str, tuple[str, MessageCallback]] = {}
        self._heartbeats: dict[str, float] = {}
        self._timers: dict[str, Timer] = {}
        self._tasks: dict[str, Callable[[], str | None]] = {}
        self._retained: dict[tuple[str, str, str], BusMessage] = {}
        self._progress: dict[str, dict[str, Any]] = {}
        self._states: dict[str, dict[str, Any]] = {}
        self._subscriptions: dict[str, tuple[str, MessageCallback]] = {}
        self._services: dict[str, ServiceHandler] = {}
        self._nodes: dict[str, NodeDescriptor] = {}

    def publish(
        self,
        topic: str,
        payload: dict[str, Any],
        *,
        sender_id: str,
        world_id: str = "local",
        task_id: str | None = None,
        run_id: str | None = None,
    ) -> BusMessage:
        with self._lock:
            self._sequence += 1
            seq, stamp = self._sequence, monotonic_ns()
        message = BusMessage(
            sequence=seq,
            sampled_ns=stamp,
            clock_domain=CLOCK_DOMAIN,
            topic=topic,
            sender_id=sender_id,
            world_id=world_id,
            task_id=task_id,
            run_id=run_id,
            payload=payload,
        )
        with self._lock:
            if task_id and topic in (
                f"worlds/{world_id}/events/takeover",
                f"worlds/{world_id}/events/heartbeat_lost",
            ):
                self._retained[topic, task_id, sender_id] = message
            control = [cb for name, cb in self._control.values() if name == topic]
            callbacks = [
                cb
                for pattern, cb in self._subscriptions.values()
                if fnmatch.fnmatchcase(topic, pattern)
            ]
        # Dispatch outside the lock so callbacks can re-entrantly publish/subscribe/unsubscribe.
        errors = []
        for cb in control:
            try:
                cb(message)
            except Exception as exc:
                errors.append(exc)
        if errors:
            raise PluginError("Peer pause failed") from errors[0]
        for cb in callbacks:
            cb(message)
        return message

    def subscribe_control(self, topic: str, callback: MessageCallback) -> Subscription:
        key = uuid4().hex
        with self._lock:
            self._control[key] = (topic, callback)

        def remove() -> None:
            with self._lock:
                self._control.pop(key, None)

        try:
            with self._lock:
                replay = [m for m in self._retained.values() if m.topic == topic]
            for message in replay:
                callback(message)
        except BaseException:
            remove()
            raise
        return Subscription(remove)

    def announce_takeover(self, node: NodeDescriptor, task_id: str | None, reason: str) -> None:
        # Latch control state before any ordinary discovery or telemetry subscriber runs.
        with self._lock:
            if self.get_node(node.robot_id).generation != node.generation:
                raise PluginError("Stale takeover")
            self._nodes[node.robot_id] = node
            self._states.pop(node.robot_id, None)
        self.publish(
            f"worlds/{node.world_id}/events/takeover",
            {"robot_id": node.robot_id, "task_id": task_id, "reason": reason},
            sender_id=node.robot_id,
            world_id=node.world_id,
            task_id=task_id,
        )

    def observe_task(self, robot_id: str, current: Callable[[], str | None]) -> None:
        with self._lock:
            self._tasks[robot_id] = current

    def clear_pause(self, world_id: str, task_id: str) -> None:
        with self._lock:
            matches = [
                k
                for k, m in self._retained.items()
                if m.world_id == world_id and m.task_id == task_id
            ]
            for key in matches:
                source = self._nodes.get(key[2])
                if source is None or source.world_id != world_id or not self._live(source.robot_id):
                    raise GuardRejectionError("Peer heartbeat missing", rule="bus.peer_offline")
                if source.human_active:
                    raise GuardRejectionError(
                        "Peer still in takeover", rule="bus.peer_human_active"
                    )
            for key in matches:
                del self._retained[key]

    def _expire(self, robot_id: str, generation: str, deadline: float) -> None:
        with self._lock:
            node = self._nodes.get(robot_id)
            if (
                not node
                or node.generation != generation
                or self._heartbeats.get(robot_id) != deadline
                or robot_id not in self._timers
            ):
                return
            self._timers.pop(robot_id).cancel()
            self._states.pop(robot_id, None)
            task = self._tasks[robot_id]() if robot_id in self._tasks else node.active_task_id
        self.publish(
            f"worlds/{node.world_id}/events/heartbeat_lost",
            {"robot_id": robot_id, "task_id": task},
            sender_id=robot_id,
            world_id=node.world_id,
            task_id=task,
        )

    def heartbeat(self, robot_id: str, generation: str, ttl_s: float) -> None:
        """Opt in to a renewable lease. Renewal alone never resumes a task."""
        if not math.isfinite(ttl_s) or not 0 < ttl_s <= TIMEOUT_MAX:
            raise ValueError("Invalid heartbeat")
        while True:
            with self._lock:
                if self.get_node(robot_id).generation != generation:
                    raise PluginError("Stale heartbeat")
                previous = self._timers.get(robot_id)
                if previous is None or self._live(robot_id):
                    if previous:
                        previous.cancel()
                    deadline = monotonic() + ttl_s
                    timer = Timer(ttl_s, self._expire, (robot_id, generation, deadline))
                    timer.daemon = True
                    self._heartbeats[robot_id] = deadline
                    self._timers[robot_id] = timer
                    timer.start()
                    return
                expired = self._heartbeats[robot_id]
            self._expire(robot_id, generation, expired)

    def _live(self, robot_id: str) -> bool:
        return monotonic() < self._heartbeats.get(robot_id, math.inf)

    def last_state(self, robot_id: str, *, max_age_ns: int) -> dict[str, Any] | None:
        with self._lock:
            state = self._states.get(robot_id)
            if (
                state
                and self._live(robot_id)
                and 0 <= monotonic_ns() - state["sampled_ns"] < max_age_ns
            ):
                return deepcopy(state)
            return None

    def subscribe(self, topic_pattern: str, callback: MessageCallback) -> Subscription:
        sub_id = uuid4().hex
        with self._lock:
            self._subscriptions[sub_id] = (topic_pattern, callback)

        def _unsub() -> None:
            with self._lock:
                self._subscriptions.pop(sub_id, None)

        return Subscription(_unsub)

    def advertise_service(self, service: str, handler: ServiceHandler) -> Subscription:
        with self._lock:
            if service in self._services:
                raise PluginError(f"service already advertised: {service!r}", service=service)
            self._services[service] = handler

        def _unsub() -> None:
            with self._lock:
                self._services.pop(service, None)

        return Subscription(_unsub)

    def call_service(
        self, service: str, request: dict[str, Any], *, timeout_s: float = 10.0
    ) -> dict[str, Any]:
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("Invalid service timeout")
        deadline = monotonic() + timeout_s
        packet = deepcopy(request)
        robot_call = service.startswith("robots/") and service.endswith("/call")
        key = packet.get("action_id") if robot_call else None
        retain = key is not None
        key = key or uuid4().hex
        if robot_call:
            packet["action_id"] = key
        with self._lock:
            previous = self._receipts.get(key)
            if previous:
                name, original, future = previous
                if name != service or original != packet:
                    raise PluginError("Action identity conflict", action_id=key)
            else:
                stoppable = robot_call and packet.get("tool") not in ("stop_motion", "estop")
                if robot_call and packet.get("tool") != "get_body_state":
                    self._states.pop(service.split("/")[1], None)
                if stoppable and not self._live(service.split("/")[1]):
                    raise PluginError("Node heartbeat expired")
                handler = self._services.get(service)
                if handler is None:
                    raise PluginError(f"unknown service: {service!r}", service=service)
                if (not robot_call or stoppable) and (
                    self._pending >= 64 or len(self._receipts) >= 8192
                ):
                    raise PluginError("Bus capacity exceeded")
                future = _Receipt()
                self._receipts[key] = service, packet, future
                self._pending += 1
                context = copy_context()
                cancelled = Event()
                if stoppable:
                    self._cancel[key] = cancelled
                    self._progress[key] = {
                        "phase": "queued",
                        "checks": 0,
                        "updated_ns": monotonic_ns(),
                    }

                def watchdog() -> None:
                    robot = service.split("/")[1]
                    with self._lock:
                        node = self._nodes.get(robot)
                        progress = self._progress[key]
                        progress.update(
                            phase="executing",
                            checks=progress["checks"] + 1,
                            updated_ns=monotonic_ns(),
                        )
                        stale = node is None or node.generation != packet.get(
                            "generation", node.generation
                        )
                    if stale or cancelled.is_set() or not self._live(robot):
                        raise PluginError("Action cancelled or heartbeat lost", action_id=key)

                def invoke() -> None:
                    try:
                        data = deepcopy(packet)
                        if robot_call:
                            data["_deadline"] = deadline
                            if stoppable:
                                data["_watchdog"] = watchdog
                        response = context.run(handler, data)
                        if (
                            robot_call
                            and data.get("tool") == "get_body_state"
                            and response.get("ok")
                        ):
                            robot_id = service.split("/")[1]
                            state = response["result"]
                            with self._lock:
                                node = self._nodes.get(robot_id)
                                old = self._states.get(robot_id)
                                if (
                                    node
                                    and node.generation == data.get("generation")
                                    and (not old or old["body_seq"] < state["body_seq"])
                                ):
                                    self._states[robot_id] = deepcopy(state)
                        future.arrived = monotonic()
                        future.set_result(response)
                    except BaseException as exc:
                        future.arrived = monotonic()
                        future.set_exception(exc)
                    finally:
                        with self._lock:
                            self._pending -= 1
                            self._cancel.pop(key, None)
                            self._progress.pop(key, None)

                try:
                    Thread(target=invoke, daemon=True).start()
                except BaseException:
                    self._pending -= 1
                    self._cancel.pop(key, None)
                    self._progress.pop(key, None)
                    del self._receipts[key]
                    raise
        if (
            not wait([future], timeout=max(0, deadline - monotonic())).done
            or future.arrived >= deadline
        ):
            raise PluginError("Service timed out, outcome unknown", action_id=key, service=service)
        if not retain:
            with self._lock:
                self._receipts.pop(key, None)
        return deepcopy(future.result())

    def cancel_action(self, action_id: str) -> bool:
        """Signal this action only. Inspect the receipt to learn the outcome."""
        with self._lock:
            signal = self._cancel.get(action_id)
            if signal is None:
                return False
            signal.set()
            return True

    def action_status(self, action_id: str) -> dict[str, Any]:
        with self._lock:
            entry = self._receipts.get(action_id)
            progress = dict(self._progress.get(action_id, {}))
        if not entry:
            return {"status": "unknown"}
        future = entry[2]
        if not future.done():
            return {"status": "pending", **progress}
        if future.exception():
            return {"status": "error"}
        return {"status": "received", "response": deepcopy(future.result())}

    def register_node(self, descriptor: NodeDescriptor) -> None:
        with self._lock:
            if descriptor.robot_id in self._nodes:
                raise PluginError(
                    f"node already registered: {descriptor.robot_id!r}",
                    robot_id=descriptor.robot_id,
                )
            self._nodes[descriptor.robot_id] = descriptor
        try:
            self.publish(
                "discovery/joined",
                {"robot_id": descriptor.robot_id, "embodiment_id": descriptor.embodiment_id},
                sender_id=descriptor.robot_id,
                world_id=descriptor.world_id,
            )
        except BaseException:
            with self._lock:
                if self._nodes.get(descriptor.robot_id) is descriptor:
                    del self._nodes[descriptor.robot_id]
            raise

    def update_node(self, descriptor: NodeDescriptor) -> None:
        with self._lock:
            if descriptor.robot_id not in self._nodes:
                raise PluginError(
                    f"unknown node: {descriptor.robot_id!r}",
                    robot_id=descriptor.robot_id,
                )
            self._nodes[descriptor.robot_id] = descriptor
        self.publish(
            "discovery/updated",
            {
                "robot_id": descriptor.robot_id,
                "human_active": descriptor.human_active,
                "active_task_id": descriptor.active_task_id,
            },
            sender_id=descriptor.robot_id,
            world_id=descriptor.world_id,
        )

    def unregister_node(self, robot_id: str) -> None:
        with self._lock:
            timer = self._timers.pop(robot_id, None)
            if timer:
                timer.cancel()
            current = self._tasks.pop(robot_id, None)
            task = current() if current and timer else None
            self._heartbeats.pop(robot_id, None)
            self._states.pop(robot_id, None)
            removed = self._nodes.pop(robot_id, None)
        if removed is not None:
            if task:
                self.publish(
                    f"worlds/{removed.world_id}/events/heartbeat_lost",
                    {"robot_id": robot_id, "task_id": task},
                    sender_id=robot_id,
                    world_id=removed.world_id,
                    task_id=task,
                )
            self.publish(
                "discovery/left",
                {"robot_id": robot_id},
                sender_id=robot_id,
                world_id=removed.world_id,
            )

    def get_node(self, robot_id: str) -> NodeDescriptor:
        with self._lock:
            node = self._nodes.get(robot_id)
        if node is None:
            raise PluginError(f"unknown node: {robot_id!r}", robot_id=robot_id)
        return node

    def discover_nodes(
        self, *, world_id: str | None = None, capability: str | None = None
    ) -> list[NodeDescriptor]:
        with self._lock:
            nodes = [n for n in self._nodes.values() if self._live(n.robot_id) or n.human_active]
        result: list[NodeDescriptor] = []
        for node in nodes:
            if world_id is not None and node.world_id != world_id:
                continue
            if capability is not None:
                tool_caps = {t.capability for t in node.tools if t.capability}
                if capability not in node.capabilities and capability not in tool_caps:
                    continue
            result.append(node)
        return result

    def close(self) -> None:
        with self._lock:
            for signal in self._cancel.values():
                signal.set()
            self._control.clear()
            self._states.clear()
            for timer in self._timers.values():
                timer.cancel()
            self._timers.clear()
            self._tasks.clear()
            self._retained.clear()
            self._heartbeats.clear()
            self._subscriptions.clear()
            self._services.clear()
            self._nodes.clear()
