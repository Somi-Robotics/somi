"""Compatibility exports. New code should import somi.plugins.mujoco.cartesian."""

from somi.plugins.mujoco.cartesian import (
    DEFAULT_SCENE,
    MuJoCoTabletopBackend,
)

__all__ = ["DEFAULT_SCENE", "MuJoCoTabletopBackend"]
