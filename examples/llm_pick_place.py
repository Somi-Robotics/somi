"""Run a natural-language task on a MuJoCo robot body using an LLM Brain.

Defaults to ``vx300s`` (the same Trossen ViperX 300S model used in Somi Relay,
with optional gripper yaw rotation and a first-person ``wrist_cam``).

Reads SOMI_LLM_API_KEY / SOMI_LLM_BASE_URL / SOMI_LLM_MODEL from ``.env``.

Usage:
    python examples/llm_pick_place.py --gui
    python examples/llm_pick_place.py --gui --vision --no-task-hints
    python examples/llm_pick_place.py --body vx300s --space /tmp/somi_clean --vision
    python examples/llm_pick_place.py --show-prompt
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

from rich.console import Console

from somi.core.workspace.paths import env_file, resolve_space
from somi.plugins.memory.reflect import reflect_and_save
from somi.sdk import SomiRuntime


def main() -> None:
    parser = argparse.ArgumentParser(description="Somi LLM tabletop pick-and-place")
    parser.add_argument(
        "--task",
        default="把桌面上的红方块放到绿色托盘里，动作轻一点",
        help="Natural-language instruction for the robot",
    )
    parser.add_argument(
        "--body",
        default="vx300s",
        choices=("vx300s", "arm6dof", "cartesian"),
        help="Robot body (default: vx300s, aligned with Somi Relay)",
    )
    parser.add_argument(
        "--space",
        type=Path,
        default=None,
        help="Path to local somi_space vault (use a temp path for clean blind runs)",
    )
    parser.add_argument("--gui", action="store_true", help="Launch live MuJoCo 3D viewer")
    parser.add_argument("--vision", action="store_true", help="Pure-vision RGB-D mode")
    parser.add_argument(
        "--no-task-hints",
        action="store_true",
        help="Disable pick-and-place step hints in the system prompt (zero-hint test)",
    )
    parser.add_argument("--max-turns", type=int, default=32, help="Max LLM planning turns")
    parser.add_argument(
        "--save-exp",
        action="store_true",
        help="Save a trajectory cache draft into <space>/cache/trajectories/",
    )
    parser.add_argument(
        "--show-prompt",
        action="store_true",
        help="Print the exact system prompt and tool schemas sent to the LLM",
    )
    args = parser.parse_args()
    from somi.plugins.simulators.mujoco.viewer_support import maybe_reexec_under_mjpython

    maybe_reexec_under_mjpython(gui=args.gui, script_path=Path(__file__).resolve())
    args.space = resolve_space(args.space)

    console = Console()
    rt = SomiRuntime.build(
        space_dir=args.space,
        body=args.body,
        gui=args.gui,
        vision=args.vision,
        max_turns=args.max_turns,
        include_task_hints=not args.no_task_hints,
        audit_filename="llm_run.jsonl",
        dotenv_path=env_file(),
        require_brain=True,
    )

    def on_event(kind: str, data: dict[str, Any]) -> None:
        if kind == "thought":
            if data["reasoning"]:
                console.print(f"[dim]💭 [Turn {data['turn']}] {data['reasoning']}[/dim]")
            if data["content"]:
                console.print(f"[cyan]🧠 [Turn {data['turn']}] {data['content']}[/cyan]")
        elif kind == "tool":
            payload = data["payload"]
            if payload.get("ok"):
                console.print(f"  [green]▶ {data['tool']}({data['args']}) -> OK[/green]")
            else:
                err = payload["error"]
                msg = f"{data['tool']}({data['args']}) -> {err['code']}: {err['message']}"
                console.print(f"  [red]✖ {msg}[/red]")

    try:
        assert rt.brain is not None and rt.brain_config is not None
        cams = ", ".join(s.id for s in rt.body_profile.sensors)
        console.print(f"[bold]Model:[/bold] {rt.brain_config.model} ({rt.brain_config.base_url})")
        console.print(f"[bold]Body:[/bold]  {rt.backend.embodiment_id} (sensors: {cams})")
        console.print(
            f"[bold]Mode:[/bold]  vision={args.vision}, task_hints={not args.no_task_hints}, "
            f"space={args.space}"
        )
        console.print(f"[bold]Task:[/bold]  {args.task}\n")
        if args.show_prompt:
            console.print("[bold yellow]--- System Prompt ---[/bold yellow]")
            console.print(rt.brain.build_system_prompt())
            console.print("[bold yellow]--- Tools JSON ---[/bold yellow]")
            console.print(json.dumps(rt.registry.to_openai_tools(), ensure_ascii=False, indent=2))
            console.print()

        with rt.identity.run() as ids, rt.arbiter.task_context(ids.task_id, ids.run_id):
            result = rt.brain.run(args.task, save_experience=False, on_event=on_event)
            status = (
                "Model replied (outcome unverified)" if result.completed else "Turn limit reached"
            )
            console.print(f"\n[bold]{status} ({result.turns} turns):[/bold] {result.reply}")
            if args.save_exp and result.tool_calls:
                cpath = reflect_and_save(
                    ids=ids,
                    task=args.task,
                    embodiment_id=rt.backend.embodiment_id,
                    tool_calls=result.tool_calls,
                    space_dir=rt.space_dir,
                    completed=result.completed,
                    summary=result.reply,
                    cache_dir=rt.traj_dir,
                )
                saved = "Run log" if cpath.suffix == ".jsonl" else "Trajectory cache draft"
                console.print(f"[dim]{saved}: {cpath}[/dim]")
            if not result.completed:
                raise SystemExit(1)
        if args.gui:
            console.print("[dim]Holding viewer open for 3s...[/dim]")
            time.sleep(3.0)
    finally:
        rt.close()


if __name__ == "__main__":
    main()
