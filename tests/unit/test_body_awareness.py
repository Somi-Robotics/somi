from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from somi.contracts.body import BodyProfile
from somi.contracts.brain import BrainConfig
from somi.core.audit import AuditLogger
from somi.core.registry import CapabilityRegistry
from somi.core.resources import TEMPLATE_DIR
from somi.plugins.brains.openai_brain import OpenAIBrain
from somi.plugins.drivers.mujoco_arm6dof.driver import MuJoCoArm6DOFBackend
from somi.plugins.drivers.mujoco_tabletop.driver import MuJoCoTabletopBackend
from somi.safety.arbiter import Arbiter
from somi.safety.guard import Charter, Guard

ROOT = Path(__file__).resolve().parents[2]
CART_BODY = ROOT / "src/somi/plugins" / "drivers" / "mujoco_tabletop" / "body.yaml"
CART_IF = ROOT / "src/somi/plugins" / "drivers" / "mujoco_tabletop" / "interface.yaml"
ARM_BODY = ROOT / "src/somi/plugins" / "drivers" / "mujoco_arm6dof" / "body.yaml"
ARM_IF = ROOT / "src/somi/plugins" / "drivers" / "mujoco_arm6dof" / "interface.yaml"
CHARTER_YAML = TEMPLATE_DIR / "charter.yaml"


def test_body_profiles_load_and_summarize() -> None:
    cart = BodyProfile.from_yaml(CART_BODY)
    arm = BodyProfile.from_yaml(ARM_BODY)
    assert cart.identity.embodiment_id == "sim_tabletop_cartesian_v1"
    assert cart.structure.degrees_of_freedom == 3
    assert arm.identity.embodiment_id == "sim_arm6dof_v1"
    assert arm.structure.degrees_of_freedom == 6
    assert "link_lengths_m" in arm.to_prompt_summary()


def test_get_body_state_and_check_reachability_arm6dof(tmp_path: Path) -> None:
    reg = CapabilityRegistry()
    reg.load_yaml(ARM_IF)
    charter = Charter.from_yaml(CHARTER_YAML)
    backend = MuJoCoArm6DOFBackend(gui=False)
    guard = Guard(
        charter, audit=AuditLogger(tmp_path / "a.jsonl"), embodiment_id=backend.embodiment_id
    )
    arbiter = Arbiter(backend=backend, guard=guard, registry=reg)

    try:
        state = arbiter.dispatch("get_body_state", {})
        assert len(state["joints"]["position_rad"]) == 6
        assert state["gripper"]["holding_object"] is None
        assert state["gripper"]["opening_m"] > 0.05
        ee_before = state["end_effector"]["position_m"]

        ok = arbiter.dispatch("check_reachability", {"x": 0.20, "y": 0.20, "z": 0.18})
        assert ok["reachable"] is True
        assert ok["failure_kind"] is None
        assert "orientation_error_rad" in ok

        bad = arbiter.dispatch("check_reachability", {"x": 0.55, "y": 0.55, "z": 0.55})
        assert bad["reachable"] is False
        assert bad["failure_kind"] == "position_unreachable"
        assert bad["estimated_error_m"] > 0.1
        assert "orientation_error_rad" in bad

        # Non-executing check must not move the robot
        ee_after = arbiter.dispatch("get_body_state", {})["end_effector"]["position_m"]
        assert ee_after == ee_before
    finally:
        backend.close()


def test_get_body_state_cartesian() -> None:
    backend = MuJoCoTabletopBackend(gui=False)
    try:
        state = backend.execute("get_body_state", {})
        assert state["embodiment_id"] == "sim_tabletop_cartesian_v1"
        assert state["gripper"]["holding_object"] is None
        reach = backend.execute("check_reachability", {"x": 0.2, "y": 0.1, "z": 0.15})
        assert reach["reachable"] is True
        assert reach["failure_kind"] is None
        assert reach["orientation_error_rad"] == 0.0
        bad = backend.execute("check_reachability", {"x": 1.2, "y": 0.1, "z": 0.15})
        assert bad["reachable"] is False
        assert bad["failure_kind"] == "position_unreachable"
        # Closing fingers on empty table must never report static "world"
        backend.execute("move_to_pose", {"x": 0.0, "y": 0.0, "z": 0.02, "speed_scale": 0.5})
        backend.execute("set_gripper", {"state": "close", "force_limit": 15.0})
        assert backend.execute("get_body_state", {})["gripper"]["holding_object"] is None
    finally:
        backend.close()


def test_brain_prompt_injects_body_charter_and_supports_zero_hint(tmp_path: Path) -> None:
    reg = CapabilityRegistry()
    reg.load_yaml(ARM_IF)
    charter = Charter.from_yaml(CHARTER_YAML)
    body = BodyProfile.from_yaml(ARM_BODY)
    backend = MuJoCoArm6DOFBackend(gui=False)
    guard = Guard(charter, embodiment_id=backend.embodiment_id)
    arbiter = Arbiter(backend=backend, guard=guard, registry=reg)

    try:
        brain = OpenAIBrain(
            config=BrainConfig(api_key="test"),
            registry=reg,
            arbiter=arbiter,
            embodiment_id=backend.embodiment_id,
            body_profile=body,
            charter=charter,
            include_task_hints=False,
            client=SimpleNamespace(),
        )
        prompt = brain.build_system_prompt()
        assert "Body Profile (somi.body/v1)" in prompt
        assert "Active Safety Charter" in prompt
        assert "max_speed_scale: 0.5" in prompt
        assert "Task hint — for pick-and-place" not in prompt
    finally:
        backend.close()
