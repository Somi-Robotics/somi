"""Hardware Abstraction Layer (HAL) base protocol."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class RobotBackend(ABC):
    """Abstract robot backend (MuJoCo, ROS 2, or real hardware).

    Upper layers never talk to simulators or hardware drivers directly.
    """

    @property
    @abstractmethod
    def embodiment_id(self) -> str:
        """Stable identifier of the robot body."""

    @abstractmethod
    def execute(self, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Execute a validated tool call and return a structured result."""

    @abstractmethod
    def state(self) -> dict[str, Any]:
        """Return current robot state (end-effector pose, gripper, estop)."""

    @abstractmethod
    def estop(self) -> None:
        """Immediately halt motion."""

    def close(self) -> None:  # noqa: B027
        """Release resources (e.g. viewer window)."""
