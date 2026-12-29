"""Offline Cartesian tracking experiment with isolated online histories."""

import json
from contextlib import closing
from math import dist
from pathlib import Path
from random import Random
from statistics import fmean
from tempfile import mkdtemp
from time import perf_counter
from typing import Any

import mujoco

from somi.contracts.evaluation import Evaluation
from somi.contracts.skill import MotionSkill
from somi.core.errors import ConfigError, PluginError
from somi.core.runtime.assembly import SomiRuntime
from somi.core.runtime.tasks import Task
from somi.core.workspace.files import atomic_write
from somi.core.workspace.paths import home
from somi.plugins.drivers.mujoco_tabletop.driver import MuJoCoTabletopBackend

CASES = ("clean", "bias", "load", "weak")
MODES = ("normal", "adaptive", "slow")
TOL = 0.016
WARMUP = 3


def validate(skill: MotionSkill) -> tuple[str, Evaluation]:
    if skill.requires_grasp or skill.max_distance_m > 0.1 or skill.speed_scale > 0.3:
        raise ValueError("Outside simulation fixture limits")
    return "fixture-envelope-v1", Evaluation("passed")


class Probe:
    def __init__(self, rt: SomiRuntime, case: str, mode: str):
        self.rt = rt
        self.case = case
        b = rt.backend
        if not isinstance(b, MuJoCoTabletopBackend):
            raise ConfigError("Cartesian simulation required")
        self.backend = b
        m, d = b._model, b._data
        self.initial = d.qpos.copy(), d.ctrl.copy()
        aid = m.actuator("act_x").id
        if case == "bias":
            m.actuator_biasprm[aid, 0] -= 0.012 * m.actuator_gainprm[aid, 0]
        elif case == "load":
            wrist = m.body("ee_body").id
            m.body_mass[wrist] *= 2
            m.body_inertia[wrist] *= 2
            mujoco.mj_setConst(m, d)
        elif case == "weak":
            m.actuator_gainprm[aid, 0] *= 0.35
            m.actuator_biasprm[aid, 1] *= 0.35
        skill = MotionSkill(
            name="probe",
            revision=1,
            embodiment=b.embodiment_id,
            payload=case,
            calibration="sim",
            max_distance_m=0.1,
            step_m=0.1,
            tolerance_m=TOL,
            timeout_s=5,
            uncertainty_m=0.001,
            requires_grasp=False,
            history_speed=mode == "adaptive",
            speed_scale=0.15 if mode == "slow" else 0.3,
        )
        rt.skills.propose(skill, "benchmark")
        rt.skills.verify("probe", 1, reviewer="fixture-check", validate=validate)
        rt.skills.activate("probe", 1)

    def measure(self, x: float) -> dict[str, Any]:
        rt, b = self.rt, self.backend
        m, d = b._model, b._data
        mujoco.mj_resetData(m, d)
        d.qpos[:], d.ctrl[:] = self.initial
        mujoco.mj_forward(m, d)
        target = b._ee_pos().copy()
        target[0] += x
        ids = rt.identity.new_run()
        ok = True
        start = perf_counter()
        try:
            rt.controller.move(
                "probe", (x, 0.0, 0.0), ids=ids, payload=self.case, calibration="sim"
            )
        except PluginError as exc:
            if exc.message not in ("Tracking error", "No tracking progress"):
                raise
            ok = False
        wall = perf_counter() - start
        duration = d.time
        mujoco.mj_forward(m, d)
        error = dist(target, b._ee_pos())
        b._step(round(0.3 / m.opt.timestep))
        mujoco.mj_forward(m, d)
        held = dist(target, b._ee_pos())
        log = Task(rt.space_dir / "audit", ids, recover=True).history()
        decision = next(r["evidence"] for r in log if r.get("event") == "preflight")
        return dict(
            run_id=ids.run_id,
            speed=decision["speed_scale"],
            history=decision["history_runs"],
            controller_ok=ok,
            success=error <= TOL,
            error_mm=error * 1000,
            after_300ms_mm=held * 1000,
            sim_s=duration,
            wall_s=wall,
        )


def run(
    *,
    runs: int = 1,
    seed: int = 0,
    fixed: bool = False,
    output: Path | None = None,
    body: str | None = None,
    gui: bool = False,
    llm: bool = False,
    **_: Any,
) -> int:
    if gui or llm or body not in (None, "cartesian") or runs < 1:
        raise ConfigError("Offline Cartesian benchmark only / 仅支持离线笛卡尔仿真")
    parent = output or home() / "benchmarks" / "history_speed"
    parent.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(prefix="tracking-", dir=parent))
    rows: list[dict[str, Any]] = []
    warmup: list[dict[str, Any]] = []
    stats: dict[str, Any] = {}
    for case in CASES:
        prior: list[str] = []
        for i in range(-WARMUP, runs):
            x = 0.075 if fixed or i < 0 else Random(seed + i).uniform(0.06, 0.09)
            order = MODES[i % 3 :] + MODES[: i % 3]
            row: dict[str, Any] = dict(case=case, index=i, distance_m=x)
            for mode in order:
                # Fresh physical state after every trial, including quarantined misses.
                with closing(
                    SomiRuntime.build(
                        space_dir=root / case / mode,
                        robot_id="bench",
                        body="cartesian",
                        vision=False,
                        brain_mode="disabled",
                    )
                ) as rt:
                    row[mode] = Probe(rt, case, mode).measure(x)
            if set(row["adaptive"]["history"]) != set(prior[-5:]):
                raise RuntimeError("Unexpected history in tracking benchmark")
            prior.append(row["adaptive"]["run_id"])
            (warmup if i < 0 else rows).append(row)
        stats[case] = {}
        for mode in MODES:
            samples = [r[mode] for r in rows if r["case"] == case]
            stats[case][mode] = dict(
                hits=sum(s["success"] for s in samples),
                slow_runs=sum(s["speed"] < 0.3 for s in samples),
                **{
                    k: fmean(s[k] for s in samples)
                    for k in ("error_mm", "after_300ms_mm", "sim_s", "wall_s")
                },
            )
        print(case, json.dumps(stats[case]))
    report = dict(
        protocol="history-speed/v1",
        mujoco=mujoco.__version__,
        seed=seed,
        fixed=fixed,
        runs=runs,
        tolerance_m=TOL,
        planned=runs * len(CASES),
        warmup=warmup,
        rows=rows,
        summary=dict(
            passed=len(rows) == runs * len(CASES),
            criterion="complete measurements with matched history",
            cases=stats,
        ),
    )
    path = root / "report.json"
    atomic_write(path, json.dumps(report, indent=2, allow_nan=False))
    print(path)
    return 0
