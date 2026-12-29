"""Knowledge, audit and replay must remain independent across sessions."""

import json
from unittest.mock import patch

import pytest

from somi.cli.review import handle_review_command
from somi.contracts.note import ExperienceNote
from somi.core.errors import ConfigError, GuardRejectionError, PluginError
from somi.core.runtime.assembly import SomiRuntime
from somi.plugins.memory import ExperienceEngine
from somi.plugins.memory.reflect import approve_experience, reflect_and_save, try_replay_cached


@pytest.fixture
def runtime(tmp_path):
    with patch(
        "somi.core.runtime.assembly.BrainConfig.from_env", side_effect=ConfigError("offline")
    ):
        rt = SomiRuntime.build(space_dir=tmp_path / "space", body="cartesian", require_brain=False)
    try:
        yield rt
    finally:
        rt.close()


def proposal(engine, topic="grasping"):
    return engine.propose(topic=topic, title="grip", lesson="Check contact")["entry"]["entry_id"]


def test_model_cannot_add_evidence(runtime):
    e = runtime.exp_engine
    key = proposal(e)
    e.approve_by_id(key)
    with pytest.raises(GuardRejectionError):
        runtime.arbiter.dispatch(
            "revise_experience",
            dict(topic="grasping", entry_id=key, lesson="Check contact", record_outcome="success"),
        )
    assert e.list_all_entries()[0][1].successes == 0


def test_revision_evidence(tmp_path):
    engine = ExperienceEngine(tmp_path)
    key = proposal(engine)
    engine.approve_by_id(key)
    args = dict(topic="grasping", entry_id=key, revision=1, outcome="success")
    engine.record_evidence(**args, run_id="a")
    engine = ExperienceEngine(tmp_path)
    with pytest.raises(PluginError):
        engine.record_evidence(**args, run_id="a")
    engine.record_evidence(**args, run_id="b")
    assert engine.record_evidence(**args, run_id="c").status == "verified"
    args["outcome"] = "failure"
    failed = engine.record_evidence(**args, run_id="d")
    assert failed.status == "candidate" and not failed.human_approved
    assert not engine.search("contact")["matches"]
    engine.revise(topic="grasping", entry_id=key, lesson="Verify after lifting")
    updated = engine.list_pending()[0][1]
    assert updated.revision == 2 and not updated.run_ids
    assert updated.successes == updated.failures == 0
    engine.approve_by_id(key)
    with pytest.raises(PluginError):
        engine.record_evidence(**args, run_id="e")


@pytest.mark.parametrize("cmd", ["/approve", "/reject"])
def test_topic_collision(tmp_path, cmd):
    engine = ExperienceEngine(tmp_path)
    for topic in ("grasping", "embodiments/arm6dof"):
        proposal(engine, topic)
    with pytest.raises(PluginError, match="ambiguous"):
        handle_review_command(cmd + " grip", engine, None)
    assert len(engine.list_pending()) == 2
    handle_review_command(cmd + " embodiments/arm6dof/grip", engine, None)
    assert [t for t, _ in engine.list_pending()] == ["grasping"]


def options(rt):
    return dict(
        task="move",
        embodiment_id=rt.backend.embodiment_id,
        space_dir=rt.space_dir,
        cache_dir=rt.traj_dir,
    )


def move():
    return dict(tool="move_to_pose", args=dict(x=0.1, y=0, z=0.25), payload=dict(ok=True))


def test_cross_session_review_and_revoke(runtime):
    opts = options(runtime)
    engine = runtime.exp_engine
    knowledge = dict(
        tool="propose_experience",
        args=dict(topic="grasping", title="bad", lesson="bad"),
        payload=dict(ok=True),
    )
    path = reflect_and_save(**opts, tool_calls=[move(), knowledge])
    other = ExperienceEngine(runtime.space_dir)
    items, _ = handle_review_command("/pending", other, None)
    key = items[0].split()[0]
    assert key.startswith("cache:") and "move_to_pose" in items[1]
    handle_review_command("/approve all", other, None)
    assert not try_replay_cached(**opts, arbiter=runtime.arbiter).hit
    handle_review_command("/approve " + key, other, None)
    result = try_replay_cached(**opts, arbiter=runtime.arbiter)
    assert result.hit and result.steps_executed == 1
    assert not engine.list_all_entries()
    handle_review_command("/reject " + key, other, None)
    assert not try_replay_cached(**opts, arbiter=runtime.arbiter).hit
    assert path.is_file()


def test_legacy_replay_rejected_before_first_motion(runtime):
    opts = options(runtime)
    path = reflect_and_save(**opts, tool_calls=[move()])
    note = ExperienceNote.from_markdown(path.read_text(encoding="utf-8"))
    note.meta.steps.append(dict(tool="revise_experience", args={}))
    path.write_text(note.to_markdown(), encoding="utf-8")
    approve_experience(path)
    result = try_replay_cached(**opts, arbiter=runtime.arbiter)
    assert not result.hit and result.steps_executed == 0
    assert runtime.backend.state()["ee_pos_m"][0] == 0


def test_recovered_tool_error_not_task_failure(runtime):
    opts = options(runtime)
    calls = [dict(tool="move_to_pose", args={}, payload=dict(ok=False)), move()]
    path = reflect_and_save(**opts, tool_calls=calls, summary="Recovered")
    trace = json.loads(path.read_text(encoding="utf-8"))
    assert trace["planner_completed"] and trace["tool_errors"] == 1
    assert trace["task_outcome"] == "unverified" and trace["calls"] == calls
    assert not list(runtime.traj_dir.glob("*.md"))
