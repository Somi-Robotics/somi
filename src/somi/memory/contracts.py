"""Interfaces for trusted, caller-owned memory adapters."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from somi.memory.experience_engine import TopicDocument
    from somi.memory.store import ExperienceNote


class BrainMemory(Protocol):
    def build_context(self, embodiment_id: str) -> str: ...
    def save_experience(self, note: ExperienceNote) -> Path: ...


class TopicStore(Protocol):
    """Return independent snapshots. Publish a replacement only on successful save."""

    def list_topics(self) -> list[str]: ...
    def load(self, topic: str) -> TopicDocument | None: ...
    def save(self, topic: str, document: TopicDocument) -> None: ...


class ExperienceProposer(Protocol):
    def propose(self, *, topic: str, title: str, lesson: str) -> dict[str, Any]: ...


@dataclass(frozen=True)
class SearchEntry:
    topic: str
    entry_id: str
    title: str
    lessons: tuple[str, ...]
    scope: str
    embodiment_id: str


ExperienceScorer = Callable[[str, SearchEntry], float]
