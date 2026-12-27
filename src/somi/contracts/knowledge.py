"""Topic-organized Experience Engine (``somi.topic/v1``).

Separates distilled reusable knowledge from raw audit traces and trajectory caches.
Supports the full lifecycle:
``hypothesis -> candidate -> reviewed -> verified -> deprecated``
with human approval tracked independently from empirical evidence counters.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal

import yaml

from somi.core.errors import SchemaError
from somi.core.identity import RunIds
from somi.core.schema import SchemaId

KnowledgeStatus = Literal["hypothesis", "candidate", "reviewed", "verified", "deprecated"]
_VALID_STATUSES: set[str] = {"hypothesis", "candidate", "reviewed", "verified", "deprecated"}

_HEADING_RE = re.compile(r"^##\s+\[(?P<id>[a-z0-9_-]+)\]\s+(?P<title>.+?)\s*$")
_EVIDENCE_RE = re.compile(r"successes\s*=\s*(?P<s>\d+)\s*,\s*failures\s*=\s*(?P<f>\d+)")


@dataclass
class KnowledgeEntry:
    entry_id: str
    title: str
    status: KnowledgeStatus = "candidate"
    scope: str = "universal"
    human_approved: bool = False
    origin: RunIds | None = None
    revision: int = 1
    run_ids: list[str] = field(default_factory=list)
    successes: int = 0
    failures: int = 0
    updated_at: str = field(default_factory=lambda: datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    lessons: list[str] = field(default_factory=list)

    task_kind: str = ""
    object_shape: str = ""

    def changed(self) -> None:
        self.revision += 1
        self.human_approved = False
        self.status = "candidate"
        self.successes = self.failures = 0
        self.run_ids.clear()

    def to_markdown_block(self) -> str:
        approved = "true" if self.human_approved else "false"
        lines = [
            f"## [{self.entry_id}] {self.title}",
            f"- **status**: {self.status}",
            f"- **scope**: {self.scope}",
            *([f"- **task_kind**: {self.task_kind}"] if self.task_kind else []),
            *([f"- **object_shape**: {self.object_shape}"] if self.object_shape else []),
            f"- **human_approved**: {approved}",
            *([f"- **origin**: {self.origin.model_dump_json()}"] if self.origin else []),
            f"- **revision**: {self.revision}",
            f"- **runs**: {','.join(self.run_ids)}",
            f"- **evidence**: successes={self.successes}, failures={self.failures}",
            f"- **updated_at**: {self.updated_at}",
            "",
        ]
        for item in self.lessons:
            lines.append(f"- {item}")
        return "\n".join(lines)

    def to_dict(self, *, topic: str, current_embodiment: str) -> dict[str, Any]:
        if self.scope == "universal":
            applicability = "universal"
        elif self.scope == current_embodiment:
            applicability = "same_body"
        else:
            applicability = f"reference_only ({self.scope})"
        return {
            "topic": topic,
            "entry_id": self.entry_id,
            **(self.origin.model_dump() if self.origin else {}),
            "revision": self.revision,
            "title": self.title,
            "status": self.status,
            "scope": self.scope,
            "task_kind": self.task_kind,
            "object_shape": self.object_shape,
            "applicability": applicability,
            "human_approved": self.human_approved,
            "evidence": {"successes": self.successes, "failures": self.failures},
            "updated_at": self.updated_at,
            "lessons": list(self.lessons),
        }


@dataclass
class TopicDocument:
    topic: str
    title: str
    entries: list[KnowledgeEntry] = field(default_factory=list)

    def to_markdown(self) -> str:
        fm = yaml.safe_dump(
            {"schema": "somi.topic/v1", "topic": self.topic, "title": self.title},
            sort_keys=False,
            allow_unicode=True,
        ).strip()
        blocks = [e.to_markdown_block() for e in self.entries]
        body = "\n\n".join(blocks)
        return f"---\n{fm}\n---\n\n{body}\n" if body else f"---\n{fm}\n---\n"

    @classmethod
    def from_markdown(cls, text: str) -> TopicDocument:
        match = re.match(r"^---\n(.*?)\n---\n?(.*)$", text, flags=re.DOTALL)
        if match is None:
            raise SchemaError("topic file missing YAML front-matter")
        meta = yaml.safe_load(match.group(1))
        if not isinstance(meta, dict):
            raise SchemaError("invalid topic front-matter")
        sid = SchemaId.parse(str(meta.get("schema", "")))
        if sid.kind != "topic" or sid.major != 1:
            raise SchemaError(f"expected somi.topic/v1, got {sid}")

        topic = str(meta.get("topic", ""))
        title = str(meta.get("title", topic))
        body = match.group(2)

        entries: list[KnowledgeEntry] = []
        current: KnowledgeEntry | None = None
        in_meta = False

        for raw_line in body.splitlines():
            line = raw_line.strip()
            h = _HEADING_RE.match(line)
            if h is not None:
                if current is not None:
                    entries.append(current)
                current = KnowledgeEntry(entry_id=h["id"], title=h["title"])
                in_meta = True
                continue
            if current is None:
                continue
            if not line:
                if in_meta:
                    in_meta = False
                continue
            if in_meta and line.startswith("- **"):
                if line.startswith("- **status**:"):
                    st = line.partition(":")[2].strip()
                    if st in _VALID_STATUSES:
                        current.status = st  # type: ignore[assignment]
                elif line.startswith("- **scope**:"):
                    current.scope = line.partition(":")[2].strip()
                elif line.startswith("- **task_kind**:"):
                    current.task_kind = line.partition(":")[2].strip()
                elif line.startswith("- **object_shape**:"):
                    current.object_shape = line.partition(":")[2].strip()
                elif line.startswith("- **human_approved**:"):
                    current.human_approved = line.partition(":")[2].strip().lower() == "true"
                elif line.startswith("- **origin**:"):
                    current.origin = RunIds.model_validate_json(line.partition(":")[2].strip())
                elif line.startswith("- **revision**:"):
                    current.revision = int(line.partition(":")[2].strip())
                elif line.startswith("- **runs**:"):
                    current.run_ids = list(filter(None, line.partition(":")[2].strip().split(",")))
                elif line.startswith("- **evidence**:"):
                    ev = _EVIDENCE_RE.search(line)
                    if ev:
                        current.successes = int(ev["s"])
                        current.failures = int(ev["f"])
                elif line.startswith("- **updated_at**:"):
                    current.updated_at = line.partition(":")[2].strip()
                continue
            in_meta = False
            if line.startswith("- "):
                current.lessons.append(line[2:].strip())

        if current is not None:
            entries.append(current)
        for entry in entries:
            # Legacy counters alone cannot establish independent verification.
            if entry.status == "verified" and (entry.failures or len(set(entry.run_ids)) < 3):
                entry.status = "reviewed" if not entry.failures else "candidate"
                if entry.failures:
                    entry.human_approved = False
        return cls(topic=topic, title=title, entries=entries)
