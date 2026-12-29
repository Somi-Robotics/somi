"""Local-first Markdown experience & preference store."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from somi.contracts.note import ExperienceNote
from somi.core.workspace.files import atomic_write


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
