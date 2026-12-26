"""Supported entry points for trusted Somi extensions."""

from somi.core.errors import ConfigError, GuardRejectionError, PluginError
from somi.core.identity import IdentityScope
from somi.hal.base import RobotBackend
from somi.plugins import PluginCatalog, install_plugin, scaffold_plugin, validate_plugin_dir
from somi.plugins.lifecycle import ManagedCapability
from somi.plugins.permissions import CapabilityContext
from somi.runtime import SomiRuntime
from somi.session import SomiSession

SDK_API = "somi.sdk/v1"

__all__ = [
    "SDK_API",
    "CapabilityContext",
    "ConfigError",
    "GuardRejectionError",
    "IdentityScope",
    "ManagedCapability",
    "PluginCatalog",
    "PluginError",
    "RobotBackend",
    "SomiRuntime",
    "SomiSession",
    "install_plugin",
    "scaffold_plugin",
    "validate_plugin_dir",
]
