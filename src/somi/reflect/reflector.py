"""Experience reflection, review (draft -> reviewed) and same-body cache replay."""

from __future__ import annotations

import math
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event
from typing import Any

from somi.arbiter.arbiter import Arbiter, Priority
from somi.core.errors import SomiError
from somi.memory.store import ExperienceMeta, ExperienceNote, MemoryStore, atomic_write


def _task_key(task: str) -> str:
    return re.sub(r"\s+", " ", task.strip().lower())


@dataclass
class ReplayResult:
    hit: bool
    steps_executed: int = 0
    elapsed_s: float = 0.0
    llm_calls: int = 0
    reason: str = ""
    results: list[dict[str, Any]] = field(default_factory=list)

    def feedback(self) -> str:
        if not self.results:
            return ""
        return (
            f"Replay stopped: {self.reason}. Already executed: {self.results}. "
            "Inspect current state before replanning. Do not repeat completed actions."
        )


def reflect_and_save(
    *,
    task: str,
    embodiment_id: str,
    tool_calls: list[dict[str, Any]],
    space_dir: Path,
    human_corrections: list[str] | None = None,
    summary: str = "",
    completed: bool = True,
    allow_replay: bool = True,
    cache_dir: Path | None = None,
) -> Path:
    """Distill a run (+ optional human corrections) into a draft experience and step cache."""
    store = MemoryStore(space_dir, exp_dir=cache_dir)
    ok_calls = [c for c in tool_calls if c.get("payload", {}).get("ok")]
    used_tools = list(dict.fromkeys(str(c["tool"]) for c in ok_calls))

    lines: list[str] = []
    if summary:
        lines.append(f"- Summary: {summary}")
    for corr in human_corrections or []:
        lines.append(f"- Human correction: {corr}")
    failed = not completed or len(ok_calls) != len(tool_calls)
    steps = []
    for c in tool_calls:
        if not c.get("payload", {}).get("ok"):
            lines.append(f"- Failed: {c['tool']} {c['payload'].get('error', '')}")
            continue
        step = {"tool": c["tool"], "args": c["args"]}
        objects = c["payload"].get("result", {}).get("objects")
        if objects:
            step["positions"] = {k: v["pos_m"] for k, v in objects.items() if "pos_m" in v}
        steps.append(step)
        lines.append(f"- `{c['tool']}({c['args']})`")

    note = ExperienceNote(
        meta=ExperienceMeta(
            schema_id="somi.experience/v1",
            task=task,
            status="draft",
            embodiment_id=embodiment_id,
            used_tools=used_tools,
            outcome="failed" if failed else "partial",
            steps=[] if failed or not allow_replay else steps,
        ),
        body="\n".join(lines) or "- No tool calls recorded.",
    )
    return store.save_experience(note)


def approve_experience(note_path: Path) -> ExperienceNote:
    note = ExperienceNote.from_markdown(note_path.read_text(encoding="utf-8"), path=note_path)
    note.meta = note.meta.model_copy(update={"status": "reviewed"})
    note.meta = note.meta.model_copy(update={"reviewed_digest": note.digest()})
    atomic_write(note_path, note.to_markdown())
    return note


def matches_scene(expected: dict[str, Any], result: dict[str, Any]) -> bool:
    objects = result.get("objects", {})
    return (
        bool(expected)
        and expected.keys() == objects.keys()
        and all(math.dist(pos, objects[key]["pos_m"]) <= 0.02 for key, pos in expected.items())
    )


def try_replay_cached(
    task: str,
    *,
    embodiment_id: str,
    space_dir: Path,
    arbiter: Arbiter,
    token: Event | None = None,
    cache_dir: Path | None = None,
) -> ReplayResult:
    """Only replay the exact reviewed version. Old task-name caches are untrusted."""
    token = token or arbiter.token
    arbiter.ensure_active(token)
    notes = MemoryStore(space_dir, exp_dir=cache_dir).list_experiences()
    if cache_dir is not None:
        notes = [*MemoryStore(space_dir).list_experiences(), *notes]
    matches = [
        n
        for n in notes
        if n.meta.embodiment_id == embodiment_id
        and _task_key(n.meta.task) == _task_key(task)
        and n.meta.status != "draft"
    ]
    if not matches:
        return ReplayResult(False, reason="no reviewed experience")
    note = matches[-1]
    steps = note.meta.steps
    if (
        note.meta.status != "reviewed"
        or note.meta.outcome == "failed"
        or not steps
        or note.meta.reviewed_digest != note.digest()
    ):
        return ReplayResult(False, reason="missing or changed approval")
    # 抓放要求操作前后都有观察。单纯移动由后端校验到位误差。
    if any(s["tool"] == "set_gripper" for s in steps) and not (
        steps[0].get("positions") and steps[-1].get("positions")
    ):
        return ReplayResult(False, reason="missing scene checks")
    if not any(s["tool"] in ("set_gripper", "move_to_pose") for s in steps):
        return ReplayResult(False, reason="observation alone cannot complete a motion task")
    if any(s["tool"] == "stop_motion" for s in steps):
        return ReplayResult(False, reason="stopped sequence")
    t0 = time.perf_counter()
    results: list[dict[str, Any]] = []

    def finish(hit: bool, reason: str = "") -> ReplayResult:
        return ReplayResult(
            hit, len(results), round(time.perf_counter() - t0, 3), reason=reason, results=results
        )

    for step in steps:
        try:
            res = arbiter.dispatch(
                step["tool"], step["args"], actor="cache", priority=Priority.CACHE, token=token
            )
        except SomiError as exc:
            arbiter.ensure_active(token)
            return finish(False, str(exc))
        results.append({"tool": step["tool"], "args": step["args"], "result": res})
        if "positions" in step and not matches_scene(step["positions"], res):
            return finish(False, "scene differs from reviewed observation")
    return finish(True)
