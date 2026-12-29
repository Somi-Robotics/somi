"""Plugin factory for the built-in Trossen ViperX 300S MuJoCo backend."""

from __future__ import annotations

from somi.plugins.drivers.mujoco_vx300s.driver import MuJoCoVX300SBackend
from somi.sdk import RobotBackend


def create_backend(*, gui: bool = False) -> RobotBackend:
    return MuJoCoVX300SBackend(gui=gui)
