"""Plugin factory for the built-in 6-DOF articulated MuJoCo backend."""

from __future__ import annotations

from somi.plugins.mujoco.arm6dof import MuJoCoArm6DOFBackend
from somi.sdk import RobotBackend


def create_backend(*, gui: bool = False) -> RobotBackend:
    return MuJoCoArm6DOFBackend(gui=gui)
