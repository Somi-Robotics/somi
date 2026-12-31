"""Supported entry points for trusted Somi extensions."""

from typing import Any

from somi.contracts.driver import RobotBackend
from somi.contracts.event import RuntimeEvent
from somi.contracts.hardware import HardwareReader, HardwareSample
from somi.contracts.view import Signal, View, ViewSource
from somi.core.errors import ConfigError, GuardRejectionError, PluginError
from somi.core.events import EventStream, Subscription
from somi.core.extensions import PluginCatalog, install_plugin, scaffold_plugin, validate_plugin_dir
from somi.core.extensions.files import Assets, PluginFiles, Resources, Storage
from somi.core.extensions.lifecycle import ManagedCapability
from somi.core.extensions.loader import builtin_provider
from somi.core.extensions.permissions import CapabilityContext
from somi.core.identity import IdentityScope
from somi.core.runtime.assembly import SomiRuntime
from somi.core.runtime.session import SomiSession

SDK_API = "somi.sdk/v1"

__all__ = [
    "SDK_API",
    "Assets",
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
    "PluginFiles",
    "Resources",
    "RobotBackend",
    "RuntimeEvent",
    "Signal",
    "SomiRuntime",
    "SomiSession",
    "Storage",
    "Subscription",
    "TelemetryBackend",
    "View",
    "ViewSource",
    "install_plugin",
    "scaffold_plugin",
    "validate_plugin_dir",
]


def __getattr__(name: str) -> Any:
    if name == "TelemetryBackend":
        return builtin_provider("telemetry")
    raise AttributeError(name)
