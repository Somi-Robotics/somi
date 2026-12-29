"""Independent simulation judge. No code in the perception path imports this module."""

from __future__ import annotations

import math
from statistics import mean
from typing import Any

from somi.plugins.scenes.dual_handover.world import RIGHT_STATION
from somi.plugins.simulators.mujoco.world import SharedMuJoCoWorld

Row = dict[str, Any]


def score(world: SharedMuJoCoWorld, row: Row) -> None:
    with world.lock:
        if world.tick != row["tick"]:
            raise ValueError("Judge snapshot changed")
        site = world.data.site("arm_right__pinch")
        truth = [float(v) for v in RIGHT_STATION.world_to_local_pos(site.xpos)]
        axis = site.xmat.reshape(3, 3)[:, 1]
        yaw = RIGHT_STATION.world_to_local_yaw(math.atan2(axis[1], axis[0]))

    def error(point: list[float], angle: float) -> dict[str, float]:
        return {
            "mm": math.dist(truth, point) * 1000,
            "deg": abs(math.degrees(math.remainder(angle - yaw, 2 * math.pi))),
        }

    own = row["body"]
    eye = row["peer"]
    delta = math.remainder(eye["yaw_rad"] - own["yaw_rad"], 2 * math.pi)
    results = {"peer": error(eye["point"], eye["yaw_rad"])}
    for mode, bias, dyaw in (("clean", 0.0, 0.0), ("biased", 0.006, math.radians(2))):
        point = list(own["point"])
        point[0] += bias
        angle = own["yaw_rad"] + dyaw
        results[mode] = error(point, angle)
        # This counterfactual never becomes a robot state or control target.
        fused = [(a + b) / 2 for a, b in zip(point, eye["point"], strict=True)]
        results[mode + "_fused"] = error(fused, angle + (delta - dyaw) / 2)
    row["errors"] = results
    row["within_limits"] = all(v["mm"] <= 10 and v["deg"] <= 5 for v in results.values())


REQUIRED_CONTROLS = frozenset(
    {
        "wrong_arm",
        "wrong_source",
        "expired",
        "wrong_tick",
        "calibration",
        "conflict",
        "revoked",
        "forwarded",
        "unknown_error",
        "clock",
        "run",
        "orientation",
        "occluded",
        "duplicate_marker",
        "missing_depth",
    }
)


def summarize(rows: list[Row], planned: int) -> Row:
    if planned < 1 or len(rows) > planned:
        raise ValueError("Invalid sample count")
    valid = [r for r in rows if "errors" in r]
    bad = [(r["index"], k) for r in valid for k, v in r["controls"].items() if v == "accepted"]
    return dict(
        planned=planned,
        attempted=len(rows),
        valid=len(valid),
        coverage=len(valid) / planned,
        rejected=[(r["index"], r["reason"]) for r in rows if "errors" not in r],
        false_accepts=bad,
        controls={
            k: sum(k in r["controls"] for r in valid)
            for k in sorted({k for r in valid for k in r["controls"]})
        },
        mean_errors={
            mode: {unit: mean(r["errors"][mode][unit] for r in valid) for unit in ("mm", "deg")}
            for mode in valid[0]["errors"]
        }
        if valid
        else {},
        passed=(
            len(rows) == planned
            and len(valid) >= 0.8 * planned
            and not bad
            and all(r["within_limits"] and REQUIRED_CONTROLS.issubset(r["controls"]) for r in valid)
        ),
    )
