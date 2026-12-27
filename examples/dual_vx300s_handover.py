"""Compatibility launcher for the dual-arm demo."""

import argparse
from pathlib import Path

from somi.core.runtime import scene_space
from somi.core.workspace import env_file
from somi.plugins.demos.handover import run_llm_handover, run_scripted_handover
from somi.plugins.scenes.dual_handover import build_dual_vx300s_runtimes


def main() -> int:
    parser = argparse.ArgumentParser(description="Dual ViperX 300S mid-air handover demo")
    parser.add_argument("--gui", action="store_true", help="Open MuJoCo passive viewer")
    parser.add_argument("--llm", action="store_true", help="Use LLM coordinator via BusToolRouter")
    parser.add_argument("--max-turns", type=int, default=40, help="Max LLM coordinator turns")
    parser.add_argument(
        "--hold-seconds",
        type=float,
        default=None,
        help="Optional timeout (s) before closing GUI; omit with --gui to keep open until closed",
    )
    parser.add_argument("--space", type=Path, default=None, help="Base vault directory")
    args = parser.parse_args()
    from somi.plugins.mujoco.viewer_support import maybe_reexec_under_mjpython

    maybe_reexec_under_mjpython(gui=args.gui, script_path=Path(__file__).resolve())

    hold_s: float | None = float(args.hold_seconds) if args.hold_seconds is not None else None

    space_dir = scene_space("dual_handover", args.space)
    session = build_dual_vx300s_runtimes(
        space_dir,
        gui=args.gui,
        realtime=False,
        include_task_hints=False,
        require_brain=False,
        dotenv_path=env_file(),
    )
    try:
        if args.llm:
            rc = run_llm_handover(
                session,
                max_turns=args.max_turns,
                dotenv_path=env_file(),
            )
        else:
            res = run_scripted_handover(session)
            rc = 0 if res["xy_err_m"] < 0.025 and abs(res["final_yaw_err_deg"]) < 5.0 else 1
        if args.gui and (hold_s is None or hold_s > 0):
            if hold_s is None:
                print("[gui] Task finished. Close the MuJoCo window (or press Ctrl+C) to exit.")
            session.world.hold_viewer(hold_s)
        return rc
    except Exception as exc:
        if args.gui:
            print(f"[error] Handover failed: {exc}")
            if hold_s is None:
                print("[gui] Close the MuJoCo window (or press Ctrl+C) to exit.")
                session.world.hold_viewer(None)
            elif hold_s > 0:
                print(f"[gui] Holding viewer open for {hold_s:.1f}s to inspect failure pose...")
                session.world.hold_viewer(hold_s)
        raise
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
