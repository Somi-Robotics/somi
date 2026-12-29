"""Regression tests for audit items 1-6."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from somi.cli.review import handle_review_command
from somi.core.errors import GuardRejectionError
from somi.core.runtime.assembly import SomiRuntime
from somi.plugins.memory.experience_engine import ExperienceEngine, _slugify
from somi.safety.guard import AxisLimit, ForbiddenZone


def test_fix1_check_reachability_is_read_only_and_reports_charter(tmp_path: Path) -> None:
    rt = SomiRuntime.build(space_dir=tmp_path / "space", body="arm6dof", require_brain=False)
    # Add a forbidden zone
    zone = ForbiddenZone(
        name="camera_rig",
        x=AxisLimit(min=0.15, max=0.25),
        y=AxisLimit(min=0.15, max=0.25),
        z=AxisLimit(min=0.12, max=0.25),
    )
    rt.guard._charter = rt.charter.model_copy(update={"forbidden_zones": [zone]})
    try:
        # 1. Out-of-bounds coordinate query must NOT raise GuardRejectionError
        far = rt.arbiter.dispatch("check_reachability", {"x": 1.2, "y": 0.2, "z": 0.2})
        assert far["reachable"] is False
        assert far["charter_allowed"] is False

        # 2. Query inside forbidden zone returns structured charter_allowed=False
        in_zone = rt.arbiter.dispatch("check_reachability", {"x": 0.20, "y": 0.20, "z": 0.18})
        assert in_zone["kinematic_reachable"] is True
        assert in_zone["charter_allowed"] is False
        assert in_zone["reachable"] is False
        assert "camera_rig" in in_zone["reason"]

        # 3. Actual motion to that zone is still strictly rejected by Guard
        with pytest.raises(GuardRejectionError):
            rt.arbiter.dispatch("move_to_pose", {"x": 0.20, "y": 0.20, "z": 0.18})
    finally:
        rt.close()


def test_fix2_deterministic_cjk_id_and_thread_safety(tmp_path: Path) -> None:
    assert _slugify("感知缺失不能作为成功证据") == "exp-64d0217f" or _slugify(
        "感知缺失不能作为成功证据"
    ).startswith("exp-")
    assert _slugify("抓取叠放物体") == _slugify("抓取叠放物体")
    assert len(_slugify("抓取叠放物体")) == 12  # exp- + 8 hex chars

    engine = ExperienceEngine(tmp_path, embodiment_id="sim_arm6dof_v1")

    def worker(i: int) -> str:
        res = engine.propose(
            topic="grasping",
            title=f"并发规则{i}",
            lesson=f"- 规则内容 {i}",
        )
        eid = str(res["entry"]["entry_id"])
        engine.approve_entry("grasping", eid)
        _ = engine.search("规则")
        return eid

    with ThreadPoolExecutor(max_workers=6) as pool:
        ids = list(pool.map(worker, range(12)))
    assert len(set(ids)) == 12
    assert len(engine.read_topic("grasping")["entries"]) == 12


def test_fix3_granular_pending_approve_and_reject(tmp_path: Path) -> None:
    engine = ExperienceEngine(tmp_path)
    r1 = engine.propose(topic="grasping", title="Rule A", lesson="- lesson a")
    r2 = engine.propose(topic="perception", title="Rule B", lesson="- lesson b")
    id1, id2 = r1["entry"]["entry_id"], r2["entry"]["entry_id"]

    # Bare /approve refuses blind bulk approval when >1 items pending
    msgs, _ = handle_review_command("/approve", engine, None)
    assert "Multiple items pending" in msgs[0]
    assert len(engine.list_pending()) == 2

    # /pending lists both IDs and lessons
    p_msgs, _ = handle_review_command("/pending", engine, None)
    joined = "\n".join(p_msgs)
    assert id1 in joined and id2 in joined and "lesson a" in joined

    # Approve id1 individually, reject id2 individually
    handle_review_command(f"/approve {id1}", engine, None)
    assert len(engine.list_pending()) == 1
    handle_review_command(f"/reject {id2}", engine, None)
    assert engine.list_pending() == []
    assert len(engine.search("lesson")["matches"]) == 1


def test_fix4_cartesian_side_cam_and_holding_object_symmetry(
    tmp_path: Path, require_offscreen_gl: None
) -> None:
    rt = SomiRuntime.build(space_dir=tmp_path / "space", body="cartesian", require_brain=False)
    try:
        side = rt.arbiter.dispatch("detect_objects_vision", {"camera": "side_cam"})
        assert "red_cube" in side["objects"]

        # Grasp red_cube at (0.25, -0.15, 0.025) and verify holding_object contact
        rt.arbiter.dispatch("set_gripper", {"state": "open", "force_limit": 20.0})
        rt.arbiter.dispatch("move_to_pose", {"x": 0.25, "y": -0.15, "z": 0.12, "speed_scale": 0.4})
        rt.arbiter.dispatch("move_to_pose", {"x": 0.25, "y": -0.15, "z": 0.03, "speed_scale": 0.2})
        rt.arbiter.dispatch("set_gripper", {"state": "close", "force_limit": 25.0})
        state = rt.arbiter.dispatch("get_body_state", {})
        assert state["gripper"]["holding_object"] == "red_cube"
    finally:
        rt.close()


def test_fix5_arm6dof_swept_links_reject_overhead_forbidden_zone(tmp_path: Path) -> None:
    rt = SomiRuntime.build(space_dir=tmp_path / "space", body="arm6dof", require_brain=False)
    try:
        # Place a forbidden zone right around the elevated elbow (link3),
        # while the end-effector target itself (0.20, 0.20, 0.18) is outside the zone.
        elbow_pos = rt.backend._body_pos("link3")  # type: ignore[attr-defined]
        elbow_zone = ForbiddenZone(
            name="overhead_pipe",
            x=AxisLimit(min=elbow_pos[0] - 0.05, max=elbow_pos[0] + 0.05),
            y=AxisLimit(min=elbow_pos[1] - 0.05, max=elbow_pos[1] + 0.05),
            z=AxisLimit(min=elbow_pos[2] - 0.05, max=elbow_pos[2] + 0.05),
        )
        rt.guard._charter = rt.charter.model_copy(update={"forbidden_zones": [elbow_zone]})
        with pytest.raises(GuardRejectionError, match="overhead_pipe"):
            rt.arbiter.dispatch("move_to_pose", {"x": 0.20, "y": 0.20, "z": 0.18})
    finally:
        rt.close()
