"""Plugin factory for the built-in Trossen ViperX 300S MuJoCo backend."""

from __future__ import annotations

from somi.hal import MuJoCoVX300SBackend, RobotBackend


def create_backend(*, gui: bool = False) -> RobotBackend:
    return MuJoCoVX300SBackend(gui=gui)
