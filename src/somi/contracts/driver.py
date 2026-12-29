"""Hardware Abstraction Layer (HAL) base protocol."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable
from threading import Event
from typing import TYPE_CHECKING, Any

from somi.contracts.view import Signal, ViewSource
from somi.core.identity import IdentityScope

if TYPE_CHECKING:
    from somi.core.access.sensor_access import CameraAccess, SignalAccess


class RobotBackend(ABC):
    """Abstract robot backend (MuJoCo, ROS 2, or real hardware).

    Upper layers never talk to simulators or hardware drivers directly.
    """

    identity: IdentityScope
    signal_access: SignalAccess | None = None
    camera_access: CameraAccess | None = None

    check_segment: Callable[[list[float], list[float]], None] | None = None
    check_point: Callable[[list[float]], None] | None = None
    watchdog: Callable[[], None] | None = None
    cancel_event: Event | None = None

    def view_source(self) -> ViewSource | None:
        return None

    def display_signals(self) -> tuple[Signal, ...]:
        return ()

    def display_state(self) -> dict[str, Any]:
        """Nonblocking operator snapshot. Never execute tools or advance the device."""
        return {}

    def check_cancelled(self) -> None:
        if self.watchdog is not None:
            self.watchdog()
        if self.cancel_event is not None and self.cancel_event.is_set():
            from somi.core.errors import PluginError

            raise PluginError("Motion cancelled")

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
