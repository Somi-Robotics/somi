"""Provider-independent brain contracts and legacy model settings."""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from typing import Any, Literal, Protocol

from somi.arbiter.arbiter import Priority
from somi.core.errors import ConfigError
from somi.core.identity import IdentityScope
from somi.core.models import dotenv_values, model_from_file
from somi.guard.charter import Charter
from somi.hal.body_profile import BodyProfile
from somi.memory.contracts import BrainMemory
from somi.registry.registry import CapabilityRegistry


def load_dotenv(path: Path) -> None:
    """Minimal ``.env`` loader (does not overwrite existing environment variables)."""
    for key, value in dotenv_values(path).items():
        os.environ.setdefault(key, value)


@dataclass(frozen=True)
class BrainConfig:
    api_key: str = field(repr=False)
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-chat"
    max_turns: int = 32
    collect_usage: bool = False
    compact_history: bool = False

    @classmethod
    def from_env(cls, dotenv_path: Path | None = None) -> BrainConfig:
        values = dotenv_values(dotenv_path) | dict(os.environ)
        api_key = values.get("SOMI_LLM_API_KEY", "").strip()
        if not api_key or api_key == "your-api-key-here":
            raise ConfigError(
                "SOMI_LLM_API_KEY is not set; run somi space info to locate the active .env"
            )
        return cls(
            api_key=api_key,
            base_url=values.get("SOMI_LLM_BASE_URL", "").strip() or "https://api.deepseek.com",
            model=model_from_file(dotenv_path),
        )


@dataclass
class RunResult:
    reply: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    turns: int = 0
    experience_path: Path | None = None
    completed: bool = True


class BrainControl(Protocol):
    identity: IdentityScope

    @property
    def token(self) -> Event: ...
    def ensure_active(self, token: Event, *, manual: bool = False) -> None: ...
    def dispatch(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        actor: str = "brain",
        priority: Priority = Priority.BRAIN,
        token: Event | None = None,
    ) -> dict[str, Any]: ...


BrainMode = Literal["disabled", "auto", "required"]


class Brain(Protocol):
    def run(
        self,
        task: str,
        *,
        save_experience: bool = False,
        on_event: Any = None,
        token: Event | None = None,
        replay_feedback: str = "",
    ) -> RunResult: ...
    def select_model(self, name: str) -> str: ...
    def close(self) -> None: ...


@dataclass(frozen=True)
class BrainContext:
    registry: CapabilityRegistry
    arbiter: BrainControl
    embodiment_id: str
    config: BrainConfig | None = None
    memory: BrainMemory | None = None
    body_profile: BodyProfile | None = None
    charter: Charter | None = None
    include_task_hints: bool = True
    session_description: str | None = None
    client: Any = None


BrainFactory = Callable[[BrainContext], Brain]
