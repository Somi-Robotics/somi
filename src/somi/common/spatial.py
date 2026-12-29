"""Explicit transforms between two locally identified frames. No implicit map."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np

from somi.contracts.observation import XYZ, Observation
from somi.contracts.spatial import Displacement, Point
from somi.core.events.timeline import CLOCK_DOMAIN

Matrix = tuple[XYZ, XYZ, XYZ]
Array = np.ndarray[Any, Any]


def _xyz(p: Array) -> XYZ:
    return float(p[0]), float(p[1]), float(p[2])


def _matrix(r: Array) -> Matrix:
    return _xyz(r[0]), _xyz(r[1]), _xyz(r[2])


@dataclass(frozen=True)
class Transform:
    """T_target_from_source with active rotations on column vectors."""

    source: str
    target: str
    translation: XYZ
    rotation: Matrix

    def __post_init__(self) -> None:
        r = np.asarray(self.rotation, dtype=float)
        t = np.asarray(self.translation, dtype=float)
        if (
            not self.source.strip()
            or not self.target.strip()
            or t.shape != (3,)
            or not np.isfinite(t).all()
            or r.shape != (3, 3)
            or not np.isfinite(r).all()
            or not np.allclose(r.T @ r, np.eye(3), atol=1e-7, rtol=0)
            or np.linalg.det(r) < 0
        ):
            raise ValueError("Invalid rigid transform")
        object.__setattr__(self, "translation", _xyz(t))
        object.__setattr__(self, "rotation", _matrix(r))

    @classmethod
    def from_rpy(cls, source: str, target: str, translation: XYZ, rpy: XYZ) -> Transform:
        """Fixed XYZ axes, radians. R = Rz(yaw) Ry(pitch) Rx(roll)."""
        r, p, y = rpy
        sr, sp, sy = map(math.sin, (r, p, y))
        cr, cp, cy = map(math.cos, (r, p, y))
        return cls(
            source,
            target,
            translation,
            (
                (cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr),
                (sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr),
                (-sp, cp * sr, cp * cr),
            ),
        )

    def inverse(self) -> Transform:
        r = np.asarray(self.rotation).T
        return Transform(self.target, self.source, _xyz(-r @ self.translation), _matrix(r))

    def then(self, other: Transform) -> Transform:
        if self.target != other.source:
            raise ValueError("Disconnected frames")
        r = np.asarray(other.rotation)
        return Transform(
            self.source,
            other.target,
            _xyz(r @ self.translation + other.translation),
            _matrix(r @ self.rotation),
        )

    def point(self, p: Point) -> Point:
        if not isinstance(p, Point) or p.frame != self.source:
            raise ValueError("Point frame mismatch")
        return Point(
            frame=self.target, xyz=_xyz(np.asarray(self.rotation) @ p.xyz + self.translation)
        )

    def vector(self, v: Displacement) -> Displacement:
        if not isinstance(v, Displacement) or v.axes != self.source:
            raise ValueError("Displacement axes mismatch")
        return Displacement(axes=self.target, delta=_xyz(np.asarray(self.rotation) @ v.delta))


@dataclass(frozen=True)
class Platform:
    """An oriented physical landmark detected in a single local base frame."""

    reading: Observation
    revision: str
    heading_error_rad: float

    def _validate(self, now: int) -> None:
        o = self.reading
        if (
            not self.revision
            or o.domain != CLOCK_DOMAIN
            or o.error_m is None
            or not o.sampled_ns <= now < o.sampled_ns + o.ttl_ns - o.clock_error_ns
            or not o.observation_id
            or o.frame != o.observer + "/base_link"
            or not 0 <= self.heading_error_rad <= math.pi
        ):
            raise ValueError("Unusable anchor")

    def _pose(self, now: int) -> Transform:
        self._validate(now)
        o = self.reading
        if o.yaw_rad is None:
            raise ValueError("Unknown landmark orientation")
        return Transform.from_rpy(o.subject, o.frame, o.point, (0.0, 0.0, o.yaw_rad))

    def align(self, other: Platform, now: int) -> Transform:
        a, b = self.reading, other.reading
        if (
            self.revision != other.revision
            or a.subject != b.subject
            or a.world != b.world
            or a.run_id != b.run_id
            or a.task_id != b.task_id
            or a.tick != b.tick
            or a.observer == b.observer
            or not a.run_id
            or not a.task_id
        ):
            raise ValueError("Different platform snapshots")
        return self._pose(now).inverse().then(other._pose(now))

    def target(
        self,
        offset: Displacement,
        *,
        now: int,
        clearance_m: float,
        confidence: Literal["observed_now", "remembered_recent", "inferred", "unknown"],
        intent: Literal["contact", "approach", "inspect"],
    ) -> tuple[Point, float]:
        """Resolve a target around the measured origin using independently chosen axes."""
        allowed = {
            "observed_now": {"contact", "approach", "inspect"},
            "remembered_recent": {"approach", "inspect"},
            "inferred": {"inspect"},
        }
        if intent not in allowed.get(confidence, set()):
            raise ValueError("Reobservation required")
        self._validate(now)
        o = self.reading
        if o.error_m is None:
            raise ValueError("Unknown origin uncertainty")
        error = o.error_m
        if offset.axes == o.subject:
            point = self._pose(now).point(Point(frame=offset.axes, xyz=offset.delta))
            error += 2 * math.hypot(*offset.delta[:2]) * math.sin(self.heading_error_rad / 2)
        elif offset.axes == o.frame:
            point = Point(frame=o.frame, xyz=_xyz(np.asarray(o.point) + offset.delta))
        else:
            raise ValueError("Unknown axes")
        if not math.isfinite(clearance_m) or error >= clearance_m:
            raise ValueError("Insufficient clearance")
        return point, error
