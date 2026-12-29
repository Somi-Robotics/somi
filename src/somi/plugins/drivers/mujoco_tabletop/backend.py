"""Plugin factory for the built-in 3-DOF Cartesian MuJoCo backend."""

from __future__ import annotations

from somi.plugins.drivers.mujoco_tabletop.driver import MuJoCoTabletopBackend
from somi.sdk import RobotBackend


def create_backend(*, gui: bool = False) -> RobotBackend:
    return MuJoCoTabletopBackend(gui=gui)
