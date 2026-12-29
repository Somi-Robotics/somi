from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pytest

from somi.core import GuardRejectionError
from somi.core.audit import AuditLogger
from somi.core.registry import CapabilityRegistry
from somi.core.resources import TEMPLATE_DIR
from somi.plugins.drivers.mujoco_tabletop.driver import MuJoCoTabletopBackend
from somi.safety.guard import Charter, Guard

ROOT = Path(__file__).resolve().parents[2]
INTERFACE_YAML = ROOT / "src/somi/plugins" / "drivers" / "mujoco_tabletop" / "interface.yaml"
CHARTER_YAML = TEMPLATE_DIR / "charter.yaml"


def test_mujoco_guard_protected_pick_and_place(tmp_path: Path) -> None:
    registry = CapabilityRegistry()
    registry.load_yaml(INTERFACE_YAML)

    charter = Charter.from_yaml(CHARTER_YAML)
    audit = AuditLogger(tmp_path / "audit.jsonl")
    backend = MuJoCoTabletopBackend(gui=False)
    guard = Guard(charter, audit=audit, embodiment_id=backend.embodiment_id)

    def call(tool: str, **args: Any) -> dict[str, Any]:
        spec = registry.get_tool(tool)
        guard.check(tool, args, tool_spec=spec, actor="test")
        return backend.execute(tool, args)

    try:
        scene = call("get_scene_objects")["objects"]
        cube = scene["red_cube"]["pos_m"]
        tray = scene["tray"]["pos_m"]

        # Unsafe command must be rejected before reaching MuJoCo
        with pytest.raises(GuardRejectionError):
            call("move_to_pose", x=cube[0], y=cube[1], z=-0.05, speed_scale=0.3)

        # Safe pick & place
        call("set_gripper", state="open", force_limit=20.0)
        call("move_to_pose", x=cube[0], y=cube[1], z=0.15, speed_scale=0.4)
        call("move_to_pose", x=cube[0], y=cube[1], z=0.03, speed_scale=0.2)
        call("set_gripper", state="close", force_limit=25.0)
        call("move_to_pose", x=cube[0], y=cube[1], z=0.18, speed_scale=0.3)
        call("move_to_pose", x=tray[0], y=tray[1], z=0.18, speed_scale=0.4)
        call("move_to_pose", x=tray[0], y=tray[1], z=0.04, speed_scale=0.2)
        call("set_gripper", state="open", force_limit=20.0)
        call("move_to_pose", x=tray[0], y=tray[1], z=0.18, speed_scale=0.4)

        final_cube = call("get_scene_objects")["objects"]["red_cube"]["pos_m"]
        xy_dist = math.hypot(final_cube[0] - tray[0], final_cube[1] - tray[1])
        assert xy_dist < 0.05, f"red_cube did not land on tray: final={final_cube}, tray={tray}"

        events = audit.read_all()
        assert any(e.event_type == "guard_reject" for e in events)
        assert any(e.event_type == "guard_allow" for e in events)
    finally:
        backend.close()
