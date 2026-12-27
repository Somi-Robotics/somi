"""Static station transforms for planar mounting, independent of the simulation engine."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

FloatArray = np.ndarray[Any, np.dtype[np.float64]]


def _wrap_angle(rad: float) -> float:
    return math.atan2(math.sin(rad), math.cos(rad))


def _rot_z(yaw_rad: float) -> FloatArray:
    c = math.cos(yaw_rad)
    s = math.sin(yaw_rad)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)


@dataclass(frozen=True)
class StationPose:
    """Rigid transform T_{world <- local} for a robot's local ``base_link`` station frame."""

    origin_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0)
    yaw_rad: float = 0.0

    def local_to_world_pos(self, pos_local: Sequence[float] | FloatArray) -> FloatArray:
        p = np.asarray(pos_local, dtype=np.float64)
        t = np.asarray(self.origin_xyz, dtype=np.float64)
        return np.asarray(_rot_z(self.yaw_rad) @ p + t, dtype=np.float64)

    def world_to_local_pos(self, pos_world: Sequence[float] | FloatArray) -> FloatArray:
        p = np.asarray(pos_world, dtype=np.float64)
        t = np.asarray(self.origin_xyz, dtype=np.float64)
        return np.asarray(_rot_z(-self.yaw_rad) @ (p - t), dtype=np.float64)

    def local_to_world_yaw(self, yaw_local: float) -> float:
        return _wrap_angle(yaw_local + self.yaw_rad)

    def world_to_local_yaw(self, yaw_world: float) -> float:
        return _wrap_angle(yaw_world - self.yaw_rad)

    def world_to_local_mat(self, mat_world_3x3: FloatArray) -> FloatArray:
        return np.asarray(_rot_z(-self.yaw_rad) @ np.asarray(mat_world_3x3, dtype=np.float64))
