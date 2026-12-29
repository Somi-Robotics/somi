"""Runtime identity isolation, attribution and legacy compatibility."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from unittest.mock import patch

import pytest

from somi.cli.review import handle_review_command
from somi.contracts.note import ExperienceNote
from somi.core.audit import AuditEvent
from somi.core.errors import ConfigError, PluginError
from somi.core.identity import RobotIdentity
from somi.core.runtime.assembly import SomiRuntime
from somi.core.workspace.paths import ensure_vault
from somi.plugins.memory.reflect import approve_experience, reflect_and_save, try_replay_cached


@pytest.fixture
def build(tmp_path):
    space = tmp_path / "vault"
    ensure_vault(space)
    with (
        ExitStack() as stack,
        patch(
            "somi.core.runtime.assembly.BrainConfig.from_env", side_effect=ConfigError("offline")
        ),
    ):

        def create(**kwargs):
            rt = SomiRuntime.build(space_dir=space, require_brain=False, **kwargs)
            stack.callback(rt.close)
            return rt

        yield create


@pytest.mark.parametrize("body", ["cartesian", "arm6dof"])
def test_correlation(build, body):
    rt = build(body=body, robot_id="left", world_id="lab")
    with rt.identity.run(task_id="handover") as ids:
        attrs = ids.model_dump()
        state = rt.arbiter.dispatch("get_body_state", {})
        assert attrs.items() <= state.items()
        assert state["end_effector"]["frame"] == "base_link"
        prop = rt.arbiter.dispatch(
            "propose_experience", dict(topic="grasping", title="lift", lesson="Check grip")
        )
        assert attrs.items() <= prop["entry"].items()
        assert rt.exp_engine.list_pending()[0][1].origin == ids
        path = reflect_and_save(
            task="lift",
            space_dir=rt.space_dir,
            cache_dir=rt.traj_dir,
            embodiment_id=rt.backend.embodiment_id,
            ids=ids,
            tool_calls=[
                dict(tool="move_to_pose", args=dict(x=0.2, y=0.2, z=0.18), payload=dict(ok=True))
            ],
        )
        assert (
            attrs.items()
            <= ExperienceNote.from_markdown(path.read_text(encoding="utf-8"))
            .meta.model_dump()
            .items()
        )
        assert (
            attrs.items()
            <= json.loads((rt.space_dir / "audit/runs.jsonl").read_text(encoding="utf-8")).items()
        )
        events = rt.audit.read_all()
        assert events and all(attrs.items() <= e.model_dump().items() for e in events)
    with rt.identity.run(task_id="handover") as retry:
        assert retry.run_id != ids.run_id and retry.task_id == ids.task_id
    with rt.identity.run() as fresh:
        assert fresh.task_id != ids.task_id


def test_shared_vault_no_cross_replay(build):
    a = build(body="cartesian", robot_id="left", world_id="lab")
    b = build(body="cartesian", robot_id="right", world_id="lab")
    c = build(body="cartesian", robot_id="left", world_id="other")
    kw = dict(
        task="move",
        space_dir=a.space_dir,
        cache_dir=a.traj_dir,
        embodiment_id=a.backend.embodiment_id,
    )
    with a.identity.run(task_id="handover") as ids, b.identity.run(task_id="handover") as partner:
        assert ids.task_id == partner.task_id and ids.run_id != partner.run_id
        path = reflect_and_save(
            **kw,
            ids=ids,
            tool_calls=[
                dict(tool="move_to_pose", args=dict(x=0.1, y=0, z=0.25), payload={"ok": True})
            ],
        )
    assert "Nothing pending" in handle_review_command("/pending", b.exp_engine, None)[0][0]
    key = handle_review_command("/caches", b.exp_engine, None)[0][0].split()[0]
    with pytest.raises(PluginError):
        handle_review_command("/reject " + key, b.exp_engine, None)
    approve_experience(path)
    for rt in (b, c):
        assert not try_replay_cached(**kw, arbiter=rt.arbiter).hit
        assert rt.backend.state()["ee_pos_m"][0] == 0
    assert try_replay_cached(**kw, arbiter=a.arbiter).hit
    replay = json.loads(
        (a.space_dir / "audit/runs.jsonl").read_text(encoding="utf-8").splitlines()[-1]
    )
    assert replay["run_id"] != ids.run_id
    assert replay["run_id"] == a.audit.read_all()[-1].run_id


def test_parallel_scopes(build):
    rt = build()

    def read(task):
        with rt.identity.run(task_id=task):
            return rt.arbiter.dispatch("get_body_state", {})["task_id"]

    with ThreadPoolExecutor(2) as pool:
        assert list(pool.map(read, ["a", "b"])) == ["a", "b"]


def test_config_and_legacy_data(tmp_path, build):
    old = tmp_path / "vault" / "somi.yaml"
    old.write_text("schema: somi.vault/v1\n", encoding="utf-8")
    first = RobotIdentity.load(old.parent, "arm")
    assert first == RobotIdentity.load(old.parent, "arm")
    assert first.robot_id != RobotIdentity.load(tmp_path, "arm").robot_id
    assert first.matches_cache(None, None)
    assert AuditEvent.model_validate({"event_type": "tool_call", "actor": "brain"}).robot_id is None
    legacy = """---
schema: somi.experience/v1
task: move
status: reviewed
embodiment_id: old
used_tools: []
outcome: partial
steps: []
reviewed_digest: ''
---
old note
"""
    assert (
        ExperienceNote.from_markdown(legacy).digest() == hashlib.sha256(legacy.encode()).hexdigest()
    )
    old.write_text("robot_id: arm_left\nworld_id: bench\nmount_pose: {xyz_m: [1,2,3]}\n")
    rt = build()
    state = rt.arbiter.dispatch("get_body_state", {})
    assert state["robot_id"] == "arm_left" and state["world_id"] == "bench"
    assert state["mount_pose"]["xyz_m"] == [1, 2, 3]
    assert not rt.identity.robot.matches_cache(None, None)
    old.write_text("mount_pose: {xyz_m: [.nan, 0, 0]}\n")
    with pytest.raises(ConfigError):
        build()
