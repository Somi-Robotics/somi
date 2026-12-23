"""Run a natural-language task on the MuJoCo tabletop arm using an LLM Brain.

Reads SOMI_LLM_API_KEY / SOMI_LLM_BASE_URL / SOMI_LLM_MODEL from ``.env``.

Usage:
    python examples/llm_pick_place.py --gui
    python examples/llm_pick_place.py --gui --task "把红方块放到绿色托盘上" --save-exp
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

from somi.arbiter import Arbiter
from somi.audit import AuditLogger
from somi.brain import BrainConfig, OpenAIBrain
from somi.guard import Charter, Guard
from somi.hal import MuJoCoTabletopBackend
from somi.memory import MemoryStore
from somi.registry import CapabilityRegistry

ROOT = Path(__file__).resolve().parents[1]
INTERFACE_YAML = ROOT / "plugins" / "drivers" / "mujoco_tabletop" / "interface.yaml"
CHARTER_YAML = ROOT / "somi_space_template" / "charter.yaml"


def main() -> None:
    parser = argparse.ArgumentParser(description="Somi LLM tabletop pick-and-place")
    parser.add_argument(
        "--task",
        default="把桌面上的红方块放到绿色托盘里，动作轻一点",
        help="Natural-language instruction for the robot",
    )
    parser.add_argument("--gui", action="store_true", help="Launch live MuJoCo 3D viewer")
    parser.add_argument(
        "--save-exp",
        action="store_true",
        help="Save a draft experience note into somi_space/experience/",
    )
    args = parser.parse_args()

    config = BrainConfig.from_env(dotenv_path=ROOT / ".env")
    space_dir = ROOT / "somi_space"
    registry = CapabilityRegistry()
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

    try:
        print(f"Model: {config.model} ({config.base_url})")
        print(f"Task:  {args.task}\n")
        result = brain.run(args.task, save_experience=args.save_exp)
        for i, call in enumerate(result.tool_calls, 1):
            status = "OK" if call["payload"].get("ok") else call["payload"]["error"]["code"]
            print(f"  [{i}] {call['tool']}({call['args']}) -> {status}")
        print(f"\nReply ({result.turns} turns): {result.reply}")
        if result.experience_path is not None:
            print(f"Saved experience draft: {result.experience_path}")
        if args.gui:
            print("Holding viewer open for 3s...")
            time.sleep(3.0)
    finally:
        backend.close()


if __name__ == "__main__":
    main()
