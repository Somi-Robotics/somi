"""Built-in dual ViperX 300S mid-air handover scene and demo plugin."""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

from somi.core.errors import ConfigError
from somi.core.workspace.paths import env_file, scene_space
from somi.plugins.brains.factory import resolve_brain_config
from somi.plugins.scenes.dual_handover.world import (
    HandoverLayout,
    build_dual_vx300s_runtimes,
    handover_session,
)


def build_session(
    *,
    space_dir: Path,
    gui: bool = False,
    vision: bool = True,
    wrist_only: bool = False,
    brain_mode: Any = "auto",
    realtime: bool = False,
    max_turns: int = 40,
    dotenv_path: Path | None = None,
    **_: Any,
) -> tuple[Any, Any]:
    if not vision:
        raise ConfigError("Scene 'dual_handover' requires vision mode enabled")
    config = resolve_brain_config(brain_mode, dotenv_path or env_file(), max_turns)
    pair = build_dual_vx300s_runtimes(
        space_dir,
        layout=HandoverLayout(wrist_only=wrist_only),
        realtime=realtime,
        world_id="wrist_survey" if wrist_only else "dual_vx300s_lab",
        gui=gui,
        max_turns=max_turns,
        dotenv_path=dotenv_path or env_file(),
    )
    try:
        session = handover_session(pair, config)
    except BaseException:
        pair.close()
        raise
    return session, config


def wrist_session(**kwargs: Any) -> tuple[Any, Any]:
    return build_session(**kwargs, wrist_only=True)


def survey_demo(
    *, space: Path | None = None, gui: bool = False, hold_seconds: float | None = None, **_: Any
) -> int:
    from somi.plugins.demos.survey import observe

    pair = build_dual_vx300s_runtimes(
        scene_space("wrist_survey", space),
        layout=HandoverLayout(wrist_only=True),
        world_id="wrist_survey",
        gui=gui,
        realtime=gui,
    )
    try:
        session = handover_session(pair, None)
    except BaseException:
        pair.close()
        raise
    try:
        token = session.token
        with session.task(session.identity.new_run(), token):
            print(observe(session, token, lambda _, line: print(line), move=True))
        if gui:
            pair.world.hold_viewer(hold_seconds)
        return 0
    finally:
        session.close()


def launch(
    *,
    gui: bool = False,
    steps: int = 60,
    space: Path | None = None,
    hold_seconds: float | None = None,
    **_: Any,
) -> int:
    space_dir = scene_space("dual_handover", space)
    pair = build_dual_vx300s_runtimes(
        space_dir,
        gui=gui,
        dotenv_path=env_file(),
    )
    try:
        if steps > 0:
            pair.world.step(steps)
        print(
            f"[scene:dual_handover] world={pair.world.world_id} "
            f"robots=[arm_left, arm_right] ticks={pair.world.tick}"
        )
        if gui:
            pair.world.hold_viewer(hold_seconds)
        return 0
    finally:
        pair.close()


def check(**_: Any) -> dict[str, Any]:
    space_dir = Path(tempfile.mkdtemp(prefix="somi_dual_check_")) / "vault"
    pair = build_dual_vx300s_runtimes(space_dir, gui=False)
    try:
        pair.world.step(5)
        return {
            "scene": "dual_handover",
            "ok": True,
            "robots": ["arm_left", "arm_right"],
            "ticks": pair.world.tick,
        }
    finally:
        pair.close()


def run_demo(
    *,
    gui: bool = False,
    llm: bool = False,
    task: str | None = None,
    max_turns: int = 40,
    hold_seconds: float | None = None,
    space: Path | None = None,
    **_: Any,
) -> int:
    from somi.plugins.demos import handover as mod

    space_dir = scene_space("dual_handover", space)
    pair = build_dual_vx300s_runtimes(
        space_dir,
        gui=gui,
        realtime=False,
        include_task_hints=False,
        require_brain=False,
        dotenv_path=env_file(),
    )
    try:
        if llm:
            rc = int(
                mod.run_llm_handover(
                    pair,
                    max_turns=max_turns,
                    task=task,
                    dotenv_path=env_file(),
                )
            )
        else:
            res = mod.run_scripted_handover(pair)
            rc = 0 if res["xy_err_m"] < 0.025 and abs(res["final_yaw_err_deg"]) < 5.0 else 1
        if gui and (hold_seconds is None or hold_seconds > 0):
            if hold_seconds is None:
                print("[gui] Task finished. Close the MuJoCo window (or press Ctrl+C) to exit.")
            pair.world.hold_viewer(hold_seconds)
        return rc
    except Exception as exc:
        if gui:
            print(f"[error] Handover failed: {exc}")
            pair.world.hold_viewer(hold_seconds)
        raise
    finally:
        pair.close()


def benchmark(**kwargs: Any) -> int:
    from somi.plugins.demos.benchmark import run_benchmark

    return run_benchmark(**kwargs)


def peer_observation(**kwargs: Any) -> int:
    from somi.core.workspace.paths import home
    from somi.plugins.demos.peer_observation import run

    kwargs.setdefault("output", home() / "benchmarks" / "peer_observation")
    return run(**kwargs)


def local_handover(**kwargs: Any) -> int:
    from somi.core.workspace.paths import home
    from somi.plugins.demos.platform_benchmark import run

    kwargs.setdefault("fixed", True)
    kwargs.setdefault("output", home() / "benchmarks" / "local_handover")
    return run(**kwargs)
