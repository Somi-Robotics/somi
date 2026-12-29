"""Rebuild body history from measured, attributable receipts. No control authority."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Callable, Iterable
from math import dist, floor
from pathlib import Path
from statistics import median
from typing import Any

from somi.contracts.observation import XYZ
from somi.contracts.skill import MotionSkill, PerformanceKey, PerformanceSample, SpeedAdvice
from somi.core.audit import AuditEvent
from somi.core.errors import ConfigError


def region(point: XYZ) -> tuple[int, ...]:
    return tuple(floor(v * 10) for v in point)


def recent_errors(
    samples: Iterable[PerformanceSample], profile: PerformanceKey, run: str
) -> dict[tuple[int, ...], dict[str, float]]:
    """One worst residual per run and 10 cm target cell. Preserve journal order."""
    cells: dict[tuple[int, ...], dict[str, float]] = {}
    for sample in samples:
        if sample.profile != profile or sample.run_id == run:
            continue
        runs = cells.setdefault(region(sample.target), {})
        runs[sample.run_id] = max(
            runs.get(sample.run_id, 0.0), dist(sample.measured, sample.target)
        )
        if len(runs) > 5:
            del runs[next(iter(runs))]
    return cells


class BodyHistory:
    def __call__(self, space: Path) -> dict[str, Any]:
        return history(space)

    @staticmethod
    def speed_policy(
        samples: Iterable[PerformanceSample], profile: PerformanceKey, run: str, skill: MotionSkill
    ) -> Callable[[XYZ], SpeedAdvice]:
        cells = recent_errors(samples, profile, run)

        def recommend(target: XYZ) -> SpeedAdvice:
            errors = cells.get(region(target), {})
            typical = median(errors.values()) if errors else None
            speed = skill.speed_scale
            if len(errors) >= 3 and typical is not None and typical >= 0.75 * skill.tolerance_m:
                speed = max(0.05, speed * 0.5)
            return SpeedAdvice(speed=speed, runs=tuple(errors), median_m=typical)

        return recommend


def service() -> BodyHistory:
    return BodyHistory()


def history(space: Path) -> dict[str, Any]:
    """Summarize accepted measurements, not controller accuracy guarantees."""
    profiles: dict[tuple[str, str, str], dict[str, Any]] = {}
    seen = set()
    skipped = duplicates = 0
    if not space.is_dir():
        raise ConfigError("Unknown workspace / 工作空间不存在")
    for path in sorted(space.rglob("audit/*.jsonl")):
        if path.is_symlink() or path.parent.is_symlink() or path.name == "runs.jsonl":
            continue
        with path.open("rb") as f:
            for line in f:
                try:
                    e = AuditEvent.model_validate_json(line)
                except ValueError:
                    skipped += 1
                    continue
                if e.event_type != "peer_observation" and (
                    e.event_type != "tool_call" or e.tool not in ("move_to_pose", "set_gripper")
                ):
                    continue
                if not (e.robot_id and e.world_id and e.embodiment_id and e.action_id and e.run_id):
                    skipped += 1
                    continue
                body = (e.world_id, e.robot_id, e.embodiment_id)
                key = (body, e.run_id, e.event_type, e.action_id)
                if key in seen:
                    duplicates += 1
                    continue
                seen.add(key)
                profile = profiles.setdefault(
                    body,
                    dict(
                        world_id=e.world_id,
                        robot_id=e.robot_id,
                        embodiment=e.embodiment_id,
                        regions=defaultdict(list),
                        peers=defaultdict(list),
                        daily=defaultdict(list),
                        confirmed=0,
                        tip_only_receipts=0,
                        rejected=0,
                        unconfirmed=0,
                        errors=0,
                        unmeasured=0,
                    ),
                )
                if e.tip_only and e.outcome == "ok":
                    profile["tip_only_receipts"] += 1
                if e.outcome == "rejected":
                    profile["rejected"] += 1
                elif e.outcome != "ok":
                    profile["errors"] += 1
                elif e.event_type == "peer_observation" and e.peer_residual_m is not None:
                    fields = tuple(
                        e.args.get(k)
                        for k in (
                            "observer",
                            "sensor",
                            "subject",
                            "calibration",
                            "body_calibration",
                        )
                    )
                    if all(isinstance(k, str) and k for k in fields):
                        profile["peers"][fields].append(e.peer_residual_m * 1000)
                    else:
                        skipped += 1
                elif e.tool == "move_to_pose":
                    target: list[Any] = [e.args.get(k) for k in "xyz"]
                    if e.reached_pos_m is None or not all(
                        type(v) in (float, int) and abs(v) < 1e6
                        for v in [*target, *e.reached_pos_m]
                    ):
                        profile["unmeasured"] += 1
                        continue
                    cell = tuple(math.floor(float(v) * 10) for v in target)
                    error_mm = math.dist(target, e.reached_pos_m) * 1000
                    profile["regions"][cell].append(error_mm)
                    profile["daily"][e.timestamp[:10]].append(error_mm)
                elif e.tool == "set_gripper" and e.args.get("state") == "close":
                    if e.grasp_confirmed is None:
                        profile["unmeasured"] += 1
                    else:
                        profile["confirmed" if e.grasp_confirmed else "unconfirmed"] += 1
    for profile in profiles.values():
        profile["daily"] = [
            dict(day=day, **summary(values)) for day, values in sorted(profile["daily"].items())
        ]
        profile["regions"] = [
            dict(cell_xyz=cell, **summary(values))
            for cell, values in sorted(profile["regions"].items())
        ]
        profile["peers"] = [
            dict(
                observer=k[0],
                sensor=k[1],
                subject=k[2],
                calibration=k[3],
                body_calibration=k[4],
                **summary(values),
            )
            for k, values in sorted(profile["peers"].items())
        ]
    return dict(
        protocol="body_history/v1",
        frame="base_link",
        cell_m=0.1,
        profiles=list(profiles.values()),
        duplicates=duplicates,
        skipped=skipped,
    )


def summary(values: list[float]) -> dict[str, int | float]:
    return dict(
        samples=len(values),
        mean_mm=round(math.fsum(values) / len(values), 4),
        max_mm=round(max(values), 4),
    )
