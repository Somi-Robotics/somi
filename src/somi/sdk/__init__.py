"""Supported entry points for trusted Somi extensions."""

from somi.contracts.driver import RobotBackend
from somi.contracts.event import RuntimeEvent
from somi.contracts.hardware import HardwareReader, HardwareSample
from somi.core.errors import ConfigError, GuardRejectionError, PluginError
from somi.core.events import EventStream, Subscription
from somi.core.extensions import PluginCatalog, install_plugin, scaffold_plugin, validate_plugin_dir
from somi.core.extensions.lifecycle import ManagedCapability
from somi.core.extensions.permissions import CapabilityContext
from somi.core.hardware import TelemetryBackend
from somi.core.identity import IdentityScope
from somi.core.runtime import SomiRuntime
from somi.core.session import SomiSession

SDK_API = "somi.sdk/v1"

__all__ = [
    "SDK_API",
    "CapabilityContext",
    "ConfigError",
    "EventStream",
    "GuardRejectionError",
    "HardwareReader",
    "HardwareSample",
    "IdentityScope",
    "ManagedCapability",
    "PluginCatalog",
    "PluginError",
    "RobotBackend",
    "RuntimeEvent",
    "SomiRuntime",
    "SomiSession",
    "Subscription",
    "TelemetryBackend",
    "install_plugin",
    "scaffold_plugin",
    "validate_plugin_dir",
]
