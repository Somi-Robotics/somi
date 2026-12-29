"""Per-robot observation grants. UI display preferences are deliberately separate."""

from collections.abc import Iterable
from threading import RLock
from typing import Any

from somi.core.audit import AuditEvent, AuditLogger
from somi.core.errors import ConfigError, GuardRejectionError


class ObservationAccess:
    numeric = False

    def __init__(self, installed: Iterable[str], audit: AuditLogger):
        self.installed = tuple(installed)
        self._allowed = self.installed
        self._audit = audit
        self._lock = RLock()
        self._versions = dict.fromkeys(self.installed, 0)

    @property
    def allowed(self) -> tuple[str, ...]:
        with self._lock:
            return self._allowed

    def select(self, names: Iterable[str], *, actor: str = "operator") -> None:
        requested = set(names)
        if not requested.issubset(self.installed):
            raise ConfigError("Unknown observation. Available: " + ", ".join(self.installed))
        with self._lock:
            selected = tuple(n for n in self.installed if n in requested)
            if selected == self._allowed:
                return
            self._audit.record(
                AuditEvent(
                    event_type="signal_access" if self.numeric else "camera_access",
                    actor=actor,
                    args={"previous": list(self._allowed), "allowed": list(selected)},
                )
            )
            for name in set(self._allowed) ^ requested:
                self._versions[name] += 1
            self._allowed = selected

    def versions(self) -> dict[str, int]:
        with self._lock:
            return {key: self._versions[key] for key in self._allowed}


class SignalAccess(ObservationAccess):
    """Body telemetry only. Control and mandatory fault reports stay available."""

    numeric = True

    def __init__(
        self, audit: AuditLogger, groups: Iterable[str] = ("end_effector", "joints", "gripper")
    ):
        super().__init__(tuple(dict.fromkeys(groups)), audit)

    def filter(self, result: dict[str, Any], before: dict[str, int]) -> dict[str, Any]:
        denied = self.denied(before)
        if not denied:
            return result
        hidden = set(denied)
        if "end_effector" in denied:
            hidden.update(("reached_pos_m", "gripper_yaw_rad", "position_m", "ee_pos_m"))
        if "joints" in denied:
            hidden.update(("joints_rad", "joint_velocities_rad_s"))
        if "gripper" in denied:
            hidden.update(("grasp_state", "opening_m", "holding_object"))
        return {
            **{k: v for k, v in result.items() if k not in hidden},
            "withheld_signals": sorted(denied),
        }

    def denied(self, before: dict[str, int]) -> set[str]:
        now = self.versions()
        return {key for key in self.installed if key not in before or before[key] != now.get(key)}


class CameraAccess(ObservationAccess):
    def require(self, camera: str, version: int | None = None) -> int:
        with self._lock:
            if camera not in self._allowed or (
                version is not None and version != self._versions[camera]
            ):
                raise GuardRejectionError(
                    "Camera unavailable or access changed. Check get_body_state.cameras.",
                    rule="sensor.camera_access",
                    camera=camera,
                )
            return self._versions[camera]
