"""Shared region reservations for robots using a common reference frame."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from threading import RLock

from somi.core.errors import GuardRejectionError, PluginError
from somi.safety.guard.geometry import segment_intersects_box


@dataclass(frozen=True)
class SharedZone:
    """Axis-aligned shared workspace region in a shared reference frame."""

    zone_id: str
    min_xyz: tuple[float, float, float]
    max_xyz: tuple[float, float, float]

    def contains(self, pt_world: Sequence[float]) -> bool:
        return (
            self.min_xyz[0] <= pt_world[0] <= self.max_xyz[0]
            and self.min_xyz[1] <= pt_world[1] <= self.max_xyz[1]
            and self.min_xyz[2] <= pt_world[2] <= self.max_xyz[2]
        )


class SharedZoneCoordinator:
    """Thread-safe mutual exclusion for shared handover regions."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._zones: dict[str, SharedZone] = {}
        self._explicit_owners: dict[str, str | None] = {}
        self._auto_owners: dict[str, str | None] = {}

    def register(
        self,
        zone_id: str,
        min_xyz: tuple[float, float, float],
        max_xyz: tuple[float, float, float],
    ) -> SharedZone:
        zone = SharedZone(zone_id=zone_id, min_xyz=min_xyz, max_xyz=max_xyz)
        with self._lock:
            self._zones[zone_id] = zone
            self._explicit_owners.setdefault(zone_id, None)
            self._auto_owners.setdefault(zone_id, None)
        return zone

    def has_zones(self) -> bool:
        with self._lock:
            return bool(self._zones)

    def _effective_owner_locked(self, zone_id: str) -> str | None:
        return self._explicit_owners.get(zone_id) or self._auto_owners.get(zone_id)

    def owner(self, zone_id: str) -> str | None:
        with self._lock:
            return self._effective_owner_locked(zone_id)

    def acquire(self, zone_id: str, robot_id: str) -> None:
        """Explicitly reserve ``zone_id`` for ``robot_id`` until :meth:`release`."""
        with self._lock:
            if zone_id not in self._zones:
                raise PluginError(f"unknown shared zone: {zone_id!r}", zone_id=zone_id)
            cur = self._effective_owner_locked(zone_id)
            if cur is not None and cur != robot_id:
                raise GuardRejectionError(
                    f"Shared zone {zone_id!r} is occupied/reserved by {cur!r}",
                    rule="coordination.shared_zone_conflict",
                    zone_id=zone_id,
                    held_by=cur,
                )
            self._explicit_owners[zone_id] = robot_id

    def release(self, zone_id: str, robot_id: str) -> bool:
        """Release an explicit reservation held by ``robot_id``."""
        with self._lock:
            if self._explicit_owners.get(zone_id) == robot_id:
                self._explicit_owners[zone_id] = None
                return True
            return False

    def check_world_point(self, robot_id: str, pt_world: Sequence[float]) -> None:
        """Raise ``GuardRejectionError`` if ``pt_world`` enters a peer-owned zone."""
        self.check_world_segment(robot_id, pt_world, pt_world)

    def check_world_segment(
        self,
        robot_id: str,
        a_world: Sequence[float],
        b_world: Sequence[float],
        samples: int = 16,
    ) -> None:
        """Check the full segment. The legacy samples argument is ignored."""
        with self._lock:
            for zone_id, zone in self._zones.items():
                cur = self._effective_owner_locked(zone_id)
                if (
                    cur is not None
                    and cur != robot_id
                    and segment_intersects_box(a_world, b_world, zone.min_xyz, zone.max_xyz)
                ):
                    raise GuardRejectionError(
                        f"Shared zone {zone_id!r} is occupied/reserved by {cur!r}",
                        rule="coordination.shared_zone_conflict",
                        zone_id=zone_id,
                        held_by=cur,
                    )

    def auto_update_from_points(self, robot_id: str, pts_world: Sequence[Sequence[float]]) -> None:
        """Auto-claim unowned zones while occupied by ``robot_id``, release once exited."""
        with self._lock:
            for zone_id, zone in self._zones.items():
                inside = any(zone.contains(pt) for pt in pts_world)
                auto_owner = self._auto_owners.get(zone_id)
                exp_owner = self._explicit_owners.get(zone_id)
                if inside:
                    if auto_owner is None and (exp_owner is None or exp_owner == robot_id):
                        self._auto_owners[zone_id] = robot_id
                elif auto_owner == robot_id:
                    self._auto_owners[zone_id] = None
