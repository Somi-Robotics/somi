"""Compatibility exports. New code should import somi.plugins.mujoco.arm6dof."""

from somi.plugins.mujoco.arm6dof import (
    ARM6DOF_SCENE,
    MuJoCoArm6DOFBackend,
)

__all__ = ["ARM6DOF_SCENE", "MuJoCoArm6DOFBackend"]
