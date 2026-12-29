"""Append-only local task checkpoints. A recovered run never replays an action."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from time import monotonic_ns, time_ns
from typing import Any

from somi.contracts.evaluation import Evaluation
from somi.contracts.skill import PerformanceKey, PerformanceSample
from somi.contracts.task import RecoverySnapshot, TaskPlan
from somi.core.errors import PluginError
from somi.core.events.timeline import CLOCK_DOMAIN
from somi.core.identity import RunIds


class Task:
    def __init__(self, root: Path, ids: RunIds, *, recover: bool = False):
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "tasks.sqlite3"
        self.ids = ids
        self.revision = 0
        self.state = "new"
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS events(
                run TEXT, seq INTEGER, state TEXT, data TEXT, PRIMARY KEY(run,seq))""")
        if recover:
            history = self.history()
            if not history or history[-1]["ids"] != ids.model_dump():
                raise ValueError("Unknown run")
            self.revision = len(history)
            self.state = history[-1]["state"]
            if self.state == "running":
                self.interrupt("restart")
        else:
            try:
                self._append("running", event="start")
            except sqlite3.IntegrityError as exc:
                raise PluginError(
                    "Existing run, inspect checkpoints before replanning", run_id=ids.run_id
                ) from exc

    @staticmethod
    def feedback(root: Path, key: PerformanceKey) -> Iterator[PerformanceSample]:
        """Read measurements from the local journal without reopening any task."""
        path = root / "tasks.sqlite3"
        if not path.is_file():
            return
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            for run, raw in db.execute(
                "SELECT run,data FROM events WHERE state='running' ORDER BY rowid"
            ):
                row = json.loads(raw)
                if row.get("event") != "feedback":
                    continue
                ids = row["ids"]
                data = row["evidence"]
                if (
                    ids["robot_id"] != key.robot_id
                    or ids["world_id"] != key.world_id
                    or ids["run_id"] != run
                    or data.get("run_id") != run
                    or data.get("profile") != key.model_dump()
                ):
                    continue
                yield PerformanceSample.model_validate(
                    {k: v for k, v in data.items() if k not in ("waypoint", "attempt")}
                )

    def history(self) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self.path)) as db:
            return [
                json.loads(r[0])
                for r in db.execute(
                    "SELECT data FROM events WHERE run=? ORDER BY seq", (self.ids.run_id,)
                )
            ]

    def _append(self, state: str, **data: Any) -> None:
        row = dict(
            ids=self.ids.model_dump(),
            state=state,
            domain=CLOCK_DOMAIN,
            wall_ns=time_ns(),
            monotonic_ns=monotonic_ns(),
            **data,
        )
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "INSERT INTO events VALUES(?,?,?,?)",
                (self.ids.run_id, self.revision + 1, state, json.dumps(row, allow_nan=False)),
            )
        self.state = state
        self.revision += 1

    def _running(self) -> None:
        if self.state != "running":
            raise ValueError("Task is not running")

    def checkpoint(self, step: str, **evidence: Any) -> None:
        self._running()
        self._append("running", event=step, evidence=evidence)

    def interrupt(self, reason: str) -> None:
        self._running()
        self._append("interrupted", reason=reason)

    def cancel(self, reason: str) -> None:
        if self.state not in ("running", "interrupted"):
            raise ValueError("Task already terminal")
        self._append("cancelled", reason=reason)

    def reassess(
        self, observe: Callable[[], dict[str, Any]], authorize: Callable[[dict[str, Any]], bool]
    ) -> None:
        if self.state != "interrupted":
            raise ValueError("Task is not interrupted")
        if self.plan is not None:
            raise ValueError("Planned tasks require a versioned inspection")
        snapshot = observe()
        if not snapshot or authorize(snapshot) is not True:
            raise ValueError("Replan denied")
        self._append("running", event="replan", evidence=snapshot)

    def finish(
        self,
        verdict: Evaluation,
        *,
        model: bool | None,
        robot: bool | None,
        evidence: dict[str, Any],
    ) -> None:
        self._running()
        if self.plan and len(self.completed_steps()) != len(self.plan.steps):
            raise ValueError("Unverified subgoals")
        if not evidence:
            verdict = Evaluation("unverified", ("missing_evidence",))
        self._append(
            verdict.status, model=model, robot=robot, reasons=verdict.reasons, evidence=evidence
        )

    @property
    def plan(self) -> TaskPlan | None:
        for row in self.history():
            if row.get("kind") == "plan":
                return TaskPlan.model_validate(row["plan"])
        return None

    def propose(self, plan: TaskPlan) -> None:
        self._running()
        if self.revision != 1:
            raise ValueError("Plan must precede execution")
        self._append("running", kind="plan", plan=plan.model_dump())

    def completed_steps(self) -> set[str]:
        return {r["step"] for r in self.history() if r.get("kind") == "verified"}

    def pending(self) -> dict[str, Any] | None:
        for row in reversed(self.history()):
            if row.get("kind") in ("verified", "failed"):
                return None
            if row.get("kind") == "intent":
                return dict(row)
        return None

    def begin_step(self, key: str, owner: str, action_id: str) -> None:
        """Commit intent before dispatch. A lost receipt always leaves a pending review."""
        self._running()
        plan = self.plan
        step = next((s for s in plan.steps if s.key == key), None) if plan else None
        done = self.completed_steps()
        if not step or owner != step.owner or key in done or not done.issuperset(step.depends_on):
            raise ValueError("Blocked subgoal")
        attempts = [r for r in self.history() if r.get("kind") == "intent"]
        if (
            self.pending()
            or not action_id.strip()
            or any(r["action_id"] == action_id for r in attempts)
        ):
            raise ValueError("Action unresolved or repeated")
        if sum(r["step"] == key for r in attempts) > step.retries:
            raise ValueError("Retry budget exhausted")
        self._append("running", kind="intent", step=key, owner=owner, action_id=action_id)

    def review_step(self, action_id: str, result: Evaluation, refs: tuple[str, ...]) -> None:
        self._running()
        intent = self.pending()
        if (
            not intent
            or action_id != intent["action_id"]
            or not refs
            or not all(r.strip() for r in refs)
        ):
            raise ValueError("Missing or mismatched evidence")
        kind = {"passed": "verified", "failed": "failed", "unverified": "awaiting_review"}[
            result.status
        ]
        self._append(
            "running",
            kind=kind,
            step=intent["step"],
            action_id=action_id,
            reasons=result.reasons,
            refs=refs,
        )

    def inspect_restart(
        self,
        observe: Callable[[], RecoverySnapshot],
        authorize: Callable[[RecoverySnapshot], bool],
        *,
        max_age_ns: int,
    ) -> None:
        """Authorize review only. No action or reservation is restored."""
        plan = self.plan
        if (
            self.state != "interrupted"
            or plan is None
            or type(max_age_ns) is not int
            or max_age_ns <= 0
        ):
            raise ValueError("No recoverable plan")
        start = monotonic_ns()
        snapshot = observe()

        def current() -> bool:
            return (
                snapshot.domain == CLOCK_DOMAIN
                and snapshot.version == plan.version
                and (snapshot.task_id, snapshot.run_id, snapshot.world_id)
                == (self.ids.task_id, self.ids.run_id, self.ids.world_id)
                and start <= snapshot.sampled_ns <= monotonic_ns()
                and monotonic_ns() - snapshot.sampled_ns < max_age_ns
            )

        if (
            not current()
            or authorize(snapshot) is not True
            or not current()
            or self.state != "interrupted"
        ):
            raise ValueError("Restart inspection rejected")
        self._append("running", kind="inspection", snapshot=snapshot.model_dump())
