"""Built-in single-arm tabletop scene and pick-and-place demo plugin."""

from __future__ import annotations

import math
import tempfile
import time
from pathlib import Path
from typing import Any

from somi.core.errors import GuardRejectionError
from somi.core.workspace.paths import env_file, resolve_space
from somi.sdk import SomiRuntime


def build_session(
    *,
    space_dir: Path,
    body: str = "arm6dof",
    gui: bool = False,
    vision: bool = True,
    max_turns: int = 32,
    include_task_hints: bool = True,
    dotenv_path: Path | None = None,
    brain_mode: Any = "auto",
    realtime: bool = False,
) -> tuple[Any, Any]:
    from somi.sdk import SomiSession

    rt = SomiRuntime.build(
        space_dir=space_dir,
        body=body,
        gui=gui,
        vision=vision,
        max_turns=max_turns,
        include_task_hints=include_task_hints,
        audit_filename="tui_session.jsonl",
        dotenv_path=dotenv_path or env_file(),
        brain_mode=brain_mode,
    )
    return SomiSession.single(rt), rt.brain_config


def launch(
    *,
    body: str = "vx300s",
    gui: bool = False,
    steps: int = 120,
    space: Path | None = None,
    hold_seconds: float | None = None,
    **_: Any,
) -> int:
    space_dir = resolve_space(space)
    rt = SomiRuntime.build(
        space_dir=space_dir,
        body=body,
        gui=gui,
        vision=True,
        brain_mode="disabled",
    )
    try:
        print(f"[scene:tabletop] body={rt.backend.embodiment_id} gui={gui}")
        step_fn = getattr(rt.backend, "_step", None)
        if callable(step_fn) and steps > 0:
            step_fn(steps)
        if gui:
            world = getattr(rt.backend, "_world", None)
            if world is not None and hasattr(world, "hold_viewer"):
                world.hold_viewer(hold_seconds)
            elif hold_seconds is not None and hold_seconds > 0:
                time.sleep(hold_seconds)
        return 0
    finally:
        rt.close()


def check(*, body: str = "cartesian", **_: Any) -> dict[str, Any]:
    space_dir = Path(tempfile.mkdtemp(prefix="somi_tabletop_check_")) / "vault"
    rt = SomiRuntime.build(
        space_dir=space_dir,
        body=body,
        gui=False,
        vision=False,
        brain_mode="disabled",
    )
    try:
        st = rt.backend.state()
        return {"scene": "tabletop", "ok": True, "embodiment_id": st["embodiment_id"]}
    finally:
        rt.close()


def run_llm_pick_place_demo(
    *,
    body: str | None = None,
    gui: bool = False,
    task: str | None = None,
    max_turns: int = 32,
    space: Path | None = None,
    hold_seconds: float | None = None,
    task_hints: bool = False,
    vision: bool = True,
    audit_path: Path | None = None,
    **_: Any,
) -> int:
    from somi.plugins.memory.reflect import reflect_and_save

    target_body = body or "vx300s"
    prompt = task or "把桌面上的红方块放到绿色托盘里，动作轻一点"
    space_dir = resolve_space(space)
    rt = SomiRuntime.build(
        space_dir=space_dir,
        body=target_body,
        gui=gui,
        vision=vision,
        max_turns=max_turns,
        include_task_hints=task_hints,
        audit_filename=str(audit_path or "llm_run.jsonl"),
        dotenv_path=env_file(),
        require_brain=True,
    )
    assert rt.brain is not None

    def on_event(kind: str, data: dict[str, Any]) -> None:
        if kind == "thought":
            if data["reasoning"]:
                print(f"💭 [Turn {data['turn']}] {data['reasoning']}")
            if data["content"]:
                print(f"🧠 [Turn {data['turn']}] {data['content']}")
        elif kind == "tool":
            payload = data["payload"]
            if payload.get("ok"):
                print(f"  ▶ {data['tool']}({data['args']}) -> OK")
            else:
                err = payload["error"]
                print(f"  ✖ {data['tool']}({data['args']}) -> {err['code']}: {err['message']}")

    try:
        with rt.identity.run() as ids, rt.arbiter.task_context(ids.task_id, ids.run_id):
            result = rt.brain.run(prompt, save_experience=False, on_event=on_event)
            status = (
                "Model replied (outcome unverified)" if result.completed else "Turn limit reached"
            )
            print(f"\n{status} ({result.turns} turns): {result.reply}")
            if result.tool_calls:
                reflect_and_save(
                    ids=ids,
                    task=prompt,
                    embodiment_id=rt.backend.embodiment_id,
                    tool_calls=result.tool_calls,
                    space_dir=space_dir,
                    completed=result.completed,
                    allow_replay=False,
                    summary=result.reply,
                    cache_dir=rt.traj_dir,
                )
        if gui:
            world = getattr(rt.backend, "_world", None)
            if world is not None and hasattr(world, "hold_viewer"):
                world.hold_viewer(hold_seconds)
            elif hold_seconds is not None and hold_seconds > 0:
                time.sleep(hold_seconds)
        return 0 if result.completed else 1
    finally:
        rt.close()


def run_pick_place_demo(
    *,
    body: str | None = None,
    gui: bool = False,
    llm: bool = False,
    task: str | None = None,
    max_turns: int = 32,
    space: Path | None = None,
    hold_seconds: float | None = None,
    audit_path: Path | None = None,
    **kwargs: Any,
) -> int:
    if llm:
        return run_llm_pick_place_demo(
            body=body,
            gui=gui,
            task=task,
            max_turns=max_turns,
            space=space,
            hold_seconds=hold_seconds,
            audit_path=audit_path,
            **kwargs,
        )

    target_body = body or "vx300s"
    space_dir = resolve_space(space)
    rt = SomiRuntime.build(
        space_dir=space_dir,
        body=target_body,
        gui=gui,
        vision=False,
        audit_filename=str(audit_path or f"demo_audit_{target_body}.jsonl"),
        brain_mode="disabled",
    )

    try:
        rc = scripted(rt, target_body)
        if gui:
            world = getattr(rt.backend, "_world", None)
            if world is not None and hasattr(world, "hold_viewer"):
                world.hold_viewer(hold_seconds)
            else:
                time.sleep(hold_seconds if hold_seconds is not None else 3.0)
        return rc
    finally:
        rt.close()


def benchmark(**kwargs: Any) -> int:
    from somi.plugins.demos.manipulation import run

    return run(script=scripted, **kwargs)


def scripted(rt: SomiRuntime, target_body: str) -> int:
    def call(tool: str, **args: Any) -> dict[str, Any]:
        return rt.arbiter.dispatch(tool, args, actor="demo")

    scene = call("get_scene_objects")["objects"]
    cube = scene["red_cube"]["pos_m"]
    tray = scene["tray"]["pos_m"]
    print(f"Body: {rt.backend.embodiment_id}")
    print(f"Initial red_cube={cube}, tray={tray}")

    try:
        call("move_to_pose", x=cube[0], y=cube[1], z=-0.05, speed_scale=0.3)
    except GuardRejectionError as exc:
        print(f"[Guard blocked as expected] {exc.rule}: {exc.message}")
    else:
        raise RuntimeError("Guard unexpectedly accepted out-of-range Z target")

    hover_z = 0.16 if target_body == "vx300s" else 0.15
    lift_z = 0.18
    place_z = 0.04
    yaw_pick: dict[str, Any] = {"yaw_rad": 0.0} if target_body == "vx300s" else {}
    yaw_place: dict[str, Any] = (
        {"yaw_rad": round(math.pi / 2, 4)} if target_body == "vx300s" else {}
    )

    call("set_gripper", state="open", force_limit=20.0)
    call("move_to_pose", x=cube[0], y=cube[1], z=hover_z, speed_scale=0.4, **yaw_pick)
    call("move_to_pose", x=cube[0], y=cube[1], z=0.03, speed_scale=0.2, **yaw_pick)
    call("set_gripper", state="close", force_limit=25.0)
    if target_body == "vx300s":
        body_state = call("get_body_state")
        held = body_state["gripper"]["holding_object"]
        if held != "red_cube":
            raise RuntimeError(f"VX300S did not grasp the red cube (holding={held!r})")
        print(f"After grasp: holding={held}")
    call("move_to_pose", x=cube[0], y=cube[1], z=lift_z, speed_scale=0.3, **yaw_pick)
    call("move_to_pose", x=tray[0], y=tray[1], z=lift_z, speed_scale=0.4, **yaw_place)
    call("move_to_pose", x=tray[0], y=tray[1], z=place_z, speed_scale=0.2, **yaw_place)
    call("set_gripper", state="open", force_limit=20.0)
    call("move_to_pose", x=tray[0], y=tray[1], z=lift_z, speed_scale=0.4, **yaw_place)

    final_scene = call("get_scene_objects")["objects"]
    final_cube = final_scene["red_cube"]["pos_m"]
    xy_err = math.hypot(final_cube[0] - tray[0], final_cube[1] - tray[1])
    print(f"Final red_cube={final_cube}, tray={tray}, xy_err={xy_err * 1000:.2f} mm")
    return 0 if xy_err < 0.05 else 1


def generalization(**kwargs: Any) -> int:
    from somi.plugins.demos.generalization import run

    return run(**kwargs)


def history_speed(**kwargs: Any) -> int:
    from somi.plugins.demos.history_speed import run

    return run(**kwargs)
