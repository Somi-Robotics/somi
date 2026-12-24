"""Run a natural-language task on a MuJoCo robot body using an LLM Brain.

Reads SOMI_LLM_API_KEY / SOMI_LLM_BASE_URL / SOMI_LLM_MODEL from ``.env``.

Usage:
    python examples/llm_pick_place.py --gui
    python examples/llm_pick_place.py --gui --body arm6dof --vision
    python examples/llm_pick_place.py --show-prompt
"""

from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path
from typing import Any

from rich.console import Console

from somi.reflect import reflect_and_save
from somi.runtime import SomiRuntime

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(description="Somi LLM tabletop pick-and-place")
    parser.add_argument(
        "--task",
        default="把桌面上的红方块放到绿色托盘里，动作轻一点",
        help="Natural-language instruction for the robot",
    )
    parser.add_argument("--body", default="cartesian", choices=("cartesian", "arm6dof"))
    parser.add_argument("--gui", action="store_true", help="Launch live MuJoCo 3D viewer")
    parser.add_argument("--vision", action="store_true", help="Pure-vision RGB-D mode")
    parser.add_argument("--max-turns", type=int, default=32, help="Max LLM planning turns")
    parser.add_argument(
        "--save-exp",
        action="store_true",
        help="Save a trajectory cache draft into somi_space/cache/trajectories/",
    )
    parser.add_argument(
        "--show-prompt",
        action="store_true",
        help="Print the exact system prompt and tool schemas sent to the LLM",
    )
    args = parser.parse_args()

    console = Console()
    rt = SomiRuntime.build(
        space_dir=ROOT / "somi_space",
        body=args.body,
        gui=args.gui,
        vision=args.vision,
        max_turns=args.max_turns,
        audit_filename="llm_run.jsonl",
        dotenv_path=ROOT / ".env",
        require_brain=True,
    )
    assert rt.brain is not None and rt.brain_config is not None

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
        console.print(f"[bold]Model:[/bold] {rt.brain_config.model} ({rt.brain_config.base_url})")
        console.print(f"[bold]Body:[/bold]  {rt.backend.embodiment_id}")
        console.print(f"[bold]Task:[/bold]  {args.task}\n")
        if args.show_prompt:
            console.print("[bold yellow]--- System Prompt ---[/bold yellow]")
            console.print(rt.brain.build_system_prompt())
            console.print("[bold yellow]--- Tools JSON ---[/bold yellow]")
            console.print(json.dumps(rt.registry.to_openai_tools(), ensure_ascii=False, indent=2))
            console.print()

        result = rt.brain.run(args.task, save_experience=False, on_event=on_event)
        console.print(f"\n[bold]Done ({result.turns} turns):[/bold] {result.reply}")
        if args.save_exp and result.tool_calls:
            cpath = reflect_and_save(
                task=args.task,
                embodiment_id=rt.backend.embodiment_id,
                tool_calls=result.tool_calls,
                space_dir=rt.space_dir,
                completed=result.completed,
                summary=result.reply,
                cache_dir=rt.traj_dir,
            )
            console.print(f"[dim]Saved trajectory cache draft: {cpath}[/dim]")
        if args.gui:
            console.print("[dim]Holding viewer open for 3s...[/dim]")
            time.sleep(3.0)
    finally:
        rt.close()
        if args.gui:
            os._exit(0)


if __name__ == "__main__":
    main()
