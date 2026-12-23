"""Run a natural-language task on the MuJoCo tabletop arm using an LLM Brain.

Reads SOMI_LLM_API_KEY / SOMI_LLM_BASE_URL / SOMI_LLM_MODEL from ``.env``.

Usage:
    python examples/llm_pick_place.py --gui
    python examples/llm_pick_place.py --gui --task "把红方块和蓝方块交换位置" --save-exp
    python examples/llm_pick_place.py --show-prompt
"""

from __future__ import annotations

import argparse
import json
import os
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from rich.console import Console

from somi.arbiter import Arbiter
from somi.audit import AuditLogger
from somi.brain import BrainConfig, OpenAIBrain
from somi.guard import Charter, Guard
from somi.hal import MuJoCoTabletopBackend
from somi.memory import MemoryStore
from somi.registry import CapabilityRegistry

ROOT = Path(__file__).resolve().parents[1]
INTERFACE_YAML = ROOT / "plugins" / "drivers" / "mujoco_tabletop" / "interface.yaml"
VISION_INTERFACE_YAML = ROOT / "plugins" / "capabilities" / "vision_tabletop" / "interface.yaml"
CHARTER_YAML = ROOT / "somi_space_template" / "charter.yaml"


def main() -> None:
    parser = argparse.ArgumentParser(description="Somi LLM tabletop pick-and-place")
    parser.add_argument(
        "--task",
        default="把桌面上的红方块放到绿色托盘里，动作轻一点",
        help="Natural-language instruction for the robot",
    )
    parser.add_argument("--gui", action="store_true", help="Launch live MuJoCo 3D viewer")
    parser.add_argument("--max-turns", type=int, default=32, help="Max LLM planning turns")
    parser.add_argument(
        "--save-exp",
        action="store_true",
        help="Save a draft experience note into somi_space/experience/",
    )
    parser.add_argument(
        "--show-prompt",
        action="store_true",
        help="Print the exact system prompt and tool schemas sent to the LLM",
    )
    parser.add_argument(
        "--vision",
        action="store_true",
        help="Also load the pure-vision RGB-D detector capability (detect_objects_vision)",
    )
    args = parser.parse_args()

    console = Console()
    config = replace(BrainConfig.from_env(dotenv_path=ROOT / ".env"), max_turns=args.max_turns)
    space_dir = ROOT / "somi_space"
    registry = CapabilityRegistry()
    if args.vision:
        # Pure-vision mode: hide ground-truth get_scene_objects so the LLM uses vision naturally
        registry.load_yaml(INTERFACE_YAML, exclude_tools={"get_scene_objects"})
        registry.load_yaml(VISION_INTERFACE_YAML)
    else:
        registry.load_yaml(INTERFACE_YAML)

    charter = Charter.from_yaml(CHARTER_YAML)
    audit = AuditLogger(space_dir / "audit" / "llm_run.jsonl")
    backend = MuJoCoTabletopBackend(gui=args.gui)
    guard = Guard(charter, audit=audit, embodiment_id=backend.embodiment_id)
    arbiter = Arbiter(backend=backend, guard=guard, registry=registry, audit=audit)
    memory = MemoryStore(space_dir)

    brain = OpenAIBrain(
        config=config,
        registry=registry,
        arbiter=arbiter,
        embodiment_id=backend.embodiment_id,
        memory=memory,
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
        console.print(f"[bold]Model:[/bold] {config.model} ({config.base_url})")
        console.print(f"[bold]Task:[/bold]  {args.task}\n")
        if args.show_prompt:
            console.print("[bold yellow]--- System Prompt ---[/bold yellow]")
            console.print(brain.build_system_prompt())
            console.print("[bold yellow]--- Tools JSON ---[/bold yellow]")
            console.print(json.dumps(registry.to_openai_tools(), ensure_ascii=False, indent=2))
            console.print()

        result = brain.run(args.task, save_experience=args.save_exp, on_event=on_event)
        console.print(f"\n[bold]Done ({result.turns} turns):[/bold] {result.reply}")
        if result.experience_path is not None:
            console.print(f"[dim]Saved experience draft: {result.experience_path}[/dim]")
        if args.gui:
            console.print("[dim]Holding viewer open for 3s...[/dim]")
            time.sleep(3.0)
    finally:
        backend.close()
        if args.gui:
            # Avoid MuJoCo passive-viewer GLFW thread hang/segfault on WSLg exit
            os._exit(0)


if __name__ == "__main__":
    main()
