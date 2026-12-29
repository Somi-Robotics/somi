"""Dual ViperX 300S mid-air handover demo over Somi's InMemoryBus."""

from __future__ import annotations

import math
import sys
import time
from contextlib import closing
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any
from uuid import uuid4

import mujoco

from somi.contracts.brain import BrainConfig
from somi.contracts.evaluation import Evaluation
from somi.contracts.observation import Observation
from somi.contracts.task import Subgoal, TaskPlan
from somi.core.runtime.evidence import EvidenceStore, ObjectRelations
from somi.core.runtime.tasks import Task
from somi.core.scheduler.leases import Mode
from somi.plugins.demos.completion import report_reason
from somi.plugins.demos.opposed_grasp import Jaw, OpposedGrasp
from somi.plugins.scenes.dual_handover.world import (
    LEFT_STATION,
    MIDAIR_HANDOVER_WORLD,
    RIGHT_STATION,
    DualVX300SSession,
    handover_session,
)


def _fold_half_pi_deg(rad: float) -> float:
    wrapped = math.atan2(math.sin(rad), math.cos(rad))
    if wrapped <= -math.pi / 2.0:
        wrapped += math.pi
    elif wrapped > math.pi / 2.0:
        wrapped -= math.pi
    return math.degrees(wrapped)


def _detect_object_local(
    session: DualVX300SSession,
    robot_id: str,
    obj_name: str,
    run: str,
    task_id: str,
    *,
    camera: str = "top_cam",
) -> dict[str, Any]:
    res = session.router.dispatch(
        f"{robot_id}__detect_objects_vision",
        {"camera": camera},
        task_id=task_id,
        bound_run_id=run,
    )
    objects = res.get("objects", {})
    if obj_name not in objects:
        raise RuntimeError(f"{robot_id} {camera} did not detect {obj_name!r} (saw {list(objects)})")
    det: dict[str, Any] = objects[obj_name]
    return det


def _block_yaw_deg(session: DualVX300SSession) -> float:
    bid = mujoco.mj_name2id(session.world.model, mujoco.mjtObj.mjOBJ_BODY, "red_cube")
    x_axis = session.world.data.xmat[bid].reshape(3, 3)[:, 0]
    return _fold_half_pi_deg(math.atan2(float(x_axis[1]), float(x_axis[0])))


def run_scripted_handover(
    session: DualVX300SSession,
    *,
    task_id: str = "task_handover_01",
    journal: Task | None = None,
    receipt_timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Reserve the block and the transfer volume for the scripted trial."""
    if journal and (
        journal.ids.task_id != task_id
        or journal.ids.world_id != session.router.world_id
        or journal.state != "running"
        or journal.revision != 1
    ):
        raise ValueError("Handover requires a fresh matching task")
    if journal:
        journal.propose(
            TaskPlan(
                version="handover/grip-v1",
                objective="Transfer red_cube in midair",
                steps=(
                    Subgoal(key="dual", owner="arm_right", target="Both grippers hold red_cube"),
                    Subgoal(
                        key="release",
                        owner="arm_left",
                        target="Only right gripper holds red_cube",
                        depends_on=("dual",),
                    ),
                ),
            )
        )
    run = journal.ids.run_id if journal else uuid4().hex
    needs: dict[str, Mode] = {
        "object/red_cube": "exclusive",
        "zone/handover": "exclusive",
        "body/arm_left": "exclusive",
        "body/arm_right": "exclusive",
    }
    try:
        with (
            session.bus.leases.reserve(run, needs, 60_000_000_000),
            session.arm_left.arbiter.task_context(task_id, run),
            session.arm_right.arbiter.task_context(task_id, run),
        ):
            return _transfer(session, task_id, run, journal, receipt_timeout_s)
    except BaseException as exc:
        if journal:
            journal.interrupt(type(exc).__name__)
        raise


def _transfer(
    session: DualVX300SSession,
    task_id: str,
    run: str,
    journal: Task | None,
    receipt_timeout_s: float,
) -> dict[str, Any]:
    """Run pure-vision aligned mid-air handover across two arms on one physics clock."""
    router = session.router
    evidence = EvidenceStore(router.world_id, "coordinator", run_id=run)
    objects = ObjectRelations(evidence, task_id)
    for arm in ("arm_left", "arm_right"):
        evidence.share(arm, "gripper", "red_cube", allow=True)

    def grip(arm: str) -> dict[str, Any]:
        state = router.dispatch(arm + "__get_body_state", {}, task_id=task_id, bound_run_id=run)
        observation = Observation(
            world=state["world_id"],
            observation_id=state["action_id"],
            task_id=task_id,
            run_id=run,
            observer=state["robot_id"],
            subject="red_cube",
            sensor="gripper",
            frame=arm + "/base_link",
            domain=state["clock_domain"],
            sequence=state["body_seq"],
            body_seq=state["body_seq"],
            sampled_ns=state["sampled_ns"],
            tick=state["tick"],
            ttl_ns=1_000_000_000,
            calibration="sim-contact",
            point=state["end_effector"]["position_m"],
            error_m=None,
            relation=("held_by", arm, state["gripper"]["holding_object"] == "red_cube"),
        )
        # The scene manifest has exactly one red block shared by the two gripper sensors.
        received = objects.observe(
            observation, sender=arm, candidates=frozenset({"transfer_block"})
        )
        if journal:
            journal.checkpoint("grip", sample=received.model_dump(), action=state["action_id"])
        return state

    t0 = time.monotonic()

    # 1. Verify neither arm can solve the full cross-station task alone.
    cube_left = _detect_object_local(session, "arm_left", "red_cube", run, task_id)
    initial_tray = _detect_object_local(session, "arm_right", "tray", run, task_id)
    tray_in_left = LEFT_STATION.world_to_local_pos(
        RIGHT_STATION.local_to_world_pos(initial_tray["pos_m"])
    )
    cube_in_right = RIGHT_STATION.world_to_local_pos(
        LEFT_STATION.local_to_world_pos(cube_left["pos_m"])
    )
    left_far = router.dispatch(
        "arm_left__check_reachability",
        {"x": float(tray_in_left[0]), "y": float(tray_in_left[1]), "z": 0.08},
        task_id=task_id,
        bound_run_id=run,
    )
    right_far = router.dispatch(
        "arm_right__check_reachability",
        {"x": float(cube_in_right[0]), "y": float(cube_in_right[1]), "z": 0.08},
        task_id=task_id,
        bound_run_id=run,
    )
    print(
        f"[check] arm_left->tray reachable={left_far['reachable']} | "
        f"arm_right->red_cube reachable={right_far['reachable']}"
    )
    if left_far["reachable"] or right_far["reachable"]:
        raise RuntimeError("Expected cross-station targets to be unreachable by a single arm")

    # 2. arm_left detects red block + PCA grasp yaw, grips left end straight.
    pick_z = float(cube_left["top_z_m"]) / 2 + 0.002
    if not 0.015 <= pick_z <= 0.05:
        raise RuntimeError("Unsupported block height")
    left_grasp_yaw = float(cube_left["grasp_yaw_rad"])
    # Parallel jaws are equivalent modulo pi, but rotating a held block by pi swaps ends.
    left_grasp_yaw %= math.pi
    plan = OpposedGrasp.plan(
        cube_left["axis_size_m"][0],
        cube_left["axis_size_m"][1],
        Jaw.measure(
            grip("arm_left"), session.arm_left.body_profile.structure.gripper_max_opening_m
        ),
        Jaw.measure(
            grip("arm_right"), session.arm_right.body_profile.structure.gripper_max_opening_m
        ),
    )
    if journal:
        journal.checkpoint("grasp_plan", **asdict(plan))
    pick_x, pick_y = plan.target(cube_left, receiver=False)

    def precheck(arm: str, x: float, y: float, z: float, yaw: float) -> None:
        result = router.dispatch(
            arm + "__check_reachability",
            dict(x=x, y=y, z=z, yaw_rad=yaw, speed_scale=0.25),
            task_id=task_id,
            bound_run_id=run,
        )
        if not result["feasible"]:
            raise RuntimeError(f"{arm} grasp infeasible: {result['reason']}")

    precheck("arm_left", pick_x, pick_y, pick_z, left_grasp_yaw)
    print(
        f"[arm_left] detected red_cube pos={cube_left['pos_m']} "
        f"yaw={cube_left['yaw_rad']} grasp_yaw={left_grasp_yaw} "
        f"pick_end=({pick_x:.3f}, {pick_y:.3f})"
    )
    router.dispatch(
        "arm_left__set_gripper",
        {"state": "open", "force_limit": 28.0},
        task_id=task_id,
        bound_run_id=run,
    )
    router.dispatch(
        "arm_left__move_to_pose",
        {"x": pick_x, "y": pick_y, "z": 0.14, "speed_scale": 0.4, "yaw_rad": left_grasp_yaw},
        task_id=task_id,
        bound_run_id=run,
    )
    router.dispatch(
        "arm_left__move_to_pose",
        {"x": pick_x, "y": pick_y, "z": pick_z, "speed_scale": 0.25, "yaw_rad": left_grasp_yaw},
        task_id=task_id,
        bound_run_id=run,
    )
    router.dispatch(
        "arm_left__set_gripper",
        {"state": "close", "force_limit": 30.0},
        task_id=task_id,
        bound_run_id=run,
    )
    st_left = grip("arm_left")
    held_left = st_left["gripper"]["holding_object"]
    print(f"[arm_left] holding_object={held_left!r}")
    if held_left != "red_cube":
        raise RuntimeError(f"arm_left failed to grasp red_cube (holding={held_left!r})")

    # 3. arm_left lifts and presents the block horizontally in mid-air.
    mid_local_l = LEFT_STATION.world_to_local_pos(
        (
            MIDAIR_HANDOVER_WORLD[0] - plan.left_offset,
            MIDAIR_HANDOVER_WORLD[1],
            MIDAIR_HANDOVER_WORLD[2],
        )
    )
    router.dispatch(
        "arm_left__move_to_pose",
        {"x": pick_x, "y": pick_y, "z": 0.20, "speed_scale": 0.35, "yaw_rad": left_grasp_yaw},
        task_id=task_id,
        bound_run_id=run,
    )
    router.dispatch(
        "arm_left__move_to_pose",
        {
            "x": float(mid_local_l[0]),
            "y": float(mid_local_l[1]),
            "z": float(mid_local_l[2]),
            "speed_scale": 0.35,
            "yaw_rad": math.pi / 2.0,
        },
        task_id=task_id,
        bound_run_id=run,
    )
    mid_cube_w = session.world.body_world_pos("red_cube")
    print(f"[handover] arm_left holding mid-air red_cube_world={mid_cube_w}")

    # 4. arm_right detects exposed right half via its own RGB-D camera and aligns yaw.
    cube_right = _detect_object_local(
        session, "arm_right", "red_cube", run, task_id, camera="top_cam"
    )
    side = router.dispatch(
        "arm_right__detect_objects_vision",
        {"camera": "side_cam"},
        task_id=task_id,
        bound_run_id=run,
    )
    # Side silhouettes can split around a finger. Never fuse their apparent centers.
    side_px = side.get("objects", {}).get("red_cube", {}).get("pixel_count", "unknown")
    if side_px == "unknown" and "red_cube" not in side.get("ambiguous", []):
        raise RuntimeError("Missing side evidence at handover")
    right_grasp_yaw = float(cube_right["grasp_yaw_rad"]) % math.pi
    rx, ry = plan.target(cube_right, receiver=True)
    rz = float(cube_right["top_z_m"]) - 0.016
    if not 0.14 <= rz <= 0.3:
        raise RuntimeError("Expected an elevated receiver target")
    precheck("arm_right", rx, ry, rz, right_grasp_yaw)
    print(
        f"[arm_right] mid-air top_cam={cube_right['pos_m']} yaw={cube_right['yaw_rad']} "
        f"grasp_yaw={right_grasp_yaw} (side_cam px={side_px}) "
        f"grasp_end=({rx:.3f}, {ry:.3f}, {rz:.3f})"
    )

    router.dispatch(
        "arm_right__set_gripper",
        {"state": "open", "force_limit": 28.0},
        task_id=task_id,
        bound_run_id=run,
    )
    router.dispatch(
        "arm_right__move_to_pose",
        {"x": rx, "y": ry, "z": rz + 0.09, "speed_scale": 0.4, "yaw_rad": right_grasp_yaw},
        task_id=task_id,
        bound_run_id=run,
    )
    router.dispatch(
        "arm_right__move_to_pose",
        {"x": rx, "y": ry, "z": rz, "speed_scale": 0.2, "yaw_rad": right_grasp_yaw},
        task_id=task_id,
        bound_run_id=run,
    )
    close_id = run + "-close"
    if journal:
        journal.begin_step("dual", "arm_right", close_id)
    session.bus.leases.check(run)
    closure = router.dispatch(
        "arm_right__set_gripper",
        {"state": "close", "force_limit": 30.0},
        task_id=task_id,
        bound_run_id=run,
        action_id=close_id,
        timeout_s=receipt_timeout_s,
    )
    st_left_dual = grip("arm_left")
    st_right_dual = grip("arm_right")
    if not closure.get("sustained_contact") or any(
        state["gripper"]["grasp_state"]["stability"] == "tip_only"
        for state in (st_left_dual, st_right_dual)
    ):
        raise RuntimeError("Unconfirmed sustained grip; keep both grippers closed")
    dual_w = session.world.body_world_pos("red_cube")
    print(
        f"[handover] dual-hold: left={st_left_dual['gripper']['holding_object']!r} "
        f"right={st_right_dual['gripper']['holding_object']!r} cube_world={dual_w}"
    )
    if (
        st_left_dual["gripper"]["holding_object"] != "red_cube"
        or st_right_dual["gripper"]["holding_object"] != "red_cube"
        or st_right_dual["end_effector"]["position_m"][2] <= 0.13
    ):
        raise RuntimeError(
            f"Mid-air dual hold failed: left={st_left_dual['gripper']['holding_object']!r}, "
            f"right={st_right_dual['gripper']['holding_object']!r}, pos={dual_w}"
        )

    session.bus.leases.check(run)
    if any(
        objects.status("transfer_block", "held_by", arm) is not True
        for arm in ("arm_left", "arm_right")
    ):
        raise RuntimeError("Dual hold evidence missing")
    release_id = run + "-release"
    if journal:
        journal.review_step(
            close_id, Evaluation("passed"), (st_left_dual["action_id"], st_right_dual["action_id"])
        )
        journal.begin_step("release", "arm_left", release_id)
    # 5. arm_left releases in mid-air and retreats; arm_right keeps holding the block.
    router.dispatch(
        "arm_left__set_gripper",
        {"state": "open", "force_limit": 24.0},
        task_id=task_id,
        bound_run_id=run,
        action_id=release_id,
        timeout_s=receipt_timeout_s,
    )
    st_released = grip("arm_left")
    st_after = grip("arm_right")
    if (
        objects.status("transfer_block", "held_by", "arm_left") is not False
        or objects.status("transfer_block", "held_by", "arm_right") is not True
    ):
        raise RuntimeError("Release not confirmed")
    if journal:
        journal.review_step(
            release_id, Evaluation("passed"), (st_released["action_id"], st_after["action_id"])
        )
    after_w = session.world.body_world_pos("red_cube")
    print(
        f"[handover] after left release: right={st_after['gripper']['holding_object']!r} "
        f"cube_world={after_w}"
    )
    if (
        st_after["gripper"]["holding_object"] != "red_cube"
        or st_after["end_effector"]["position_m"][2] <= 0.13
    ):
        raise RuntimeError(
            f"arm_right lost block after mid-air release: "
            f"holding={st_after['gripper']['holding_object']!r}, pos={after_w}"
        )
    min_handover_z = min(mid_cube_w[2], dual_w[2], after_w[2])

    router.dispatch(
        "arm_left__move_to_pose",
        {
            "x": float(mid_local_l[0]),
            "y": float(mid_local_l[1]),
            "z": 0.27,
            "speed_scale": 0.35,
            "yaw_rad": math.pi / 2.0,
        },
        task_id=task_id,
        bound_run_id=run,
    )
    router.dispatch(
        "arm_left__move_to_pose",
        {"x": -0.10, "y": 0.12, "z": 0.24, "speed_scale": 0.4},
        task_id=task_id,
        bound_run_id=run,
    )

    # 6. arm_right detects green tray and places the block centered and straight.
    tray_det = _detect_object_local(session, "arm_right", "tray", run, task_id, camera="top_cam")
    angle = float(tray_det["yaw_rad"])
    place_yaw = math.pi / 2 + angle
    place_x = float(tray_det["pos_m"][0]) + plan.right_offset * math.cos(angle)
    place_y = float(tray_det["pos_m"][1]) + plan.right_offset * math.sin(angle)
    router.dispatch(
        "arm_right__move_to_pose",
        {"x": place_x, "y": place_y, "z": 0.20, "speed_scale": 0.35, "yaw_rad": place_yaw},
        task_id=task_id,
        bound_run_id=run,
    )
    router.dispatch(
        "arm_right__move_to_pose",
        {
            "x": place_x,
            "y": place_y,
            "z": float(tray_det["top_z_m"]) + pick_z + 0.004,
            "speed_scale": 0.2,
            "yaw_rad": place_yaw,
        },
        task_id=task_id,
        bound_run_id=run,
    )
    router.dispatch(
        "arm_right__set_gripper",
        {"state": "open", "force_limit": 20.0},
        task_id=task_id,
        bound_run_id=run,
    )
    router.dispatch(
        "arm_right__move_to_pose",
        {"x": place_x, "y": place_y, "z": 0.20, "speed_scale": 0.35, "yaw_rad": place_yaw},
        task_id=task_id,
        bound_run_id=run,
    )
    grip("arm_right")
    if objects.status("transfer_block", "held_by", "arm_right") is not False:
        raise RuntimeError("Final release not confirmed")
    router.finish_task(task_id)

    tray_world = session.world.body_world_pos("tray")
    final_w = session.world.body_world_pos("red_cube")
    xy_err_m = math.hypot(final_w[0] - tray_world[0], final_w[1] - tray_world[1])
    tray_axis = session.world.data.body("tray").xmat.reshape(3, 3)[:, 0]
    final_yaw_err_deg = math.remainder(
        _block_yaw_deg(session) - math.degrees(math.atan2(tray_axis[1], tray_axis[0])), 90
    )
    elapsed_s = time.monotonic() - t0
    print(
        f"[done] final red_cube_world={final_w}, xy_err={xy_err_m * 1000:.2f} mm, "
        f"yaw_err={final_yaw_err_deg:.2f} deg, min_handover_z={min_handover_z:.4f} m, "
        f"ticks={session.world.tick}, elapsed={elapsed_s:.2f}s"
    )
    return {
        "midair_world_pos": dual_w,
        "min_handover_z_m": min_handover_z,
        "final_world_pos": final_w,
        "xy_err_m": xy_err_m,
        "final_yaw_err_deg": final_yaw_err_deg,
        "ticks": session.world.tick,
        "elapsed_s": elapsed_s,
    }


def run_llm_handover(
    session: DualVX300SSession,
    *,
    max_turns: int,
    dotenv_path: Path,
    task: str | None = None,
) -> int:
    """Optional zero-step-hint multi-robot coordinator loop over BusToolRouter."""
    config = replace(BrainConfig.from_env(dotenv_path=dotenv_path), max_turns=max_turns)
    if not task:
        config = replace(config, report_policy=report_reason)
    control = handover_session(session, config)
    assert control.brain is not None
    token = control.token

    stream_state: dict[str, Any] = {"kind": None, "streamed_turn": None}

    def _end_stream() -> None:
        if stream_state["kind"] is not None:
            sys.stdout.write("\n")
            sys.stdout.flush()
            stream_state["kind"] = None

    def show(kind: str, event: dict[str, Any]) -> None:
        if kind == "stream_delta":
            dk = event["kind"]
            stream_state["streamed_turn"] = event["turn"]
            if stream_state["kind"] != dk:
                if stream_state["kind"] is not None:
                    sys.stdout.write("\n")
                label = "💭" if dk == "reasoning" else "🧠"
                sys.stdout.write(f"{label} [Turn {event['turn']}] ")
                stream_state["kind"] = dk
            sys.stdout.write(str(event["text"]))
            sys.stdout.flush()
        elif kind == "finalize":
            _end_stream()
            print(f"[{event['reason']}] Final response only / 进入终答，物理结果待核验")
        elif kind == "thought":
            if stream_state["streamed_turn"] == event["turn"]:
                _end_stream()
            else:
                if event["reasoning"]:
                    print(f"💭 [Turn {event['turn']}] {event['reasoning']}")
                if event["content"]:
                    print(f"🧠 [Turn {event['turn']}] {event['content']}")
        elif kind == "tool":
            _end_stream()
            payload = event["payload"]
            if payload.get("ok"):
                print(f"  ▶ [Turn {event['turn']}] {event['tool']}({event['args']}) -> OK")
            else:
                err = payload["error"]
                print(
                    f"  ✖ [Turn {event['turn']}] {event['tool']}({event['args']}) -> "
                    f"{err['code']}: {err['message']}"
                )

    with closing(control.brain), control.task(control.identity.new_run(), token):
        result = control.brain.run(
            task or "把左侧的大红色方块在空中直接接力给右臂，并整齐放到右侧绿色托盘上。",
            token=token,
            on_event=show,
        )
    print(f"Model response (physical outcome unverified): {result.reply}")
    return 0 if result.completed and result.reply.strip() else 1
