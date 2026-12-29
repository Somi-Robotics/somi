"""Bounded, snapshot-relative waypoint control for trusted local callers."""

from __future__ import annotations

from collections.abc import Callable
from hashlib import sha256
from math import ceil, cos, dist, hypot, isfinite, sin
from threading import Event
from time import monotonic
from typing import TYPE_CHECKING, Any

from somi.common.spatial import Transform
from somi.contracts.evaluation import evaluate
from somi.contracts.observation import XYZ
from somi.contracts.skill import MotionSkill, PerformanceKey, PerformanceSample, SpeedAdvice
from somi.contracts.spatial import Displacement
from somi.core.errors import PluginError
from somi.core.identity import RunIds
from somi.core.runtime.tasks import Task

if TYPE_CHECKING:
    from somi.core.runtime.assembly import SomiRuntime


class MotionController:
    def __init__(self, runtime: SomiRuntime):
        self.rt = runtime

    def profile(self, name: str) -> PerformanceKey:
        skill = self.rt.skills.current(name)
        robot = self.rt.identity.robot
        return PerformanceKey(
            robot_id=robot.robot_id,
            world_id=robot.world_id,
            controller="waypoint/v1",
            recipe=name,
            recipe_digest=sha256(
                skill.model_dump_json(
                    exclude=set() if skill.history_speed else {"history_speed"}
                ).encode()
            ).hexdigest(),
            revision=skill.revision,
            embodiment=skill.embodiment,
            payload=skill.payload,
            calibration=skill.calibration,
        )

    def performance(self, name: str) -> dict[str, int | float | None]:
        """Recover measurements only after the host has bound a reviewed revision."""
        key = self.profile(name)
        if key.embodiment != self.rt.backend.embodiment_id:
            raise PluginError("Unbound embodiment")
        for sample in Task.feedback(self.rt.space_dir / "audit", key):
            self.rt.skills.record(sample)
        return self.rt.skills.distribution(key)

    def _bind(self, skill: MotionSkill) -> None:
        """Validate the reviewed recipe against the actual tool contracts."""
        rt = self.rt
        required = {"get_body_state": True, "check_reachability": True, "move_to_pose": False}
        if (
            set(skill.capabilities) != required.keys()
            or len(skill.capabilities) != len(required)
            or rt.body_profile.identity.embodiment_id != skill.embodiment
            or rt.body_profile.structure.base_frame != "base_link"
        ):
            raise PluginError("Unbound motion contract")
        for name, read_only in required.items():
            spec = rt.registry.get_tool(name)
            if spec.safety.read_only != read_only:
                raise PluginError("Motion contract access mismatch", tool=name)
            if name == "get_body_state":
                continue
            for axis in "xyz":
                param = spec.params.get(axis)
                if (
                    not param
                    or param.type != "float"
                    or param.frame != "base_link"
                    or param.unit != "m"
                ):
                    raise PluginError("Invalid motion coordinates", tool=name)
            if "speed_scale" not in spec.params:
                raise PluginError("Missing speed control", tool=name)
            if skill.axes != "base_link":
                yaw = spec.params.get("yaw_rad")
                if not yaw or yaw.unit != "rad" or yaw.frame != "base_link":
                    raise PluginError("Orientation control unavailable", tool=name)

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
        self._bind(skill)
        profile = self.profile(name)
        if rt.skills.current(name) != skill:
            raise PluginError("Skill changed during binding")
        if (skill.requires_interlock or skill.requires_grasp) and interlock is None:
            raise PluginError("Missing required interlock")
        arb = rt.arbiter
        token = arb.token
        recommend: Callable[[XYZ], SpeedAdvice] | None = None
        if skill.history_speed:
            if (
                not rt.builtin_simulation
                or holding
                or skill.embodiment
                not in {
                    "sim_tabletop_cartesian_v1",
                    "sim_arm6dof_v1",
                    "sim_vx300s_v1",
                }
            ):
                raise PluginError("Historical speed adjustment requires unloaded simulation")
            if skill.speed_scale > rt.charter.limits.max_speed_scale:
                raise PluginError("Nominal skill speed exceeds charter")
            with rt.catalog.open_service("body_history", rt.space_dir) as service:
                recommend = service.provider.speed_policy(
                    Task.feedback(rt.space_dir / "audit", profile), profile, ids.run_id, skill
                )
                if not callable(recommend):
                    raise PluginError("Missing speed policy")
        deadline = monotonic() + skill.timeout_s

        def check() -> None:
            arb.ensure_active(token)
            rt.leases.check(ids.run_id)
            if (
                monotonic() >= deadline
                or (cancel and cancel.is_set())
                or rt.skills.current(name) != skill
                or (interlock is not None and interlock() is not True)
            ):
                raise PluginError("Controller interrupted")

        seq = arb.action_seq

        def call(tool: str, args: dict[str, Any]) -> dict[str, Any]:
            nonlocal seq
            check()
            result = arb.dispatch(
                tool,
                args,
                actor="controller",
                token=token,
                expected_seq=seq,
                watchdog=check,
                path_margin_m=skill.uncertainty_m,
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
            return (x, y, z), {**ee, "action_id": state["action_id"]}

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
                    yaw = ee.get("gripper_yaw_rad")
                    if skill.axes == "tool_link":
                        if yaw is None or "rotation_base_tool" not in ee:
                            raise PluginError("Missing tool orientation")
                        transform = Transform(
                            "tool_link", "base_link", start, ee["rotation_base_tool"]
                        )
                        dx, dy, dz = transform.vector(
                            Displacement(axes="tool_link", delta=offset)
                        ).delta
                    elif skill.axes == "gripper_yaw":
                        if yaw is None:
                            raise PluginError("Missing gripper yaw")
                        dx, dy = cos(yaw) * dx - sin(yaw) * dy, sin(yaw) * dx + cos(yaw) * dy
                    task.checkpoint(
                        "snapshot",
                        skill=skill.model_dump(),
                        start=start,
                        delta=[dx, dy, dz],
                        input_offset=offset,
                        orientation=ee.get("rotation_base_tool"),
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
                        if skill.axes in ("gripper_yaw", "tool_link") and yaw is not None:
                            args["yaw_rad"] = yaw
                        advice = (
                            recommend(target) if recommend else SpeedAdvice(speed=skill.speed_scale)
                        )
                        speed = advice.speed
                        if not isfinite(speed) or not 0.05 <= speed <= skill.speed_scale:
                            raise PluginError("Speed recommendation outside approved limits")
                        remaining = dist(actual, target)
                        attempts = 1 if holding else 1 + skill.free_space_corrections
                        for attempt in range(attempts):
                            rt.guard.check_path(
                                list(actual), args, "controller", margin=skill.uncertainty_m
                            )
                            args["speed_scale"] = speed
                            preview = call("check_reachability", args)
                            if (
                                preview.get("feasible") is not True
                                or preview.get("body_seq") != seq
                            ):
                                raise PluginError(
                                    "Waypoint infeasible", reason=preview.get("failure_kind")
                                )
                            task.checkpoint(
                                "preflight",
                                waypoint=i,
                                attempt=attempt,
                                action_id=preview["action_id"],
                                prediction=preview["prediction"],
                                speed_scale=speed,
                                nominal_speed_scale=skill.speed_scale,
                                history_runs=list(advice.runs),
                                history_median_m=advice.median_m,
                            )
                            call("move_to_pose", args)
                            actual, feedback = observe()
                            sample = PerformanceSample(
                                run_id=ids.run_id,
                                profile=profile,
                                action_id=feedback["action_id"],
                                tolerance_m=skill.tolerance_m,
                                target=target,
                                measured=actual,
                            )
                            task.checkpoint(
                                "feedback", waypoint=i, attempt=attempt, **sample.model_dump()
                            )
                            rt.skills.record(sample)
                            residual = dist(actual, target)
                            if residual <= skill.tolerance_m:
                                break
                            if residual >= remaining:
                                raise PluginError("No tracking progress")
                            remaining = residual
                        else:
                            raise PluginError("Tracking error")
            except BaseException as exc:
                if token.is_set() or (cancel and cancel.is_set()):
                    task.cancel(type(exc).__name__)
                else:
                    task.interrupt(type(exc).__name__)
                raise
            task.finish(evaluate({}, None), model=None, robot=True, evidence={"measured": actual})
            return actual
