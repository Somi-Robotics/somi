"""Plugin factory for the built-in 3-DOF Cartesian MuJoCo backend."""

from __future__ import annotations

from somi.hal import MuJoCoTabletopBackend, RobotBackend


def create_backend(*, gui: bool = False) -> RobotBackend:
    return MuJoCoTabletopBackend(gui=gui)
