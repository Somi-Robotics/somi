"""Guard & Arbiter protected tabletop pick-and-place demo in MuJoCo.

Usage:
    python examples/pick_place_demo.py                 # headless (cartesian default)
    python examples/pick_place_demo.py --body vx300s   # Somi Relay ViperX 300S 6-DOF arm
    python examples/pick_place_demo.py --body vx300s --gui
"""

from __future__ import annotations

import argparse
import math
import time
from pathlib import Path
from typing import Any

from somi.core import GuardRejectionError
from somi.core.audit import AuditLogger
from somi.core.registry import CapabilityRegistry
from somi.core.resources import TEMPLATE_DIR
from somi.plugins.drivers.mujoco_arm6dof.driver import MuJoCoArm6DOFBackend
from somi.plugins.drivers.mujoco_tabletop.driver import MuJoCoTabletopBackend
from somi.plugins.drivers.mujoco_vx300s.driver import MuJoCoVX300SBackend
from somi.safety.arbiter import Arbiter
from somi.safety.guard import Charter, Guard
from somi.sdk import RobotBackend

ROOT = Path(__file__).resolve().parents[1]
INTERFACES = {
    "cartesian": ROOT / "src/somi/plugins" / "drivers" / "mujoco_tabletop" / "interface.yaml",
    "arm6dof": ROOT / "src/somi/plugins" / "drivers" / "mujoco_arm6dof" / "interface.yaml",
    "vx300s": ROOT / "src/somi/plugins" / "drivers" / "mujoco_vx300s" / "interface.yaml",
}
CHARTER_YAML = TEMPLATE_DIR / "charter.yaml"


def _make_backend(body: str, *, gui: bool) -> RobotBackend:
    if body == "vx300s":
        return MuJoCoVX300SBackend(gui=gui)
    if body == "arm6dof":
        return MuJoCoArm6DOFBackend(gui=gui)
    return MuJoCoTabletopBackend(gui=gui)


def run_demo(
    *,
    body: str = "cartesian",
    gui: bool = False,
    audit_path: Path | None = None,
) -> dict[str, Any]:
    registry = CapabilityRegistry()
    registry.load_yaml(INTERFACES[body])

    charter = Charter.from_yaml(CHARTER_YAML)
    audit = AuditLogger(audit_path or (ROOT / "outputs" / f"demo_audit_{body}.jsonl"))
    backend = _make_backend(body, gui=gui)
    guard = Guard(charter, audit=audit, embodiment_id=backend.embodiment_id)
    arbiter = Arbiter(backend=backend, guard=guard, registry=registry, audit=audit)

    def call(tool: str, **args: Any) -> dict[str, Any]:
        return arbiter.dispatch(tool, args, actor="demo")

    try:
        scene = call("get_scene_objects")["objects"]
        cube = scene["red_cube"]["pos_m"]
        tray = scene["tray"]["pos_m"]
        print(f"Body: {backend.embodiment_id}")
        print(f"Initial red_cube={cube}, tray={tray}")

        # 1. Verify Guard blocks an unsafe command ("smash into table")
        try:
            call("move_to_pose", x=cube[0], y=cube[1], z=-0.05, speed_scale=0.3)
        except GuardRejectionError as exc:
            print(f"[Guard blocked as expected] {exc.rule}: {exc.message}")

        else:
            raise RuntimeError("Guard unexpectedly accepted the out-of-range Z target")

        # 2. Safe pick-and-place through Arbiter -> Guard -> Backend
        hover_z = 0.16 if body == "vx300s" else 0.15
        lift_z = 0.18
        place_z = 0.04
        yaw_pick: dict[str, Any] = {"yaw_rad": 0.0} if body == "vx300s" else {}
        yaw_place: dict[str, Any] = {"yaw_rad": round(math.pi / 2, 4)} if body == "vx300s" else {}

        call("set_gripper", state="open", force_limit=20.0)
        call("move_to_pose", x=cube[0], y=cube[1], z=hover_z, speed_scale=0.4, **yaw_pick)
        call("move_to_pose", x=cube[0], y=cube[1], z=0.03, speed_scale=0.2, **yaw_pick)
        call("set_gripper", state="close", force_limit=25.0)
        if body == "vx300s":
            body_state = call("get_body_state")
            if body_state["gripper"]["holding_object"] != "red_cube":
                raise RuntimeError("VX300S did not grasp the red cube")
            print(f"After grasp: holding={body_state['gripper']['holding_object']}")
        call("move_to_pose", x=cube[0], y=cube[1], z=lift_z, speed_scale=0.3, **yaw_pick)
        call("move_to_pose", x=tray[0], y=tray[1], z=lift_z, speed_scale=0.4, **yaw_place)
        call("move_to_pose", x=tray[0], y=tray[1], z=place_z, speed_scale=0.2, **yaw_place)
        call("set_gripper", state="open", force_limit=20.0)
        call("move_to_pose", x=tray[0], y=tray[1], z=lift_z, speed_scale=0.4, **yaw_place)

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
    parser.add_argument(
        "--body",
        default="cartesian",
        choices=("cartesian", "arm6dof", "vx300s"),
        help="Robot body (default: cartesian; use vx300s for Somi Relay ViperX 300S)",
    )
    parser.add_argument("--gui", action="store_true", help="Launch live MuJoCo 3D viewer")
    parser.add_argument(
        "--audit-path",
        type=Path,
        default=None,
        help="Optional JSONL audit log path",
    )
    args = parser.parse_args()
    from somi.plugins.simulators.mujoco.viewer_support import maybe_reexec_under_mjpython

    maybe_reexec_under_mjpython(gui=args.gui, script_path=Path(__file__).resolve())
    run_demo(body=args.body, gui=args.gui, audit_path=args.audit_path)


if __name__ == "__main__":
    main()
