"""Local-first Markdown experience & preference store."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import yaml
from pydantic import Field

from somi.core.schema import VersionedModel

ExperienceStatus = Literal["draft", "reviewed", "deprecated"]
ExperienceOutcome = Literal["success", "partial", "failed"]


class ExperienceMeta(VersionedModel):
    SCHEMA_KIND = "experience"
    SCHEMA_MAJOR = 1

    task: str
    status: ExperienceStatus = "draft"
    embodiment_id: str
    used_tools: list[str] = Field(default_factory=list)
    outcome: ExperienceOutcome = "success"


class ExperienceNote:
    """In-memory representation of a Markdown experience file."""

    def __init__(self, meta: ExperienceMeta, body: str, path: Path | None = None) -> None:
        self.meta = meta
        self.body = body.strip()
        self.path = path

    def to_markdown(self) -> str:
        header = yaml.safe_dump(
            self.meta.model_dump(by_alias=True),
            sort_keys=False,
            allow_unicode=True,
        ).strip()
        return f"---\n{header}\n---\n{self.body}\n"

    @classmethod
    def from_markdown(cls, text: str, path: Path | None = None) -> ExperienceNote:
        match = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, flags=re.DOTALL)
        if match is None:
            raise ValueError("experience file missing YAML front-matter")
        raw_meta = yaml.safe_load(match.group(1))
        meta = ExperienceMeta.model_validate(raw_meta)
        return cls(meta=meta, body=match.group(2), path=path)


class MemoryStore:
    """Reads/writes preferences, world notes and experiences in a Somi vault."""

    def __init__(self, space_dir: Path) -> None:
        self._root = space_dir
        self._exp_dir = space_dir / "experience"
        self._mem_dir = space_dir / "memory"

    def read_preferences(self) -> str:
        p = self._mem_dir / "preferences.md"
        return p.read_text(encoding="utf-8").strip() if p.exists() else ""

    def list_experiences(self) -> list[ExperienceNote]:
        if not self._exp_dir.exists():
            return []
        notes: list[ExperienceNote] = []
        for path in sorted(self._exp_dir.glob("*.md")):
            notes.append(ExperienceNote.from_markdown(path.read_text(encoding="utf-8"), path=path))
        return notes

    def save_experience(self, note: ExperienceNote) -> Path:
        self._exp_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H%M%S")
        slug = re.sub(r"[^a-zA-Z0-9]+", "_", note.meta.task).strip("_").lower()[:32] or "task"
        path = self._exp_dir / f"{stamp}_{slug}.md"
        path.write_text(note.to_markdown(), encoding="utf-8")
        note.path = path
        return path

    def build_context(self, embodiment_id: str) -> str:
        """Build a concise prompt context block from preferences and experiences."""
        sections: list[str] = []
        prefs = self.read_preferences()
        if prefs:
            sections.append(f"## User Preferences\n{prefs}")

        exp_lines: list[str] = []
        for note in self.list_experiences():
            if note.meta.status == "deprecated":
                continue
            tag = (
                "same body"
                if note.meta.embodiment_id == embodiment_id
                else f"reference only — recorded on {note.meta.embodiment_id}"
            )
            exp_lines.append(
                f"### Task: {note.meta.task} ({note.meta.outcome}, {tag})\n{note.body}"
            )
        if exp_lines:
            sections.append("## Past Experiences\n" + "\n\n".join(exp_lines))
        return "\n\n".join(sections)
