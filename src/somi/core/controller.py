"""Bounded, snapshot-relative waypoint control for trusted local callers."""

from __future__ import annotations

from collections.abc import Callable
from math import ceil, cos, dist, hypot, isfinite, sin
from threading import Event
from time import monotonic
from typing import TYPE_CHECKING, Any

from somi.contracts.evaluation import evaluate
from somi.contracts.observation import XYZ
from somi.contracts.skill import PerformanceSample
from somi.core.errors import PluginError
from somi.core.identity import RunIds
from somi.core.tasks import Task

if TYPE_CHECKING:
    from somi.core.runtime import SomiRuntime


class MotionController:
    def __init__(self, runtime: SomiRuntime):
        self.rt = runtime

    def move(
        self,
        name: str,
        offset: XYZ,
        *,
        ids: RunIds,
        payload: str,
        calibration: str,
        holding: str | None = None,
        cancel: Event | None = None,
        interlock: Callable[[], bool] | None = None,
    ) -> XYZ:
        rt = self.rt
        skill = rt.skills.current(name)
        length = hypot(*offset)
        if (
            len(offset) != 3
            or not isfinite(length)
            or not 0 < length <= skill.max_distance_m
            or length > skill.step_m * 1000
            or skill.embodiment != rt.backend.embodiment_id
            or skill.payload != payload
            or skill.calibration != calibration
            or skill.requires_grasp != bool(holding)
        ):
            raise ValueError("Skill outside validated conditions")
        for capability in skill.capabilities:
            rt.registry.get_tool(capability)
        arb = rt.arbiter
        token = arb.token
        deadline = monotonic() + skill.timeout_s

        def check() -> None:
            arb.ensure_active(token)
            rt.leases.check(ids.run_id)
            if (
                monotonic() >= deadline
                or (cancel and cancel.is_set())
                or rt.skills.current(name) != skill
                or (interlock and interlock() is not True)
            ):
                raise PluginError("Controller interrupted")

        seq = arb.action_seq

        def call(tool: str, args: dict[str, Any]) -> dict[str, Any]:
            nonlocal seq
            check()
            result = arb.dispatch(
                tool, args, actor="controller", token=token, expected_seq=seq, watchdog=check
            )
            seq += 1
            check()
            return result

        def observe() -> tuple[XYZ, dict[str, Any]]:
            state = call("get_body_state", {})
            ee = state["end_effector"]
            if (
                state["gripper"]["holding_object"] != holding
                or ee["frame"] != "base_link"
                or not all(map(isfinite, ee["position_m"]))
            ):
                raise PluginError("Grasp or pose feedback invalid")
            x, y, z = ee["position_m"]
            return (x, y, z), ee

        with rt.identity.run(ids=ids):
            task = Task(rt.space_dir / "audit", ids)
            try:
                with (
                    rt.leases.reserve(
                        ids.run_id,
                        {
                            f"body/{ids.robot_id}": "exclusive",
                            f"controller/{ids.robot_id}": "exclusive",
                        },
                        ceil(skill.timeout_s * 1e9),
                    ),
                    arb.task_context(ids.task_id, ids.run_id),
                ):
                    start, ee = observe()
                    dx, dy, dz = offset
                    if skill.axes == "gripper_yaw":
                        yaw = ee["gripper_yaw_rad"]
                        dx, dy = cos(yaw) * dx - sin(yaw) * dy, sin(yaw) * dx + cos(yaw) * dy
                    task.checkpoint(
                        "snapshot",
                        skill=skill.model_dump(),
                        start=start,
                        delta=[dx, dy, dz],
                        sequence=seq,
                    )
                    count = ceil(length / skill.step_m)
                    actual = start
                    for i in range(1, count + 1):
                        target = (
                            start[0] + dx * i / count,
                            start[1] + dy * i / count,
                            start[2] + dz * i / count,
                        )
                        args = dict(zip("xyz", target, strict=True))
                        if skill.axes == "gripper_yaw":
                            args["yaw_rad"] = yaw
                        rt.guard.check_path(
                            list(actual), args, "controller", margin=skill.uncertainty_m
                        )
                        if not call("check_reachability", args)["reachable"]:
                            raise PluginError("Waypoint infeasible")
                        call("move_to_pose", args)
                        actual, _ = observe()
                        sample = PerformanceSample(
                            run_id=ids.run_id,
                            embodiment=skill.embodiment,
                            payload=payload,
                            calibration=calibration,
                            target=target,
                            measured=actual,
                        )
                        rt.skills.record(sample)
                        task.checkpoint("feedback", **sample.model_dump())
                        if dist(actual, target) > skill.tolerance_m:
                            raise PluginError("Tracking error")
            except BaseException as exc:
                if token.is_set() or (cancel and cancel.is_set()):
                    task.cancel(type(exc).__name__)
                else:
                    task.interrupt(type(exc).__name__)
                raise
            task.finish(evaluate({}, None), model=None, robot=True, evidence={"measured": actual})
            return actual
