"""Serializable experience notes."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any, Literal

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
