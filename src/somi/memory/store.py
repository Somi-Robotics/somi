"""Local-first Markdown experience & preference store."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Literal
from uuid import uuid4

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
    outcome: ExperienceOutcome = "partial"
    steps: list[dict[str, Any]] = Field(default_factory=list)
    reviewed_digest: str = ""
    robot_id: str | None = None
    world_id: str | None = None
    task_id: str | None = None
    run_id: str | None = None


def atomic_write(path: Path, text: str) -> None:
    with NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as f:
        f.write(text)
    Path(f.name).replace(path)


class ExperienceNote:
    """In-memory representation of a Markdown experience file."""

    def __init__(self, meta: ExperienceMeta, body: str, path: Path | None = None) -> None:
        self.meta = meta
        self.body = body.strip()
        self.path = path

    def digest(self) -> str:
        # 审批只适用于当时的正文和动作版本。编辑后须重新审阅。
        meta = self.meta.model_copy(update={"reviewed_digest": ""})
        text = ExperienceNote(meta, self.body).to_markdown()
        return hashlib.sha256(text.encode()).hexdigest()

    def to_markdown(self) -> str:
        header = yaml.safe_dump(
            self.meta.model_dump(by_alias=True, exclude_none=True),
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

    def __init__(self, space_dir: Path, *, exp_dir: Path | None = None) -> None:
        self._root = space_dir
        self._exp_dir = exp_dir if exp_dir is not None else (space_dir / "experience")
        self._mem_dir = space_dir / "memory"

    def read_preferences(self) -> str:
        p = self._mem_dir / "preferences.md"
        return p.read_text(encoding="utf-8").strip() if p.exists() else ""

    def list_experiences(self) -> list[ExperienceNote]:
        if not self._exp_dir.exists():
            return []
        notes: list[ExperienceNote] = []
        for path in sorted(self._exp_dir.glob("*.md")):
            if path.name == "README.md":
                continue
            text = path.read_text(encoding="utf-8")
            if "somi.experience/v1" not in text[:120]:
                continue
            notes.append(ExperienceNote.from_markdown(text, path=path))
        return notes

    def save_experience(self, note: ExperienceNote) -> Path:
        self._exp_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d_%H%M%S_%f")
        slug = re.sub(r"[^a-zA-Z0-9一-鿿]+", "_", note.meta.task).strip("_").lower()[:32] or "task"
        path = self._exp_dir / f"{stamp}_{slug}_{uuid4().hex}.md"
        atomic_write(path, note.to_markdown())
        note.path = path
        return path

    def build_context(self, embodiment_id: str) -> str:
        """Build a concise prompt context block from preferences and experiences."""
        sections: list[str] = []
        prefs = self.read_preferences()
        if prefs:
            sections.append(f"## User Preferences\n{prefs}")

        exp_lines: list[str] = []
        for note in reversed(self.list_experiences()):
            if note.meta.status != "reviewed" or (
                note.meta.reviewed_digest and note.digest() != note.meta.reviewed_digest
            ):
                continue
            tag = (
                "same body"
                if note.meta.embodiment_id == embodiment_id
                else f"reference only — recorded on {note.meta.embodiment_id}"
            )
            exp_lines.append(
                f"### Task: {note.meta.task} ({note.meta.outcome}, {tag})\n{note.body}"[:2000]
            )
            if len(exp_lines) >= 10:
                break
        if exp_lines:
            sections.append("## Past Experiences\n" + "\n\n".join(exp_lines))
        return "\n\n".join(sections)
