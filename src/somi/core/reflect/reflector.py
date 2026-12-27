"""Experience reflection, review (draft -> reviewed) and same-body cache replay."""

from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from threading import Event
from typing import Any

from somi.contracts.control import Priority
from somi.contracts.note import ExperienceMeta, ExperienceNote
from somi.core.errors import SomiError
from somi.core.files import atomic_write
from somi.core.identity import IdentityScope, RobotIdentity, RunIds
from somi.core.memory.store import MemoryStore
from somi.safety.arbiter.arbiter import Arbiter

# Only physical actions and read-only sensors may be replayed. Unknown tools fail closed.
_MOTION = {"move_to_pose", "set_gripper"}
_REPLAYABLE = _MOTION | {
    "get_scene_objects",
    "detect_objects_vision",
    "get_body_state",
    "check_reachability",
}
_KNOWLEDGE = {"search_experience", "read_experience", "propose_experience", "revise_experience"}


def replayable(steps: list[dict[str, Any]]) -> bool:
    if any(
        not isinstance(s.get("tool"), str) or not isinstance(s.get("args"), dict) for s in steps
    ):
        return False
    names = {s.get("tool") for s in steps}
    if not names <= _REPLAYABLE or not names.intersection(_MOTION):
        return False
    return "set_gripper" not in names or bool(
        steps[0].get("positions") and steps[-1].get("positions")
    )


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


def _log_run(space_dir: Path, ids: RunIds, **fields: Any) -> str:
    trace = {
        **ids.model_dump(),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "task_outcome": "unverified",
        **fields,
    }
    log = space_dir / "audit" / "runs.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("a", encoding="utf-8") as f:
        f.write(json.dumps(trace, ensure_ascii=False) + "\n")
    return ids.run_id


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
    ids: RunIds | None = None,
) -> Path:
    """Log a run and return its trajectory draft path, or the audit path if ineligible.

    Without cache_dir preserve legacy standalone note storage.
    """
    store = MemoryStore(space_dir, exp_dir=cache_dir)
    ok_calls = [c for c in tool_calls if c.get("payload", {}).get("ok")]
    used_tools = list(dict.fromkeys(str(c["tool"]) for c in ok_calls))

    lines: list[str] = []
    if summary:
        lines.append(f"- Summary: {summary}")
    for corr in human_corrections or []:
        lines.append(f"- Human correction: {corr}")
    error_count = len(tool_calls) - len(ok_calls)
    if cache_dir is not None:
        # A tool error and an incomplete plan are not independent task verdicts.
        ids = ids or IdentityScope(RobotIdentity.load(space_dir, embodiment_id)).current
        run_id = _log_run(
            space_dir,
            ids,
            source="manual" if human_corrections and not tool_calls else "brain",
            task=task,
            embodiment_id=embodiment_id,
            planner_completed=completed,
            tool_errors=error_count,
            calls=tool_calls,
            human_corrections=human_corrections or [],
            summary=summary,
        )
        lines.insert(0, f"- Run: {run_id}")
    lines.append(f"- Planner completed: {completed}; tool errors: {error_count}; task unverified")
    steps = []
    for c in tool_calls:
        if not c.get("payload", {}).get("ok"):
            lines.append(f"- Failed: {c['tool']} {c['payload'].get('error', '')}")
            continue
        if c["tool"] in _KNOWLEDGE:
            continue
        step = {"tool": c["tool"], "args": c["args"]}
        objects = c["payload"].get("result", {}).get("objects")
        if objects:
            step["positions"] = {k: v["pos_m"] for k, v in objects.items() if "pos_m" in v}
        steps.append(step)
        lines.append(f"- `{c['tool']}({c['args']})`")

    if not completed or error_count or not allow_replay or not replayable(steps):
        steps = []
    if cache_dir is not None and not steps:
        return space_dir / "audit" / "runs.jsonl"
    note = ExperienceNote(
        meta=ExperienceMeta(
            **(ids.model_dump() if ids else {}),
            schema_id="somi.experience/v1",
            task=task,
            status="draft",
            embodiment_id=embodiment_id,
            used_tools=used_tools,
            outcome="partial",
            steps=steps,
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
    with arbiter.identity.ensure_run():
        token = token or arbiter.token
        arbiter.ensure_active(token)
        notes = MemoryStore(space_dir, exp_dir=cache_dir).list_experiences()
        if cache_dir is not None:
            notes = [*MemoryStore(space_dir).list_experiences(), *notes]
        matches = [
            n
            for n in notes
            if n.meta.embodiment_id == embodiment_id
            and arbiter.identity.robot.matches_cache(n.meta.robot_id, n.meta.world_id)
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
        if not replayable(steps):
            return ReplayResult(False, reason="unsupported steps or missing observations")
        t0 = time.perf_counter()
        results: list[dict[str, Any]] = []

        def finish(hit: bool, reason: str = "") -> ReplayResult:
            if cache_dir is not None:
                _log_run(
                    space_dir,
                    arbiter.identity.current,
                    source="cache",
                    task=task,
                    embodiment_id=embodiment_id,
                    cache_hit=hit,
                    reason=reason,
                    calls=results,
                )
            return ReplayResult(
                hit,
                len(results),
                round(time.perf_counter() - t0, 3),
                reason=reason,
                results=results,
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
            if step["tool"] == "check_reachability" and not res.get("reachable"):
                return finish(False, "target unreachable")
            if "positions" in step and not matches_scene(step["positions"], res):
                return finish(False, "scene differs from reviewed observation")
        return finish(True)
