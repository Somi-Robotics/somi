from __future__ import annotations

import math
from pathlib import Path

from somi.arbiter import Arbiter
from somi.audit import AuditLogger
from somi.guard import Charter, Guard
from somi.hal import MuJoCoArm6DOFBackend
from somi.registry import CapabilityRegistry
from somi.resources import TEMPLATE_DIR

ROOT = Path(__file__).resolve().parents[2]
ARM6DOF_YAML = ROOT / "plugins" / "drivers" / "mujoco_arm6dof" / "interface.yaml"
VISION_YAML = ROOT / "plugins" / "capabilities" / "vision_tabletop" / "interface.yaml"
CHARTER_YAML = TEMPLATE_DIR / "charter.yaml"


def test_arm6dof_ik_and_pure_vision(tmp_path: Path, require_offscreen_gl: None) -> None:
    reg = CapabilityRegistry()
    reg.load_yaml(ARM6DOF_YAML, exclude_tools={"get_scene_objects"})
    reg.load_yaml(VISION_YAML)
    charter = Charter.from_yaml(CHARTER_YAML)
    audit = AuditLogger(tmp_path / "arm6dof.jsonl")
    backend = MuJoCoArm6DOFBackend(gui=False)
    guard = Guard(charter, audit=audit, embodiment_id=backend.embodiment_id)
    arbiter = Arbiter(backend=backend, guard=guard, registry=reg, audit=audit)

    try:
        # 1. Pure-vision detection on cluttered 6-DOF scene
        vis = arbiter.dispatch("detect_objects_vision", {})["objects"]
        assert {"red_cube", "blue_cube", "yellow_cup", "tray"}.issubset(vis.keys())
        assert "size_m" in vis["tray"]

        # 2. 6-DOF Jacobian IK reaches target pose through Guard + Arbiter
        target = [0.20, 0.20, 0.18]
        res = arbiter.dispatch(
            "move_to_pose",
            {"x": target[0], "y": target[1], "z": target[2], "speed_scale": 0.4},
        )
        reached = res["reached_pos_m"]
        err = math.dist(target, reached)
        assert err < 0.03, f"6-DOF IK error too large: target={target}, reached={reached}"
    finally:
        backend.close()
