"""Offline Cartesian pick-and-place regression with a separate final-state check."""

from __future__ import annotations

import json
import random
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from tempfile import mkdtemp
from typing import Any

import mujoco
import numpy as np

from somi.core.errors import ConfigError, SomiError
from somi.core.runtime.assembly import SomiRuntime
from somi.core.workspace.files import atomic_write
from somi.plugins.drivers.mujoco_tabletop.driver import MuJoCoTabletopBackend
from somi.plugins.simulators.mujoco.base import MuJoCoBaseBackend


def measure(b: MuJoCoBaseBackend) -> dict[str, Any]:
    m, d = b._model, b._data
    block = m.geom("red_cube_geom").id
    tray = m.geom("tray_base").id
    margin = float("inf")
    supported = True
    speed = angular = 0.0
    frames = round(0.3 / m.opt.timestep)
    for _ in range(frames):
        b._step()
        r = d.geom_xmat[tray].reshape(3, 3).T
        center = r @ (d.geom_xpos[block] - d.geom_xpos[tray])
        extent = abs(r @ d.geom_xmat[block].reshape(3, 3)) @ m.geom_size[block]
        margin = min(margin, float(np.min(m.geom_size[tray][:2] - abs(center[:2]) - extent[:2])))
        contacts = {
            int(g)
            for c in d.contact
            if block in c.geom and c.dist <= 0
            for g in c.geom
            if g != block
        }
        supported = supported and contacts == {tray}
        vel = d.joint("red_cube_joint").qvel
        speed = max(speed, float(np.linalg.norm(vel[:3])))
        angular = max(angular, float(np.linalg.norm(vel[3:])))
    failures = [
        name
        for name, ok in (
            ("tray_support", supported),
            ("containment", margin >= 0),
            ("linear_stability", speed < 0.005),
            ("angular_stability", angular < 0.05),
        )
        if not ok
    ]
    return dict(
        failures=failures,
        frames=frames,
        margin_mm=margin * 1000,
        supported=supported,
        speed_m_s=speed,
        angular_rad_s=angular,
        passed=not failures,
    )


def run(
    *,
    script: Callable[[SomiRuntime, str], int],
    output: Path,
    runs: int,
    seed: int,
    fixed: bool,
    llm: bool,
    compare: bool,
    **_: Any,
) -> int:
    if llm or compare:
        raise ConfigError("Offline Cartesian baseline only")
    output.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(prefix="pick-", dir=output))
    path = root / "report.json"
    print(f"Report / 报告  {path}", flush=True)
    rows: list[dict[str, Any]] = []

    def save() -> None:
        report = dict(
            protocol="manipulation/v1",
            body="cartesian",
            planned=runs,
            fixed=fixed,
            rows=rows,
            summary=dict(
                passes=sum(r["passed"] for r in rows), failures=sum(not r["passed"] for r in rows)
            ),
        )
        atomic_write(path, json.dumps(report, indent=2, allow_nan=False))

    save()
    for idx in range(runs):
        rng = random.Random(seed + idx)
        offset = [0.0, 0.0] if fixed else [rng.uniform(-0.035, 0.035) for _ in range(2)]
        row: dict[str, Any] = dict(seed=seed + idx, offset_m=offset, passed=False)
        with closing(
            SomiRuntime.build(
                space_dir=root / str(idx), body="cartesian", vision=False, brain_mode="disabled"
            )
        ) as rt:
            b = rt.backend
            if not isinstance(b, MuJoCoTabletopBackend):
                raise ConfigError("Expected built-in Cartesian backend")
            b._data.joint("red_cube_joint").qpos[:2] += offset
            mujoco.mj_forward(b._model, b._data)
            with rt.identity.run() as ids, rt.arbiter.task_context(ids.task_id, ids.run_id):
                row["ids"] = ids.model_dump()
                try:
                    rc = script(rt, "cartesian")
                    row.update(measure(b))
                    row["passed"] = row["passed"] and rc == 0
                except SomiError as exc:
                    row["error"] = type(exc).__name__
        rows.append(row)
        save()
        print(seed + idx, "PASS" if row["passed"] else "FAIL")
    return 0 if all(row["passed"] for row in rows) else 1
