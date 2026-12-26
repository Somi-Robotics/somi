"""Brain API with lazy loading of the default implementation."""

from typing import TYPE_CHECKING, Any

from somi.brain.contracts import (
    Brain,
    BrainConfig,
    BrainContext,
    BrainControl,
    BrainFactory,
    BrainMode,
    RunResult,
    load_dotenv,
)
from somi.brain.factory import build_brain, resolve_brain_config

if TYPE_CHECKING:
    from somi.brain.openai_brain import OpenAIBrain


def __getattr__(name: str) -> Any:
    if name == "OpenAIBrain":
        from somi.brain.openai_brain import OpenAIBrain

        return OpenAIBrain
    raise AttributeError(name)


__all__ = [
    "Brain",
    "BrainConfig",
    "BrainContext",
    "BrainControl",
    "BrainFactory",
    "BrainMode",
    "OpenAIBrain",
    "RunResult",
    "build_brain",
    "load_dotenv",
    "resolve_brain_config",
]
