"""Public contract types shared by hosts and plugins."""

from somi.brain.contracts import Brain, BrainConfig, BrainContext, BrainFactory, RunResult
from somi.contracts.evaluation import Evaluation, Evaluator, evaluate, require_all
from somi.contracts.perception import RGBDDetector
from somi.core.permissions import CapabilityGrant, Permission, PluginPolicy
from somi.hal.body_profile import BodyProfile
from somi.memory import ExperienceNote, TopicDocument
from somi.memory.contracts import (
    BrainMemory,
    ExperienceProposer,
    ExperienceScorer,
    SearchEntry,
    TopicStore,
)
from somi.plugins.manifest import PluginManifest
from somi.registry.models import InterfaceSpec, ToolSpec

__all__ = [
    "BodyProfile",
    "Brain",
    "BrainConfig",
    "BrainContext",
    "BrainFactory",
    "BrainMemory",
    "CapabilityGrant",
    "Evaluation",
    "Evaluator",
    "ExperienceNote",
    "ExperienceProposer",
    "ExperienceScorer",
    "InterfaceSpec",
    "Permission",
    "PluginManifest",
    "PluginPolicy",
    "RGBDDetector",
    "RunResult",
    "SearchEntry",
    "ToolSpec",
    "TopicDocument",
    "TopicStore",
    "evaluate",
    "require_all",
]
