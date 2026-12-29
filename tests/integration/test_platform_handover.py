"""Positive and fail-closed local registration experiments."""

from __future__ import annotations

from contextlib import closing
from pathlib import Path

import pytest

from somi.core.errors import GuardRejectionError, PluginError
from somi.core.identity import RunIds
from somi.plugins.demos.platform_handover import LEFT, PLATE, RIGHT, Transfer
from somi.plugins.drivers.mujoco_vx300s.model import VX300S_VENDOR_XML
from somi.plugins.scenes.dual_handover.world import HandoverLayout, build_dual_vx300s_runtimes

pytestmark = pytest.mark.skipif(not VX300S_VENDOR_XML.exists(), reason="Requires VX300S assets")


@pytest.fixture
def rig(tmp_path, require_offscreen_gl):
    with closing(
        build_dual_vx300s_runtimes(
            tmp_path, layout=HandoverLayout(platform_yaw=0.04, right_yaw=-0.07)
        )
    ) as pair:
        ids = RunIds(robot_id="coordinator", world_id=pair.router.world_id)
        with (
            pair.arm_left.arbiter.task_context(ids.task_id, ids.run_id),
            pair.arm_right.arbiter.task_context(ids.task_id, ids.run_id),
        ):
            yield pair, Transfer(pair.router, pair.world.zones, ids)


def test_rotated_station_without_map(tmp_path: Path, require_offscreen_gl, monkeypatch):
    from somi.plugins.demos.platform_benchmark import trial
    from somi.plugins.simulators.mujoco.world import SharedMuJoCoWorld

    def no_truth(*args, **kwargs):
        raise AssertionError("No world body lookup during transfer")

    monkeypatch.setattr(SharedMuJoCoWorld, "body_world_pos", no_truth)
    row = trial(tmp_path, 10, -5)
    assert row["passed"], row.get("error")
    assert list(row["grip_ticks"]) == ["left", "plate", "right"]
    assert row["registration"]["passed"]
    assert [r for r in row["events"] if "reserved_by" in r or "released_by" in r] == [
        {"reserved_by": LEFT},
        {"released_by": LEFT},
        {"reserved_by": RIGHT},
        {"released_by": RIGHT},
    ]
    assert not any(e.get("tool") == "get_scene_objects" for e in row["events"])


@pytest.mark.parametrize("fault", ["identity", "occluded", "moved", "stale", "retained", "human"])
def test_invalid_registration_prevents_motion(rig, monkeypatch, fault):
    pair, controller = rig
    controller.align()
    original = pair.router.dispatch
    start = pair.world.tick
    motions = []

    def dispatch(name, *args, **kwargs):
        if name.endswith(("move_to_pose", "set_gripper")):
            motions.append(name)
        result = original(name, *args, **kwargs)
        if fault == "stale" and "platform" in result:
            result["platform"]["sampled_ns"] = 1
        return result

    monkeypatch.setattr(pair.router, "dispatch", dispatch)
    m = pair.world.model
    if fault == "identity":
        a = m.geom("origin_dot").rgba
        b = m.geom("axis_dot").rgba
        a[:], b[:] = b.copy(), a.copy()
    elif fault == "occluded":
        m.geom("key_dot").rgba[:] = [0.3, 0.3, 0.3, 1]
    elif fault == "moved":
        m.body(PLATE).pos[0] += 0.035
        pair.world.forward()
    elif fault == "retained":
        pair.world.zones.acquire(PLATE, RIGHT)
    elif fault == "human":
        pair.arm_right.arbiter.takeover()
    with pytest.raises((GuardRejectionError, PluginError, ValueError)) as failure:
        controller.transfer(LEFT)
    assert not motions and pair.world.tick == start
    assert pair.world.zones.owner(PLATE) == (RIGHT if fault == "retained" else LEFT)
    if fault == "human":
        assert not pair.arm_left.arbiter.human_active
        assert pair.arm_right.arbiter.human_active
    elif fault in ("identity", "occluded", "moved", "stale"):
        expected = "changed" if fault in ("stale", "moved") else fault
        assert "plate." + expected in str(failure.value)


def test_cannot_pick_before_release_or_replay_after_fault(rig):
    pair, controller = rig
    controller.align()
    with pytest.raises(GuardRejectionError, match="Sequence"):
        controller.transfer(RIGHT)
    pair.world.zones.acquire(PLATE, RIGHT)
    with pytest.raises(GuardRejectionError):
        controller.transfer(LEFT)
    pair.world.zones.release(PLATE, RIGHT)
    with pytest.raises(GuardRejectionError, match="Sequence"):
        controller.transfer(LEFT)
    assert pair.world.tick == 0
