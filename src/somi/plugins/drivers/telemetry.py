"""Read-only commissioning. No physical stop or actuator channel."""

from threading import Lock
from time import monotonic_ns
from typing import Any

from somi.contracts.driver import RobotBackend
from somi.contracts.hardware import HardwareReader, HardwareSample
from somi.core.errors import PluginError


class TelemetryBackend(RobotBackend):
    commissioning = True

    def __init__(
        self,
        reader: HardwareReader,
        *,
        robot_id: str,
        embodiment_id: str,
        session_id: str,
        joint_count: int,
        max_age_ns: int = 100_000_000,
    ):
        if (
            not all((robot_id, embodiment_id, session_id))
            or joint_count < 1
            or not 0 < max_age_ns <= 1_000_000_000
        ):
            raise ValueError("Invalid telemetry binding")
        self.reader = reader
        self.robot_id = robot_id
        self._body = embodiment_id
        self.session_id = session_id
        self.joint_count = joint_count
        self._age = max_age_ns
        self._seq = self._stamp = -1
        self._lock = Lock()
        self._latched = False
        self._closed = False

    @property
    def embodiment_id(self) -> str:
        return self._body

    def execute(self, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool_name != "get_body_state" or args:
            raise PluginError("Telemetry only")
        return self.state()

    def state(self) -> dict[str, Any]:
        with self._lock:
            if self._closed or self._latched:
                raise PluginError("Telemetry stopped, reopen after inspection")
            try:
                s = HardwareSample.model_validate(self.reader.read())
                if (s.robot_id, s.embodiment_id, s.session_id, len(s.joints_rad)) != (
                    self.robot_id,
                    self._body,
                    self.session_id,
                    self.joint_count,
                ):
                    raise PluginError("Telemetry binding mismatch")
                if (
                    s.seq <= self._seq
                    or s.received_ns < self._stamp
                    or not 0 <= monotonic_ns() - s.received_ns <= self._age
                ):
                    raise PluginError("Stale or unordered telemetry")
                if s.estop or not s.interlock or not s.watchdog_ok or s.drives_enabled:
                    raise PluginError(
                        "Commissioning requires healthy interlocks and disabled drives"
                    )
                self._seq, self._stamp = s.seq, s.received_ns
                return dict(
                    **s.model_dump(mode="json"),
                    read_only=True,
                    end_effector={"position_m": list(s.position_m)},
                )
            except Exception as exc:
                self._latched = True
                if isinstance(exc, PluginError):
                    raise
                raise PluginError("Telemetry unavailable") from exc

    def estop(self) -> None:
        with self._lock:
            self._latched = True

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._closed = True
                self.reader.close()
