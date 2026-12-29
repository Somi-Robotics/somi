"""Interfaces for trusted, caller-owned memory adapters."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from somi.contracts.knowledge import KnowledgeEntry, TopicDocument
    from somi.contracts.note import ExperienceMeta, ExperienceNote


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


class Experience(ExperienceProposer, Protocol):
    @property
    def experience_dir(self) -> Path: ...
    def verified_runs(
        self, topic: str, entry_id: str, revision: int, embodiment: str
    ) -> frozenset[str]: ...
    def as_tool_handlers(self) -> dict[str, Callable[[dict[str, Any]], dict[str, Any]]]: ...
    def search(
        self, query: str, *, include_unreviewed: bool = False, limit: int = 8
    ) -> dict[str, Any]: ...
    def read_topic(self, topic: str, *, include_unreviewed: bool = False) -> dict[str, Any]: ...
    def list_pending(self) -> list[tuple[str, KnowledgeEntry]]: ...
    def list_all_entries(self) -> list[tuple[str, KnowledgeEntry]]: ...
    def owns_cache(self, meta: ExperienceMeta) -> bool: ...
    def approve_entry(self, topic: str, entry_id: str) -> KnowledgeEntry: ...
    def approve_by_id(self, key: str) -> tuple[str, KnowledgeEntry]: ...
    def reject_by_id(self, key: str) -> tuple[str, KnowledgeEntry]: ...
