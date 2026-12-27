"""Capability registry and ``somi.interface/v1`` models."""

from somi.contracts.capability import (
    FailureMode,
    InterfaceSpec,
    ParamSpec,
    PluginMeta,
    ToolExample,
    ToolSafety,
    ToolSpec,
)
from somi.core.registry.registry import CapabilityRegistry

__all__ = [
    "CapabilityRegistry",
    "FailureMode",
    "InterfaceSpec",
    "ParamSpec",
    "PluginMeta",
    "ToolExample",
    "ToolSafety",
    "ToolSpec",
]
