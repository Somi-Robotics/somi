"""Abstract transport-agnostic Somi communication bus."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from typing import Any

from somi.core.bus.models import BusMessage, NodeDescriptor, Subscription

MessageCallback = Callable[[BusMessage], None]
ServiceHandler = Callable[[dict[str, Any]], dict[str, Any]]


class SomiBus(ABC):
    """Minimal Topic / Service / Discovery contract for robot coordination.

    Concrete backends (``InMemoryBus``, future Zenoh or ROS 2 adapters)
    implement this interface without changing runtime or coordinator logic.
    """

    @abstractmethod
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
        """Publish an event/state message to all matching subscribers."""

    @abstractmethod
    def subscribe(self, topic_pattern: str, callback: MessageCallback) -> Subscription:
        """Subscribe to topics matching a glob pattern (e.g. ``worlds/*/events/*``)."""

    def subscribe_control(self, topic: str, callback: MessageCallback) -> Subscription:
        return self.subscribe(topic, callback)

    @abstractmethod
    def observe_task(self, robot_id: str, current: Callable[[], str | None]) -> None:
        """Optional in-process task source for lease supervision."""

    @abstractmethod
    def clear_pause(self, world_id: str, task_id: str) -> None:
        """Clear retained control events after explicit recovery."""

    def announce_takeover(self, node: NodeDescriptor, task_id: str | None, reason: str) -> None:
        self.update_node(node)
        self.publish(
            f"worlds/{node.world_id}/events/takeover",
            {"robot_id": node.robot_id, "task_id": task_id, "reason": reason},
            sender_id=node.robot_id,
            world_id=node.world_id,
            task_id=task_id,
        )

    @abstractmethod
    def advertise_service(self, service: str, handler: ServiceHandler) -> Subscription:
        """Register a request/reply handler for ``service``."""

    @abstractmethod
    def call_service(
        self, service: str, request: dict[str, Any], *, timeout_s: float = 10.0
    ) -> dict[str, Any]:
        """Invoke a registered service and return its response payload."""

    @abstractmethod
    def register_node(self, descriptor: NodeDescriptor) -> None:
        """Announce a robot node on the bus."""

    @abstractmethod
    def update_node(self, descriptor: NodeDescriptor) -> None:
        """Update an already registered robot node descriptor."""

    @abstractmethod
    def unregister_node(self, robot_id: str) -> None:
        """Remove a robot node from the discovery registry."""

    @abstractmethod
    def get_node(self, robot_id: str) -> NodeDescriptor:
        """Fetch a single node descriptor by ``robot_id``."""

    @abstractmethod
    def discover_nodes(
        self, *, world_id: str | None = None, capability: str | None = None
    ) -> list[NodeDescriptor]:
        """List registered nodes, optionally filtered by world and/or capability."""

    @abstractmethod
    def close(self) -> None:
        """Release bus resources and clear subscriptions/nodes."""
