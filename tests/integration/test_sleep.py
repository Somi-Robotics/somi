import json

import pytest
from typer.testing import CliRunner

from somi.cli.main import app
from somi.core.errors import ConfigError
from somi.plugins.learning.sleep import service as sleep


@pytest.fixture
def fixture(tmp_path, monkeypatch):
    monkeypatch.setenv("SOMI_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SOMI_SLEEP", raising=False)
    path = tmp_path / "report.json"
    ids = dict(task_id="t", run_id="r")
    row = dict(seed=42, group="blank", ids=ids, status="passed", physical_pass=True)
    path.write_text(
        json.dumps(dict(protocol="generalization/v2", pending=None, rows=[row], planned=1))
    )
    audit = tmp_path / "42-blank" / "audit" / "session.jsonl"
    audit.parent.mkdir(parents=True)
    event = dict(
        **ids,
        event_type="tool_call",
        actor="brain",
        tool="set_gripper",
        args={"state": "close", "other": "private"},
    )
    events = [dict(event, action_id=i) for i in ("a", "a", "b", None)]
    events.extend(dict(event, event_type=k) for k in ("guard_reject", "human_takeover"))
    audit.write_text("".join(json.dumps(e) + "\n" for e in events))
    return path, audit


def test_switch_and_deduplication(fixture, monkeypatch):
    path, audit = fixture
    before = audit.read_bytes()
    runner = CliRunner()
    assert "OFF" in runner.invoke(app, ["sleep", "status"]).output
    assert runner.invoke(app, ["sleep", "run", str(path)]).exit_code == 2
    assert not sleep.setting().parent.exists()
    assert "ON" in runner.invoke(app, ["sleep", "on"]).output
    report = sleep.review(path)
    stamp = report.stat().st_mtime_ns
    result = json.loads(report.read_text(encoding="utf-8"))
    row = result["runs"][0]
    assert row["calls"] == row["closes"] == 2
    assert row["duplicates"] == row["missing_ids"] == row["rejections"] == row["interventions"] == 1
    assert "private" not in str(result)
    assert sleep.review(path) == report and report.stat().st_mtime_ns == stamp
    assert before == audit.read_bytes()
    monkeypatch.setenv("SOMI_SLEEP", "off")
    assert not sleep.enabled()
    assert runner.invoke(app, ["sleep", "off"]).exit_code == 0
    monkeypatch.delenv("SOMI_SLEEP")
    assert not sleep.enabled()


def test_incomplete_and_mismatched(fixture):
    path, audit = fixture
    sleep.switch(True)
    data = json.loads(path.read_text())
    path.write_text(json.dumps(dict(data, pending={"seed": 1})))
    with pytest.raises(ConfigError):
        sleep.review(path)
    path.write_text(json.dumps(data))
    audit.write_text(audit.read_text().replace('"r"', '"wrong"'))
    with pytest.raises(ConfigError):
        sleep.review(path)
    assert not (sleep.setting().parent / "reviews").exists()


def test_disable_during_review(fixture, monkeypatch):
    path, _ = fixture
    sleep.switch(True)
    original = sleep.analyze

    def cancel(*args):
        result = original(*args)
        sleep.switch(False)
        return result

    monkeypatch.setattr(sleep, "analyze", cancel)
    with pytest.raises(ConfigError):
        sleep.review(path)
    assert not (sleep.setting().parent / "reviews").exists()


def test_idle_timer_interrupt_and_deadline():
    from threading import Event

    from somi.core.scheduler.idle import IdleJob

    now = [0.0]
    job = IdleJob(lambda: now[0])
    started = Event()
    release = Event()
    ended = Event()

    def slow(cancelled):
        started.set()
        release.wait(2)
        if cancelled():
            ended.set()
        return "discard"

    job.arm(slow)
    for t, safe in [(0, True), (1, False), (2, True), (6, True), (7, True)]:
        now[0] = t
        assert job.poll(safe=safe, delay=2) is None
        assert not started.is_set()
    now[0] = 9
    job.poll(safe=True, delay=2)
    assert started.wait(1)
    job.cancel()
    release.set()
    assert ended.wait(1)
    assert job.poll(safe=True, delay=2) is None
    job = IdleJob(lambda: now[0])
    started.clear()
    ended.clear()
    release.clear()
    job.arm(slow)
    for t in range(10, 22):
        now[0] = t
        assert job.poll(safe=True, delay=1) is None
        if t == 11:
            assert started.wait(1)
    release.set()
    assert ended.wait(1)
    assert job.state == "off"


def test_idle_review_real_session(tmp_path, monkeypatch):
    import time

    from somi.core.runtime.assembly import SomiRuntime
    from somi.core.runtime.session import SomiSession
    from somi.plugins.drivers.mujoco_vx300s.model import VX300S_VENDOR_XML
    from somi.plugins.interfaces.tui.idle_review import IdleReview

    if not VX300S_VENDOR_XML.exists():
        pytest.skip("VX300S assets required")
    monkeypatch.setenv("SOMI_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SOMI_SLEEP", raising=False)
    rt = SomiRuntime.build(space_dir=tmp_path / "robot", body="vx300s", brain_mode="disabled")
    session = SomiSession.single(rt)
    try:
        runner = CliRunner()
        assert runner.invoke(app, ["sleep", "on", "--idle-after", "1"]).exit_code == 0
        assert sleep.idle_delay() == 1
        notifications = rt.events.subscribe("sleep.interrupted", "sleep.started", "sleep.completed")
        idle = IdleReview(session)
        now = [0.0]
        idle.job.clock = lambda: now[0]

        def task():
            ids = session.identity.new_run()
            idle.begin(session.token)
            with session.task(ids, session.token):
                rt.arbiter.dispatch("get_body_state", {}, actor="demo")
                assert not rt.arbiter.idle()
            idle.finish(ids)
            assert idle.job.state == "waiting"
            return ids

        task()
        idle.poll(False)
        runner.invoke(app, ["sleep", "wake"])
        idle.poll(False)
        assert idle.job.state == "off" and not sleep.latest().exists()
        ids = task()
        with monkeypatch.context() as patch:
            patch.setattr(rt.backend, "_grasp_state", lambda: {"contact": "bilateral"})
            for _ in range(2):
                now[0] += 1
                idle.poll(False)
                assert idle.job.state == "waiting"
        rt.arbiter.leases.acquire("other", {"body": "exclusive"}, 10**10)
        for _ in range(3):
            now[0] += 1
            idle.poll(False)
            assert idle.job.state == "waiting"
        rt.arbiter.leases.release("other")
        idle.poll(False)
        now[0] += 1
        idle.poll(False)
        for _ in range(100):
            time.sleep(0.01)
            idle.poll(False)
            if idle.job.state != "running":
                break
        assert idle.job.state == "ready"
        assert [e.name for e in notifications.poll()] == [
            "sleep.interrupted",
            "sleep.started",
            "sleep.completed",
        ]
        result = json.loads(sleep.latest().read_text(encoding="utf-8"))
        assert result["calls"] == 1 and result["task_id"] == ids.task_id
        assert result["physical_pass"] is None
        task()
        rt.arbiter.takeover()
        idle.poll(False)
        assert idle.job.state == "off"
    finally:
        session.close()


def test_reflection_signals_are_evidence_not_success(fixture):
    sleep.switch(True)

    def event(i, camera, ok=True):
        return json.dumps(
            dict(
                task_id="t",
                run_id="r",
                event_type="tool_call",
                actor="brain",
                tool="detect_objects_vision",
                action_id=str(i),
                outcome="ok" if ok else "error",
                args={"camera": camera},
            )
        )

    events = [event(1, "a", False), event(2, "a"), event(3, "b"), event(4, "b"), event(5, "b")]
    result = sleep.analyze("\n".join(events).encode(), ("t", "r"))
    assert result["max_same_camera_streak"] == 3
    assert result["later_same_tool_ok"] == 1 and result["evidence_lines"] == [1, 5]
    assert "physical_pass" not in result


def test_sleep_marker_has_exact_bytes_on_all_platforms(fixture):
    sleep.switch(True)
    assert sleep.setting().read_bytes() == b"on\n"
    sleep.setting().write_bytes(b"on\nextra")
    assert not sleep.enabled()
