"""Offline benchmark and GUI for the local-frame plate scene."""

from __future__ import annotations

import json
import math
from contextlib import closing
from pathlib import Path
from tempfile import mkdtemp
from typing import Any

from somi.contracts.evaluation import evaluate, require_all
from somi.core.errors import ConfigError, SomiError
from somi.core.identity import RunIds
from somi.core.runtime.tasks import Task
from somi.core.workspace.files import atomic_write
from somi.plugins.demos.platform_handover import Transfer
from somi.plugins.demos.platform_score import PlatformJudge
from somi.plugins.scenes.dual_handover.world import HandoverLayout, build_dual_vx300s_runtimes


def trial(
    root: Path,
    right_deg: float,
    plate_deg: float,
    *,
    gui: bool = False,
    hold_seconds: float | None = None,
) -> dict[str, Any]:
    layout = HandoverLayout(platform_yaw=math.radians(plate_deg), right_yaw=math.radians(right_deg))
    with closing(build_dual_vx300s_runtimes(root, layout=layout, gui=gui)) as pair:
        ids = RunIds(robot_id="coordinator", world_id=pair.router.world_id)
        journal = Task(root / "audit", ids)
        controller = Transfer(pair.router, pair.world.zones, ids)
        judge = PlatformJudge(pair.world)
        pair.world.tick_observer = judge.observe
        row = dict[str, Any](
            ids=ids.model_dump(), right_deg=right_deg, plate_deg=plate_deg, events=controller.events
        )
        try:
            with (
                pair.bus.leases.reserve(
                    ids.run_id,
                    {
                        "body/arm_left": "exclusive",
                        "body/arm_right": "exclusive",
                        "object/red_cube": "exclusive",
                        "zone/transfer_plate": "exclusive",
                    },
                    60_000_000_000,
                ),
                pair.arm_left.arbiter.task_context(ids.task_id, ids.run_id),
                pair.arm_right.arbiter.task_context(ids.task_id, ids.run_id),
            ):
                controller.execute()
        except (SomiError, ValueError) as exc:
            row["error"] = str(exc)
            journal.interrupt(type(exc).__name__)
        row.update(judge.score())
        row["registration"] = judge.registration(controller.events, layout)
        checks = {
            **row["checks"],
            "registration": row["registration"]["passed"],
            "execution": "error" not in row,
        }
        verdict = evaluate(checks, require_all)
        row.update(passed=verdict.status == "passed", failed=list(verdict.reasons))
        if journal.state == "running":
            journal.finish(verdict, model=None, robot=None, evidence=checks)
        if gui:
            print(row.get("error") or row["evaluation"], flush=True)
            pair.world.hold_viewer(hold_seconds)
        return row


def run(
    *,
    output: Path,
    runs: int = 1,
    fixed: bool = False,
    llm: bool = False,
    compare: bool = False,
    gui: bool = False,
    hold_seconds: float | None = None,
    seed: int = 0,
    **_: Any,
) -> int:
    if llm or compare or seed:
        raise ConfigError("Local platform protocol uses fixed cases without a model / 固定离线工况")
    output.mkdir(exist_ok=True, parents=True)
    root = Path(mkdtemp(dir=output, prefix="plate-"))
    path = root / "report.json"
    print(f"Report / 报告  {path}", flush=True)
    cases = [(0, 0)] if fixed or gui else [(0, 0), (10, -5), (-10, 5)]
    rows: list[dict[str, Any]] = []
    for right, plate in cases * runs:
        row = trial(root / str(len(rows)), right, plate, gui=gui, hold_seconds=hold_seconds)
        rows.append(row)
        print(
            f"right={right}° plate={plate}° xy={row['xy_mm']:.2f} mm",
            "PASS" if row["passed"] else ("FAIL", row["failed"], row.get("error")),
            flush=True,
        )
        atomic_write(
            path,
            json.dumps(
                dict(protocol="local_handover/v1", planned=len(cases) * runs, rows=rows),
                indent=2,
                allow_nan=False,
            ),
        )
    return 0 if rows and all(r["passed"] for r in rows) else 1
