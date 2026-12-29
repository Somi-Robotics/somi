from __future__ import annotations

from pathlib import Path

from typer.testing import CliRunner

from somi.cli.main import app
from somi.core.audit import AuditLogger
from somi.core.registry import CapabilityRegistry
from somi.core.resources import TEMPLATE_DIR
from somi.plugins.drivers.mujoco_tabletop.driver import MuJoCoTabletopBackend
from somi.plugins.memory.reflect import approve_experience, reflect_and_save, try_replay_cached
from somi.safety.arbiter import Arbiter
from somi.safety.guard import Charter, Guard

ROOT = Path(__file__).resolve().parents[2]
INTERFACE_YAML = ROOT / "src/somi/plugins" / "drivers" / "mujoco_tabletop" / "interface.yaml"
VISION_YAML = ROOT / "src/somi/plugins" / "perception" / "vision_tabletop" / "interface.yaml"
CHARTER_YAML = TEMPLATE_DIR / "charter.yaml"


def test_cli_init_creates_vault(tmp_path: Path) -> None:
    runner = CliRunner()
    vault = tmp_path / "my_space"
    res = runner.invoke(app, ["init", str(vault)])
    assert res.exit_code == 0
    assert (vault / "charter.yaml").is_file()
    assert (vault / "somi.yaml").is_file()


def test_pure_vision_excludes_ground_truth_tool() -> None:
    reg = CapabilityRegistry()
    reg.load_yaml(INTERFACE_YAML, exclude_tools={"get_scene_objects"})
    reg.load_yaml(VISION_YAML)
    names = {t.name for t in reg.list_tools()}
    assert "get_scene_objects" not in names
    assert "detect_objects_vision" in names


def test_reflect_approve_and_cache_replay(tmp_path: Path) -> None:
    reg = CapabilityRegistry()
    reg.load_yaml(INTERFACE_YAML)
    charter = Charter.from_yaml(CHARTER_YAML)
    audit = AuditLogger(tmp_path / "audit.jsonl")
    backend = MuJoCoTabletopBackend(gui=False)
    guard = Guard(charter, audit=audit, embodiment_id=backend.embodiment_id)
    arbiter = Arbiter(backend=backend, guard=guard, registry=reg, audit=audit)

    try:
        calls = [
            {
                "tool": "move_to_pose",
                "args": {"x": 0.1, "y": 0.0, "z": 0.15, "speed_scale": 0.3},
                "payload": {"ok": True},
            }
        ]
        note_path = reflect_and_save(
            task="hover center",
            embodiment_id=backend.embodiment_id,
            tool_calls=calls,
            space_dir=tmp_path,
            human_corrections=["nudged +0.01m z"],
            summary="Hovered safely",
        )
        # Draft is not replayed until approved
        miss = try_replay_cached(
            "hover center",
            embodiment_id=backend.embodiment_id,
            space_dir=tmp_path,
            arbiter=arbiter,
        )
        assert not miss.hit

        # Approve -> cache hit with 0 LLM calls
        approve_experience(note_path)
        hit = try_replay_cached(
            "hover center",
            embodiment_id=backend.embodiment_id,
            space_dir=tmp_path,
            arbiter=arbiter,
        )
        assert hit.hit and hit.llm_calls == 0 and hit.steps_executed == 1

        # Different embodiment must NOT replay cache
        other_body = try_replay_cached(
            "hover center",
            embodiment_id="other_robot_v2",
            space_dir=tmp_path,
            arbiter=arbiter,
        )
        assert not other_body.hit
    finally:
        backend.close()
