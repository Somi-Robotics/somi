"""Append-only local task checkpoints. A recovered run never replays an action."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from time import monotonic_ns, time_ns
from typing import Any

from somi.contracts.evaluation import Evaluation
from somi.core.errors import PluginError
from somi.core.identity import RunIds
from somi.core.timeline import CLOCK_DOMAIN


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
        if not evidence:
            verdict = Evaluation("unverified", ("missing_evidence",))
        self._append(
            verdict.status, model=model, robot=robot, reasons=verdict.reasons, evidence=evidence
        )
