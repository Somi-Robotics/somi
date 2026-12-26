"""Thread-safe zero-dependency in-memory SomiBus implementation."""

from __future__ import annotations

import fnmatch
from threading import RLock
from typing import Any
from uuid import uuid4

from somi.core.bus.base import MessageCallback, ServiceHandler, SomiBus
from somi.core.bus.models import BusMessage, NodeDescriptor, Subscription
from somi.core.errors import PluginError


class InMemoryBus(SomiBus):
    """In-process bus supporting Topic pub/sub, Services, and Node discovery."""

    def __init__(self) -> None:
        self._lock = RLock()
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
        message = BusMessage(
            topic=topic,
            sender_id=sender_id,
            world_id=world_id,
            task_id=task_id,
            run_id=run_id,
            payload=payload,
        )
        with self._lock:
            callbacks = [
                cb
                for pattern, cb in self._subscriptions.values()
                if fnmatch.fnmatchcase(topic, pattern)
            ]
        # Dispatch outside the lock so callbacks can re-entrantly publish/subscribe/unsubscribe.
        for cb in callbacks:
            cb(message)
        return message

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
        _ = timeout_s
        with self._lock:
            handler = self._services.get(service)
        if handler is None:
            raise PluginError(f"unknown service: {service!r}", service=service)
        return handler(request)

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
            removed = self._nodes.pop(robot_id, None)
        if removed is not None:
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
            nodes = list(self._nodes.values())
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
            self._subscriptions.clear()
            self._services.clear()
            self._nodes.clear()
