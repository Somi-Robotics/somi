"""Topic-organized Experience Engine (``somi.topic/v1``).

Separates distilled reusable knowledge from raw audit traces and trajectory caches.
Supports the full lifecycle:
``hypothesis -> candidate -> reviewed -> verified -> deprecated``
with human approval tracked independently from empirical evidence counters.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from typing import Any, Literal

import yaml

from somi.core.errors import PluginError, SchemaError
from somi.core.identity import IdentityScope, RobotIdentity, RunIds
from somi.core.schema import SchemaId
from somi.memory.contracts import ExperienceScorer, SearchEntry, TopicStore
from somi.memory.store import ExperienceMeta, atomic_write

KnowledgeStatus = Literal["hypothesis", "candidate", "reviewed", "verified", "deprecated"]
_VALID_STATUSES: set[str] = {"hypothesis", "candidate", "reviewed", "verified", "deprecated"}
_TOPIC_RE = re.compile(r"^[a-z0-9_]+(?:/[a-z0-9_]+)?$")
_HEADING_RE = re.compile(r"^##\s+\[(?P<id>[a-z0-9_-]+)\]\s+(?P<title>.+?)\s*$")
_EVIDENCE_RE = re.compile(r"successes\s*=\s*(?P<s>\d+)\s*,\s*failures\s*=\s*(?P<f>\d+)")


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "-", text.strip().lower()).strip("-")
    ascii_part = re.sub(r"[^a-z0-9-]+", "", slug).strip("-")
    if ascii_part:
        return ascii_part[:32]
    # Deterministic SHA-256 prefix for pure-CJK titles across processes
    digest = hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:8]
    return f"exp-{digest}"


def _split_lessons(lesson_text: str) -> list[str]:
    items: list[str] = []
    for raw in lesson_text.splitlines():
        cleaned = raw.strip().lstrip("-*•").strip()
        if cleaned:
            items.append(cleaned)
    return items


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


class MarkdownTopicStore:
    """Default local storage for somi.topic/v1 documents."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory

    def list_topics(self) -> list[str]:
        return [
            path.relative_to(self.directory).as_posix().removesuffix(".md")
            for path in self.directory.rglob("*.md")
            if path.name != "README.md"
            and "somi.topic/v1" in path.read_text(encoding="utf-8")[:120]
        ]

    def load(self, topic: str) -> TopicDocument | None:
        path = self.directory / f"{topic}.md"
        if not path.is_file():
            return None
        return TopicDocument.from_markdown(path.read_text(encoding="utf-8"))

    def save(self, topic: str, document: TopicDocument) -> None:
        path = self.directory / f"{topic}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(path, document.to_markdown())


class ExperienceEngine:
    """Manages topic-based reusable knowledge inside ``somi_space/experience/``."""

    def __init__(
        self,
        space_dir: Path,
        *,
        embodiment_id: str = "universal",
        identity: IdentityScope | None = None,
        topic_store: TopicStore | None = None,
        scorer: ExperienceScorer | None = None,
    ) -> None:
        self.identity = identity or IdentityScope(RobotIdentity.load(space_dir, embodiment_id))
        self._exp_dir = space_dir / "experience"
        self._topics = topic_store if topic_store is not None else MarkdownTopicStore(self._exp_dir)
        self._scorer = scorer
        self._embodiment_id = embodiment_id
        self._lock = RLock()

    @property
    def experience_dir(self) -> Path:
        return self._exp_dir

    def owns_cache(self, meta: ExperienceMeta) -> bool:
        """Standalone vault review resolves auto IDs from each trajectory's body."""
        if self._embodiment_id == "universal":
            robot = RobotIdentity.load(self._exp_dir.parent, meta.embodiment_id)
        elif self._embodiment_id == meta.embodiment_id:
            robot = self.identity.robot
        else:
            return False
        return robot.matches_cache(meta.robot_id, meta.world_id)

    def _topic_key(self, topic: str) -> str:
        norm = topic.strip().removesuffix(".md").strip("/")
        if not _TOPIC_RE.match(norm):
            raise PluginError(
                f"invalid topic name: {topic!r} (use lowercase slug like 'grasping' "
                "or 'embodiments/arm6dof')",
                topic=topic,
            )
        return norm

    def list_topics(self) -> list[str]:
        with self._lock:
            return sorted(self._topic_key(key) for key in self._topics.list_topics())

    def _load(self, key: str) -> TopicDocument | None:
        doc = self._topics.load(key)
        if doc is not None and doc.topic != key:
            raise PluginError(f"Topic store returned a different document for {key!r}")
        return doc

    def _load_or_init(self, topic: str, *, required: bool = False) -> tuple[str, TopicDocument]:
        key = self._topic_key(topic)
        doc = self._load(key)
        if doc is None:
            if required:
                raise PluginError(f"topic not found: {topic!r}", topic=topic)
            doc = TopicDocument(topic=key, title=key)
        return key, doc

    def _is_trusted(self, entry: KnowledgeEntry) -> bool:
        return entry.status in ("reviewed", "verified") and entry.human_approved

    def read_topic(self, topic: str, *, include_unreviewed: bool = False) -> dict[str, Any]:
        with self._lock:
            norm = self._topic_key(topic)
            doc = self._load(norm)
            if doc is None:
                return {"topic": norm, "exists": False, "entries": []}
            visible = [
                e.to_dict(topic=norm, current_embodiment=self._embodiment_id)
                for e in doc.entries
                if e.status != "deprecated" and (include_unreviewed or self._is_trusted(e))
            ]
            return {"topic": norm, "title": doc.title, "exists": True, "entries": visible}

    def search(
        self,
        query: str,
        *,
        include_unreviewed: bool = False,
        limit: int = 8,
    ) -> dict[str, Any]:
        with self._lock:
            tokens = [
                tok
                for tok in re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]", query.lower())
                if tok.strip()
            ]
            scored: list[tuple[float, dict[str, Any]]] = []
            topics = self.list_topics()
            for topic in topics:
                _, doc = self._load_or_init(topic)
                for entry in doc.entries:
                    if entry.status == "deprecated":
                        continue
                    if not include_unreviewed and not self._is_trusted(entry):
                        continue
                    # Privileged review queries never send unapproved content to a scorer.
                    score: float
                    if self._scorer is not None and not include_unreviewed:
                        score = self._scorer(
                            query,
                            SearchEntry(
                                topic,
                                entry.entry_id,
                                entry.title,
                                tuple(entry.lessons),
                                entry.scope,
                                self._embodiment_id,
                            ),
                        )
                        if type(score) not in (int, float) or not math.isfinite(score):
                            raise PluginError("Experience score must be finite")
                    else:
                        haystack = " ".join([topic, entry.title, *entry.lessons]).lower()
                        score = sum(1 for tok in tokens if tok in haystack) if tokens else 1
                        if score > 0 and entry.scope in ("universal", self._embodiment_id):
                            score += 1
                    if score > 0:
                        scored.append(
                            (
                                score,
                                entry.to_dict(topic=topic, current_embodiment=self._embodiment_id),
                            )
                        )
            scored.sort(key=lambda item: item[0], reverse=True)
            return {
                "query": query,
                "available_topics": topics,
                "matches": [item[1] for item in scored[:limit]],
            }

    def propose(
        self,
        *,
        topic: str,
        title: str,
        lesson: str,
        scope: str = "universal",
        initial_status: Literal["hypothesis", "candidate"] = "candidate",
    ) -> dict[str, Any]:
        with self._lock:
            lessons = _split_lessons(lesson)
            if len(title.splitlines()) != 1 or len(scope.splitlines()) > 1:
                raise PluginError("Title and scope must be single-line fields")
            if not title.strip() or not lessons:
                raise PluginError("title and non-empty lesson are required")
            key, doc = self._load_or_init(topic)
            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

            norm_title = title.strip().lower()
            existing = next(
                (
                    e
                    for e in doc.entries
                    if e.title.strip().lower() == norm_title
                    and e.scope == (scope.strip() or "universal")
                ),
                None,
            )
            if existing is not None:
                added = 0
                for item in lessons:
                    if item not in existing.lessons:
                        existing.lessons.append(item)
                        added += 1
                if added > 0:
                    existing.changed()
                    existing.origin = self.identity.current
                    existing.updated_at = today
                self._topics.save(key, doc)
                return {
                    "action": "merged" if added else "unchanged",
                    "topic": doc.topic,
                    "entry": existing.to_dict(
                        topic=doc.topic, current_embodiment=self._embodiment_id
                    ),
                }

            base_id = _slugify(title)
            used_ids = {e.entry_id for e in doc.entries}
            entry_id = base_id
            idx = 2
            while entry_id in used_ids:
                entry_id = f"{base_id}-{idx}"
                idx += 1

            entry = KnowledgeEntry(
                origin=self.identity.current,
                entry_id=entry_id,
                title=title.strip(),
                status=initial_status,
                scope=scope.strip() or "universal",
                human_approved=False,
                updated_at=today,
                lessons=lessons,
            )
            doc.entries.append(entry)
            self._topics.save(key, doc)
            return {
                "action": "created",
                "topic": doc.topic,
                "entry": entry.to_dict(topic=doc.topic, current_embodiment=self._embodiment_id),
            }

    def _entry(self, topic: str, entry_id: str) -> tuple[str, TopicDocument, KnowledgeEntry]:
        key, doc = self._load_or_init(topic)
        for entry in doc.entries:
            if entry.entry_id == entry_id:
                return key, doc, entry
        raise PluginError(f"Unknown entry: {topic}/{entry_id}")

    def record_evidence(
        self,
        *,
        topic: str,
        entry_id: str,
        revision: int,
        run_id: str,
        outcome: Literal["success", "failure"],
    ) -> KnowledgeEntry:
        """Trusted evaluator API only. Never expose as a Brain or replay tool."""
        with self._lock:
            key, doc, entry = self._entry(topic, entry_id)
            if revision != entry.revision or not self._is_trusted(entry):
                raise PluginError("Evidence requires the current reviewed revision")
            if entry.scope not in ("universal", self._embodiment_id):
                raise PluginError("Evidence from a different embodiment")
            if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", run_id) or run_id in entry.run_ids:
                raise PluginError("Invalid or duplicate run ID")
            if outcome not in ("success", "failure"):
                raise PluginError("Invalid outcome")
            entry.run_ids.append(run_id)
            if outcome == "failure":
                entry.failures += 1
                entry.status = "candidate"
                entry.human_approved = False
            else:
                entry.successes += 1
                if len(entry.run_ids) >= 3 and not entry.failures:
                    entry.status = "verified"
            entry.updated_at = datetime.now(timezone.utc).date().isoformat()
            self._topics.save(key, doc)
            return entry

    def revise(self, *, topic: str, entry_id: str, lesson: str) -> dict[str, Any]:
        with self._lock:
            key, doc, entry = self._entry(topic, entry_id)
            lessons = _split_lessons(lesson)
            if not lessons:
                raise PluginError("A non-empty lesson is required")
            if lessons != entry.lessons:
                entry.lessons = lessons
                entry.changed()
                entry.origin = self.identity.current
                entry.updated_at = datetime.now(timezone.utc).date().isoformat()
                self._topics.save(key, doc)
            return {
                "action": "revised",
                "topic": doc.topic,
                "entry": entry.to_dict(topic=doc.topic, current_embodiment=self._embodiment_id),
            }

    def approve_entry(self, topic: str, entry_id: str) -> KnowledgeEntry:
        """Human-only approval promoting an entry to ``reviewed``."""
        with self._lock:
            key, doc = self._load_or_init(topic, required=True)
            target = next((e for e in doc.entries if e.entry_id == entry_id), None)
            if target is None:
                raise PluginError(f"entry {entry_id!r} not found in {topic!r}")
            target.human_approved = True
            if target.status in ("hypothesis", "candidate"):
                target.status = "reviewed"
            target.updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            self._topics.save(key, doc)
            return target

    def reject_entry(self, topic: str, entry_id: str) -> KnowledgeEntry:
        """Human-only rejection marking an entry ``deprecated``."""
        with self._lock:
            key, doc = self._load_or_init(topic, required=True)
            target = next((e for e in doc.entries if e.entry_id == entry_id), None)
            if target is None:
                raise PluginError(f"entry {entry_id!r} not found in {topic!r}")
            target.status = "deprecated"
            target.human_approved = False
            target.updated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            self._topics.save(key, doc)
            return target

    def _resolve(self, key: str) -> tuple[str, str]:
        choices = [
            (topic, e.entry_id)
            for topic, e in self.list_all_entries()
            if key in (e.entry_id, f"{topic}/{e.entry_id}")
        ]
        if len(choices) != 1:
            raise PluginError(f"Unknown or ambiguous ID {key!r}. Use topic/entry_id.")
        return choices[0]

    def approve_by_id(self, entry_id: str) -> tuple[str, KnowledgeEntry]:
        with self._lock:
            topic, key = self._resolve(entry_id)
            return topic, self.approve_entry(topic, key)

    def reject_by_id(self, entry_id: str) -> tuple[str, KnowledgeEntry]:
        with self._lock:
            topic, key = self._resolve(entry_id)
            return topic, self.reject_entry(topic, key)

    def list_pending(self) -> list[tuple[str, KnowledgeEntry]]:
        """List all unapproved hypothesis/candidate entries across topics."""
        with self._lock:
            pending: list[tuple[str, KnowledgeEntry]] = []
            for topic in self.list_topics():
                _, doc = self._load_or_init(topic)
                for entry in doc.entries:
                    if entry.status != "deprecated" and (
                        entry.status in ("hypothesis", "candidate") or not entry.human_approved
                    ):
                        pending.append((topic, entry))
            return pending

    def list_all_entries(self) -> list[tuple[str, KnowledgeEntry]]:
        with self._lock:
            items: list[tuple[str, KnowledgeEntry]] = []
            for topic in self.list_topics():
                _, doc = self._load_or_init(topic)
                for entry in doc.entries:
                    if entry.status != "deprecated":
                        items.append((topic, entry))
            return items

    def as_tool_handlers(self) -> dict[str, Callable[[dict[str, Any]], dict[str, Any]]]:
        return {
            "search_experience": lambda args: self.search(
                query=str(args["query"]),
                limit=int(args.get("limit", 6)),
            ),
            "read_experience": lambda args: self.read_topic(
                topic=str(args["topic"]),
            ),
            "propose_experience": lambda args: self.propose(
                topic=str(args["topic"]),
                title=str(args["title"]),
                lesson=str(args["lesson"]),
                scope=str(args.get("scope", "universal")),
                initial_status=(
                    "hypothesis"
                    if str(args.get("initial_status", "candidate")) == "hypothesis"
                    else "candidate"
                ),
            ),
            "revise_experience": lambda args: self.revise(
                topic=str(args["topic"]),
                entry_id=str(args["entry_id"]),
                lesson=str(args.get("lesson", "")),
            ),
        }
