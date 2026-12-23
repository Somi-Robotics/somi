"""Capability registry and ``somi.interface/v1`` models."""

from somi.registry.models import (
    FailureMode,
    InterfaceSpec,
    ParamSpec,
    PluginMeta,
    ToolExample,
    ToolSafety,
    ToolSpec,
)
from somi.registry.registry import CapabilityRegistry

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
