"""Bounded visual state history. Never restores or advances the control world."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import mujoco
import numpy as np


@dataclass(frozen=True)
class Snapshot:
    tick: int
    at: int
    seconds: float
    positions: bytes
    velocities: bytes
    signals: dict[str, Any]

    def project(self, target: mujoco.MjData) -> None:
        target.qpos[:] = np.frombuffer(self.positions, dtype=np.float64)
        target.qvel[:] = np.frombuffer(self.velocities, dtype=np.float64)
        target.time = self.seconds


class Timeline:
    """Owned by a single physics clock. Access under its world lock."""

    def __init__(self, stride: int, sample: Callable[[], dict[str, Any]], capacity: int = 2400):
        if stride < 1 or capacity < 2:
            raise ValueError
        self.stride = stride
        self.sample = sample
        self.capacity = capacity
        self.frames: dict[int, Snapshot] = {}

    def capture(self, tick: int, data: mujoco.MjData) -> None:
        if self.frames and tick % self.stride:
            return
        frame = Snapshot(
            tick,
            time.monotonic_ns() // 1_000_000,
            float(data.time),
            data.qpos.tobytes(),
            data.qvel.tobytes(),
            self.sample(),
        )
        self.frames[tick] = frame
        if len(self.frames) > self.capacity:
            del self.frames[next(iter(self.frames))]

    def get(self, tick: object) -> Snapshot:
        if type(tick) is not int or tick not in self.frames:
            raise ValueError("Snapshot expired")
        return self.frames[tick]
