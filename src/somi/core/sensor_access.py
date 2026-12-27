"""Per-robot RGB-D grants. UI display preferences are deliberately separate."""

from collections.abc import Iterable
from threading import RLock

from somi.core.audit import AuditEvent, AuditLogger
from somi.core.errors import ConfigError, GuardRejectionError


class CameraAccess:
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
            raise ConfigError("Unknown camera. Available: " + ", ".join(self.installed))
        with self._lock:
            selected = tuple(n for n in self.installed if n in requested)
            if selected == self._allowed:
                return
            self._audit.record(
                AuditEvent(
                    event_type="camera_access",
                    actor=actor,
                    args={"previous": list(self._allowed), "allowed": list(selected)},
                )
            )
            for name in set(self._allowed) ^ requested:
                self._versions[name] += 1
            self._allowed = selected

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
