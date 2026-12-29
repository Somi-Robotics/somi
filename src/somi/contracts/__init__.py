"""Public contract types shared by hosts and plugins."""

from somi.contracts.body import BodyProfile
from somi.contracts.brain import Brain, BrainConfig, BrainContext, BrainFactory, RunResult
from somi.contracts.capability import InterfaceSpec, ToolSpec
from somi.contracts.control import Priority
from somi.contracts.driver import RobotBackend
from somi.contracts.evaluation import Evaluation, Evaluator, TaskOutcome, evaluate, require_all
from somi.contracts.knowledge import TopicDocument
from somi.contracts.memory import (
    BrainMemory,
    ExperienceProposer,
    ExperienceScorer,
    SearchEntry,
    TopicStore,
)
from somi.contracts.note import ExperienceNote
from somi.contracts.perception import RGBDDetector
from somi.contracts.plugin import PluginManifest
from somi.contracts.task import RecoverySnapshot, Subgoal, TaskPlan
from somi.core.access.permissions import CapabilityGrant, Permission, PluginPolicy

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
    "Priority",
    "RGBDDetector",
    "RecoverySnapshot",
    "RobotBackend",
    "RunResult",
    "SearchEntry",
    "Subgoal",
    "TaskOutcome",
    "TaskPlan",
    "ToolSpec",
    "TopicDocument",
    "TopicStore",
    "evaluate",
    "require_all",
]
