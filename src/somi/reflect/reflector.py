"""Experience reflection, review (draft -> reviewed) and same-body cache replay."""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from somi.arbiter.arbiter import Arbiter, Priority
from somi.core.errors import SomiError
from somi.memory.store import ExperienceMeta, ExperienceNote, MemoryStore


def _task_key(task: str) -> str:
    return re.sub(r"\s+", " ", task.strip().lower())


def _cache_file(space_dir: Path, task: str) -> Path:
    slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "_", task.strip()).strip("_")[:40] or "task"
    return space_dir / "experience" / "cache" / f"{slug}.json"


@dataclass
class ReplayResult:
    hit: bool
    steps_executed: int = 0
    elapsed_s: float = 0.0
    llm_calls: int = 0
    reason: str = ""
    results: list[dict[str, Any]] = field(default_factory=list)


def reflect_and_save(
    *,
    task: str,
    embodiment_id: str,
    tool_calls: list[dict[str, Any]],
    space_dir: Path,
    human_corrections: list[str] | None = None,
    summary: str = "",
) -> Path:
    """Distill a run (+ optional human corrections) into a draft experience and step cache."""
    store = MemoryStore(space_dir)
    ok_calls = [c for c in tool_calls if c.get("payload", {}).get("ok")]
    used_tools = list(dict.fromkeys(str(c["tool"]) for c in ok_calls))

    lines: list[str] = []
    if summary:
        lines.append(f"- Summary: {summary}")
    for corr in human_corrections or []:
        lines.append(f"- Human correction: {corr}")
    for c in ok_calls:
        lines.append(f"- `{c['tool']}({c['args']})`")

    note = ExperienceNote(
        meta=ExperienceMeta(
            schema_id="somi.experience/v1",
            task=task,
            status="draft",
            embodiment_id=embodiment_id,
            used_tools=used_tools,
            outcome="success" if ok_calls else "partial",
        ),
        body="\n".join(lines) or "- No tool calls recorded.",
    )
    note_path = store.save_experience(note)

    if ok_calls:
        cpath = _cache_file(space_dir, task)
        cpath.parent.mkdir(parents=True, exist_ok=True)
        cache_data = {
            "task": task,
            "embodiment_id": embodiment_id,
            "note_file": note_path.name,
            "steps": [{"tool": c["tool"], "args": c["args"]} for c in ok_calls],
        }
        cpath.write_text(json.dumps(cache_data, ensure_ascii=False, indent=2), encoding="utf-8")

    return note_path


def approve_experience(note_path: Path) -> ExperienceNote:
    """Promote an experience note from ``draft`` to ``reviewed``."""
    note = ExperienceNote.from_markdown(note_path.read_text(encoding="utf-8"), path=note_path)
    updated_meta = note.meta.model_copy(update={"status": "reviewed"})
    updated = ExperienceNote(meta=updated_meta, body=note.body, path=note_path)
    note_path.write_text(updated.to_markdown(), encoding="utf-8")
    return updated


def try_replay_cached(
    task: str,
    *,
    embodiment_id: str,
    space_dir: Path,
    arbiter: Arbiter,
) -> ReplayResult:
    """Replay a reviewed same-body experience cache without calling the LLM.

    Falls back cleanly (``hit=False``) if no reviewed same-body cache exists
    or if any Guard/Arbiter/backend check fails.
    """
    store = MemoryStore(space_dir)
    key = _task_key(task)
    reviewed = [
        n
        for n in store.list_experiences()
        if n.meta.status == "reviewed"
        and n.meta.embodiment_id == embodiment_id
        and _task_key(n.meta.task) == key
    ]
    if not reviewed:
        return ReplayResult(hit=False, reason="no reviewed same-body experience")

    cpath = _cache_file(space_dir, task)
    if not cpath.is_file():
        return ReplayResult(hit=False, reason="no cached steps file")

    cache_data: dict[str, Any] = json.loads(cpath.read_text(encoding="utf-8"))
    if cache_data.get("embodiment_id") != embodiment_id:
        return ReplayResult(hit=False, reason="embodiment_id mismatch")

    steps: list[dict[str, Any]] = cache_data.get("steps", [])
    t0 = time.perf_counter()
    results: list[dict[str, Any]] = []
    for step in steps:
        try:
            res = arbiter.dispatch(
                str(step["tool"]),
                dict(step.get("args", {})),
                actor="cache",
                priority=Priority.CACHE,
            )
            results.append({"tool": step["tool"], "args": step.get("args", {}), "result": res})
        except SomiError as exc:
            return ReplayResult(
                hit=False,
                steps_executed=len(results),
                elapsed_s=round(time.perf_counter() - t0, 3),
                reason=f"cache step failed ({exc.code}: {exc.message}); falling back to Brain",
                results=results,
            )

    return ReplayResult(
        hit=True,
        steps_executed=len(results),
        elapsed_s=round(time.perf_counter() - t0, 3),
        llm_calls=0,
        results=results,
    )
