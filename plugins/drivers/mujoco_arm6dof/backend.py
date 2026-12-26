"""Plugin factory for the built-in 6-DOF articulated MuJoCo backend."""

from __future__ import annotations

from somi.hal.base import RobotBackend
from somi.plugins.mujoco.arm6dof import MuJoCoArm6DOFBackend


def create_backend(*, gui: bool = False) -> RobotBackend:
    return MuJoCoArm6DOFBackend(gui=gui)
