"""Guard-protected tabletop pick-and-place demo in MuJoCo.

Usage:
    python examples/pick_place_demo.py          # headless
    python examples/pick_place_demo.py --gui    # live MuJoCo 3D viewer
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path
from typing import Any

from somi.audit import AuditLogger
from somi.core import GuardRejectionError
from somi.guard import Charter, Guard
from somi.hal import MuJoCoTabletopBackend
from somi.registry import CapabilityRegistry

ROOT = Path(__file__).resolve().parents[1]
INTERFACE_YAML = ROOT / "plugins" / "drivers" / "mujoco_tabletop" / "interface.yaml"
CHARTER_YAML = ROOT / "somi_space_template" / "charter.yaml"


def run_demo(*, gui: bool = False, audit_path: Path | None = None) -> dict[str, Any]:
    registry = CapabilityRegistry()
    registry.load_yaml(INTERFACE_YAML)

    charter = Charter.from_yaml(CHARTER_YAML)
    audit = AuditLogger(audit_path or (ROOT / "outputs" / "demo_audit.jsonl"))
    backend = MuJoCoTabletopBackend(gui=gui)
    guard = Guard(charter, audit=audit, embodiment_id=backend.embodiment_id)

    def call(tool: str, **args: Any) -> dict[str, Any]:
        spec = registry.get_tool(tool)
        guard.check(tool, args, tool_spec=spec, actor="demo")
        return backend.execute(tool, args)

    try:
        scene = call("get_scene_objects")["objects"]
        cube = scene["red_cube"]["pos_m"]
        tray = scene["tray"]["pos_m"]
        print(f"Initial red_cube={cube}, tray={tray}")

        # 1. Verify Guard blocks an unsafe command ("smash into table")
        try:
            call("move_to_pose", x=cube[0], y=cube[1], z=-0.05, speed_scale=0.3)
        except GuardRejectionError as exc:
            print(f"[Guard blocked as expected] {exc.rule}: {exc.message}")

        # 2. Safe pick-and-place sequence
        call("set_gripper", state="open", force_limit=20.0)
        call("move_to_pose", x=cube[0], y=cube[1], z=0.15, speed_scale=0.4)
        call("move_to_pose", x=cube[0], y=cube[1], z=0.03, speed_scale=0.2)
        call("set_gripper", state="close", force_limit=25.0)
        call("move_to_pose", x=cube[0], y=cube[1], z=0.18, speed_scale=0.3)
        call("move_to_pose", x=tray[0], y=tray[1], z=0.18, speed_scale=0.4)
        call("move_to_pose", x=tray[0], y=tray[1], z=0.04, speed_scale=0.2)
        call("set_gripper", state="open", force_limit=20.0)
        call("move_to_pose", x=tray[0], y=tray[1], z=0.18, speed_scale=0.4)

        final_scene = call("get_scene_objects")["objects"]
        print(f"Final red_cube={final_scene['red_cube']['pos_m']}, tray={tray}")
        if gui:
            print("Done! Holding viewer open for 3s...")
            time.sleep(3.0)
        return final_scene
    finally:
        backend.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Somi MuJoCo pick-and-place demo")
    parser.add_argument("--gui", action="store_true", help="Launch live MuJoCo 3D viewer")
    args = parser.parse_args()
    run_demo(gui=args.gui)


if __name__ == "__main__":
    main()
