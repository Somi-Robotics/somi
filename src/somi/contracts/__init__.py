"""Public contract types shared by hosts and plugins."""

from somi.brain.contracts import Brain, BrainConfig, BrainContext, BrainFactory, RunResult
from somi.contracts.perception import RGBDDetector
from somi.core.permissions import CapabilityGrant, Permission, PluginPolicy
from somi.hal.body_profile import BodyProfile
from somi.plugins.manifest import PluginManifest
from somi.registry.models import InterfaceSpec, ToolSpec

__all__ = [
    "BodyProfile",
    "Brain",
    "BrainConfig",
    "BrainContext",
    "BrainFactory",
    "CapabilityGrant",
    "InterfaceSpec",
    "Permission",
    "PluginManifest",
    "PluginPolicy",
    "RGBDDetector",
    "RunResult",
    "ToolSpec",
]
