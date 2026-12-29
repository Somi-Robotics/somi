from __future__ import annotations

from pathlib import Path

import pytest

from somi.contracts.note import ExperienceMeta, ExperienceNote
from somi.core.errors import PluginError
from somi.core.registry import CapabilityRegistry
from somi.core.resources import TEMPLATE_DIR
from somi.plugins.drivers.mujoco_arm6dof.driver import MuJoCoArm6DOFBackend
from somi.plugins.memory import ExperienceEngine, MemoryStore
from somi.safety.arbiter import Arbiter
from somi.safety.guard import Charter, Guard

ROOT = Path(__file__).resolve().parents[2]
ARM_IF = ROOT / "src/somi/plugins" / "drivers" / "mujoco_arm6dof" / "interface.yaml"
EXP_IF = ROOT / "src/somi/plugins" / "memory" / "interface.yaml"
CHARTER_YAML = TEMPLATE_DIR / "charter.yaml"


def test_experience_engine_lifecycle_and_trust_gating(tmp_path: Path) -> None:
    engine = ExperienceEngine(tmp_path, embodiment_id="sim_arm6dof_v1")

    # 1. Propose creates unapproved candidate; hidden from default search/read
    created = engine.propose(
        topic="perception",
        title="感知缺失不能作为成功证据",
        lesson="- 目标从顶视消失可能是遮挡或夹在手中\n- 切换 side_cam 复检",
        scope="universal",
    )
    assert created["action"] == "created"
    entry_id = created["entry"]["entry_id"]
    assert created["entry"]["status"] == "candidate"
    assert created["entry"]["human_approved"] is False

    assert engine.search("遮挡")["matches"] == []
    assert engine.read_topic("perception")["entries"] == []
    assert len(engine.list_pending()) == 1

    # 2. Duplicate title merges new bullet without duplicating files
    merged = engine.propose(
        topic="perception",
        title="感知缺失不能作为成功证据",
        lesson="- 同时检查 holding_object 接触状态",
    )
    assert merged["action"] == "merged"
    assert len(merged["entry"]["lessons"]) == 3

    # 3. Human approval makes it visible to search_experience / read_experience
    engine.approve_entry("perception", entry_id)
    assert engine.list_pending() == []
    hits = engine.search("遮挡")["matches"]
    assert len(hits) == 1
    assert hits[0]["status"] == "reviewed"
    assert hits[0]["applicability"] == "universal"

    # 4. Three empirical successes promote reviewed -> verified
    for i in range(3):
        rev = engine.record_evidence(
            topic="perception",
            entry_id=entry_id,
            revision=hits[0]["revision"],
            run_id=f"trial-{i}",
            outcome="success",
        )
    assert rev.status == "verified"
    assert rev.successes == 3

    # 5. Editing lesson text drops status back to candidate & revokes approval
    edited = engine.revise(
        topic="perception",
        entry_id=entry_id,
        lesson="- 修改后的规则需要重新人工审阅",
    )
    assert edited["entry"]["status"] == "candidate"
    assert edited["entry"]["human_approved"] is False
    assert engine.search("修改后")["matches"] == []


def test_experience_engine_scope_and_coexistence_with_legacy_notes(tmp_path: Path) -> None:
    # Legacy somi.experience/v1 note in same experience/ directory
    store = MemoryStore(tmp_path)
    store.save_experience(
        ExperienceNote(
            meta=ExperienceMeta(
                schema_id="somi.experience/v1",
                task="legacy run",
                embodiment_id="sim_arm6dof_v1",
            ),
            body="- old trace",
        )
    )

    engine = ExperienceEngine(tmp_path, embodiment_id="sim_tabletop_cartesian_v1")
    res = engine.propose(
        topic="embodiments/arm6dof",
        title="IK 边缘可达性",
        lesson="- 边缘先调 check_reachability",
        scope="sim_arm6dof_v1",
    )
    engine.approve_entry("embodiments/arm6dof", res["entry"]["entry_id"])

    # Coexists cleanly: MemoryStore still sees 1 legacy note; ExperienceEngine sees 1 topic
    assert len(store.list_experiences()) == 1
    assert engine.list_topics() == ["embodiments/arm6dof"]
    hit = engine.search("check_reachability")["matches"][0]
    assert "reference_only" in hit["applicability"]

    with pytest.raises(PluginError):
        engine.propose(topic="../escape", title="bad", lesson="- nope")


def test_experience_tools_dispatch_through_arbiter_and_guard(tmp_path: Path) -> None:
    reg = CapabilityRegistry()
    reg.load_yaml(ARM_IF)
    reg.load_yaml(EXP_IF)
    charter = Charter.from_yaml(CHARTER_YAML)
    backend = MuJoCoArm6DOFBackend(gui=False)
    guard = Guard(charter, embodiment_id=backend.embodiment_id)
    arbiter = Arbiter(backend=backend, guard=guard, registry=reg)
    engine = ExperienceEngine(tmp_path, embodiment_id=backend.embodiment_id)
    arbiter.register_handlers(engine.as_tool_handlers())

    try:
        prop = arbiter.dispatch(
            "propose_experience",
            {
                "topic": "grasping",
                "title": "叠放抓取高度",
                "lesson": "- 按 top_z_m 计算抓取高度",
                "scope": "universal",
            },
        )
        eid = prop["entry"]["entry_id"]
        # Unapproved -> not returned to LLM search
        assert arbiter.dispatch("search_experience", {"query": "top_z_m"})["matches"] == []

        engine.approve_entry("grasping", eid)
        found = arbiter.dispatch("search_experience", {"query": "top_z_m"})["matches"]
        assert len(found) == 1 and found[0]["title"] == "叠放抓取高度"
    finally:
        backend.close()


def test_scope_tags_separate_same_title(tmp_path):
    engine = ExperienceEngine(tmp_path)
    propose = engine.as_tool_handlers()["propose_experience"]
    args = dict(topic="grasping", title="Grip", lesson="Observe first", object_shape="cube")
    a = propose(dict(args, task_kind="pick_place"))["entry"]
    engine.approve_entry("grasping", a["entry_id"])
    b = propose(dict(args, task_kind="handover"))["entry"]
    assert b["entry_id"] != a["entry_id"] and not b["human_approved"]
    visible = engine.read_topic("grasping")["entries"]
    assert len(visible) == 1 and visible[0]["task_kind"] == "pick_place"
    assert visible[0]["object_shape"] == "cube"
    with pytest.raises(PluginError):
        propose(dict(args, task_kind="bad\ntag"))
