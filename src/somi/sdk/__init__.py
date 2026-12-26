"""Supported entry points for trusted Somi extensions."""

from somi.core.errors import PluginError
from somi.core.identity import IdentityScope
from somi.hal.base import RobotBackend
from somi.plugins.lifecycle import ManagedCapability
from somi.plugins.permissions import CapabilityContext
from somi.runtime import SomiRuntime
from somi.session import SomiSession

__all__ = [
    "CapabilityContext",
    "IdentityScope",
    "ManagedCapability",
    "PluginError",
    "RobotBackend",
    "SomiRuntime",
    "SomiSession",
]
