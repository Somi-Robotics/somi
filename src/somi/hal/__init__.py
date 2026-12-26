"""Hardware Abstraction Layer (HAL)."""

from importlib import import_module
from typing import TYPE_CHECKING, Any

from somi.hal.base import RobotBackend
from somi.hal.body_profile import (
    BodyIdentity,
    BodyMotion,
    BodyProfile,
    BodySensor,
    BodyStructure,
)
from somi.hal.viewer_support import launch_passive_viewer, maybe_reexec_under_mjpython

# CLI diagnostics must start even if MuJoCo rejects the selected GL backend.
if TYPE_CHECKING:
    from somi.hal.arm6dof_backend import ARM6DOF_SCENE, MuJoCoArm6DOFBackend
    from somi.hal.mujoco_backend import DEFAULT_SCENE, MuJoCoTabletopBackend
    from somi.hal.mujoco_base import MuJoCoBaseBackend
    from somi.hal.shared_world import (
        SharedMuJoCoWorld,
        SharedZone,
        SharedZoneCoordinator,
        StationPose,
    )
    from somi.hal.vx300s_backend import VX300S_VENDOR_XML, MuJoCoVX300SBackend

_BACKENDS = {
    "arm6dof_backend": ("ARM6DOF_SCENE", "MuJoCoArm6DOFBackend"),
    "mujoco_backend": ("DEFAULT_SCENE", "MuJoCoTabletopBackend"),
    "mujoco_base": ("MuJoCoBaseBackend",),
    "shared_world": ("SharedMuJoCoWorld", "SharedZone", "SharedZoneCoordinator", "StationPose"),
    "vx300s_backend": ("VX300S_VENDOR_XML", "MuJoCoVX300SBackend"),
}


def __getattr__(name: str) -> Any:
    for module, names in _BACKENDS.items():
        if name in names:
            value = getattr(import_module(f"{__name__}.{module}"), name)
            globals()[name] = value
            return value
    raise AttributeError(name)


__all__ = [
    "ARM6DOF_SCENE",
    "DEFAULT_SCENE",
    "VX300S_VENDOR_XML",
    "BodyIdentity",
    "BodyMotion",
    "BodyProfile",
    "BodySensor",
    "BodyStructure",
    "MuJoCoArm6DOFBackend",
    "MuJoCoBaseBackend",
    "MuJoCoTabletopBackend",
    "MuJoCoVX300SBackend",
    "RobotBackend",
    "SharedMuJoCoWorld",
    "SharedZone",
    "SharedZoneCoordinator",
    "StationPose",
    "launch_passive_viewer",
    "maybe_reexec_under_mjpython",
]
