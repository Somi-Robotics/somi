"""Compatibility exports. New code should import somi.plugins.mujoco.vx300s."""

from somi.plugins.mujoco.vx300s import (
    MuJoCoVX300SBackend,
)
from somi.plugins.mujoco.vx300s_model import BASE_POS as _BASE_POS
from somi.plugins.mujoco.vx300s_model import (
    VX300S_VENDOR_XML,
    _build_vx300s_tabletop_xml,
)

__all__ = ["VX300S_VENDOR_XML", "_BASE_POS", "MuJoCoVX300SBackend", "_build_vx300s_tabletop_xml"]
