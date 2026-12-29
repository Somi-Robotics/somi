"""Exercise the browser transport without a display, network or model key."""

from io import BytesIO
from threading import Event
from types import SimpleNamespace

import pytest

from somi.core.extensions.catalog import PluginCatalog
from somi.plugins.drivers.mujoco_vx300s.model import VX300S_VENDOR_XML
from somi.plugins.interfaces.studio.server import Handler, Studio
from somi.plugins.scenes.dual_handover.world import build_dual_vx300s_runtimes, handover_session

pytestmark = pytest.mark.skipif(not VX300S_VENDOR_XML.exists(), reason="VX300S assets missing")


@pytest.fixture
def ui(tmp_path):
    pair = build_dual_vx300s_runtimes(tmp_path / "vault")
    session = handover_session(pair, None)
    app = Studio(session, pair.world, PluginCatalog.discover(), "default", None)
    try:
        yield app
    finally:
        app.close()
        session.close()


def test_writer_and_replay(ui):
    state = ui.state("a")
    assert state["writer"] and not ui.state("b")["writer"]
    cmd = dict(action="task", channel="chat", text="/state", revision=state["revision"])
    with pytest.raises(ValueError):
        ui.command("b", cmd)
    ui.command("a", cmd)
    ui.job.join(3)
    assert [m["role"] for m in ui.messages] == ["user", "reply", "reply"]
    with pytest.raises(ValueError):
        ui.command("a", cmd)
    with pytest.raises(ValueError, match="未启用"):
        ui.command("a", dict(cmd, revision=ui.revision, text="hello"))


def test_disconnect_interrupts_both(ui):
    started = Event()

    def run(text, token, **kwargs):
        started.set()
        token.wait(3)
        return SimpleNamespace(reply="late", completed=True)

    ui.session.brain = SimpleNamespace(run=run, close=lambda: None)
    ui.model = "test"
    ui.command(
        "a", dict(action="task", channel="chat", text="wait", revision=ui.state("a")["revision"])
    )
    assert started.wait(2)
    ui.expires = 0
    ui.expire()
    ui.job.join(1)
    assert not ui.job.is_alive()
    assert ui.state("b")["manual"]
    assert all(m.arbiter.human_active for m in ui.session.members.values())
    assert not any(m["text"] == "late" for m in ui.messages)


def test_local_auth(ui):
    address = "127.0.0.1:8765"

    def request(host=address, origin="http://" + address, key=ui.secret):
        content = (
            f"POST /state HTTP/1.0\r\nHost: {host}\r\nOrigin: {origin}\r\n"
            f"Authorization: Bearer {key}\r\nX-Studio-Tab: tab\r\n"
            "Content-Type: application/json\r\nContent-Length: 2\r\n\r\n{}"
        )
        out = BytesIO()
        sock = SimpleNamespace(
            makefile=lambda *args: BytesIO(content.encode()),
            sendall=out.write,
            settimeout=lambda _: None,
        )
        Handler(sock, ("127.0.0.1", 1), SimpleNamespace(address=address, studio=ui))
        return out.getvalue().split()[1]

    assert request(host="invalid") == request(origin="null") == request(key="wrong") == b"403"
    assert not ui.writer
    assert request() == b"200"


def test_orbit_cache_is_view_specific_and_bounded(ui):
    frames = ui.frames
    view = [90, -35, 1.6, 0, 0, 0]
    assert frames.get("overview", view) is None
    frames.images[("overview", tuple(view), None)] = (2, b"first")
    assert frames.get("overview", view) == (2, b"first")
    for i in range(30):
        assert frames.get("overview", [i, *view[1:]]) is None
    assert len(frames.requested) <= 24
    assert not frames.images
    for bad in [[1], [0, 0, 0, 0, 0, 0], [float("nan"), *view[1:]], ["0", *view[1:]]]:
        with pytest.raises(ValueError):
            frames.get("overview", bad)


def test_signal_metadata_matches_live_values(ui):
    snapshot = ui.state("tab")
    for robot in snapshot["robots"].values():
        for signal in ui.meta["signals"]:
            assert signal["field"] in robot and signal["unit"]
    assert len(ui.meta["capabilities"]) == ui.meta["tools"]


def test_partial_content_before_completion(ui):
    started, finish = Event(), Event()

    def run(text, on_event, **kwargs):
        for kind, part in [("reasoning", "hidden"), ("content", "first"), ("content", " chunk")]:
            on_event("stream_delta", dict(kind=kind, text=part, turn=1))
        started.set()
        finish.wait(3)
        return SimpleNamespace(reply="first chunk done", completed=True)

    ui.session.brain = SimpleNamespace(run=run, close=lambda: None)
    ui.model = "test"
    ui.command(
        "a", dict(action="task", channel="chat", text="hello", revision=ui.state("a")["revision"])
    )
    try:
        assert started.wait(2)
        state = ui.state("a")
        assert state["busy"] and state["partial"] == "first chunk"
        assert [m["role"] for m in state["messages"]] == ["user"]
    finally:
        finish.set()
        ui.job.join(2)
    state = ui.state("a")
    assert not state["busy"] and not state["partial"]
    assert [m["text"] for m in state["messages"]] == ["hello", "first chunk done"]


def test_workspace_scopes_and_pending_review(ui):
    from somi.plugins.interfaces.studio.library import library_items

    left, right = ui.session.members.values()
    engine = right.exp_engine
    engine.propose(topic="grasping", title="Right grip", lesson="Check the grip first.")
    pending = library_items(right, "pending")
    assert any(row["title"] == "Right grip" for row in pending)
    assert not any(row["title"] == "Right grip" for row in library_items(left, "experience"))
    topic, entry = next((t, e) for t, e in engine.list_pending() if e.title == "Right grip")
    engine.approve_entry(topic, entry.entry_id)
    assert not any(row["title"] == "Right grip" for row in library_items(right, "pending"))
    assert any(
        row["title"] == "Right grip" and row["approved"]
        for row in library_items(right, "experience")
    )
    assert library_items(left, "guard")
    assert library_items(left, "caches") == []


def test_display_cameras_independent_of_operator_grants(ui):
    snap = ui.state("a")
    cmd = dict(action="camera_access", robot="arm_left", cameras=[], revision=snap["revision"])
    with pytest.raises(ValueError):
        ui.command("b", cmd)
    ui.command("a", cmd)
    state = ui.state("a")
    assert not state["robots"]["arm_left"]["cameras"]
    assert "arm_left__top_cam" in ui.meta["cameras"]
    assert state["robots"]["arm_right"]["cameras"]


def test_timeline_isolated_and_takeover_available(ui):
    import mujoco
    import numpy as np

    ui.state("a")
    ui.frames.history.capacity = 3
    world = ui.world
    step = ui.frames.history.stride
    world.step(step * 3)
    assert len(ui.frames.history.frames) == 3
    for invalid in (0, True, 0.5, -1, "1", step + 1):
        with pytest.raises(ValueError):
            ui.seek("a", invalid)
    ui.seek("b", step)
    assert not ui.replaying
    before = world.data.qpos.copy()
    snapshot = ui.seek("a", step)
    assert snapshot["sim_time"] < world.data.time
    assert set(snapshot["robots"]) == set(ui.session.members)
    scratch = mujoco.MjData(world.model)
    ui.frames.history.get(step).project(scratch)
    assert scratch.time == snapshot["sim_time"]
    assert np.array_equal(before, world.data.qpos)
    with pytest.raises(ValueError):
        ui.command("a", dict(action="task", text="/state", channel="c", revision=ui.revision))
    ui.command("a", dict(action="takeover", revision=ui.revision))
    assert ui.session.human_active
    live = ui.seek("a", None)
    assert not ui.replaying and live["revision"] == ui.revision > snapshot["revision"]
    ui.command("a", dict(action="release", revision=live["revision"]))
    assert not ui.session.human_active


def test_signal_grants_through_arbiter(ui):
    session = ui.session
    robot = session.members["arm_left"]
    session.configure_signals(["arm_left=joints"])
    observed = robot.arbiter.dispatch("get_body_state", {})
    assert "joints" in observed and "gripper" not in observed and "end_effector" not in observed
    assert "gripper" in session.members["arm_right"].arbiter.dispatch("get_body_state", {})
    state = ui.state("a")
    assert state["robots"]["arm_left"]["xyz"]
    assert state["robots"]["arm_left"]["signals"] == ["joints"]
    ui.command(
        "a", dict(action="signal_access", robot="arm_left", signals=[], revision=state["revision"])
    )
    assert "joints" not in robot.arbiter.dispatch("get_body_state", {})
    session.configure_signals(["arm_left=all"])
    assert "gripper" in robot.arbiter.dispatch("get_body_state", {})


@pytest.mark.parametrize("grant", ["joints", "none", "end_effector"])
def test_partial_state_and_motion_receipt(ui, grant, monkeypatch):
    ui.session.configure_signals(["arm_left=" + grant])

    def send(cmd):
        old = len(ui.messages)
        ui.command(
            "a", dict(action="task", channel="chat", text=cmd, revision=ui.state("a")["revision"])
        )
        ui.job.join(5)
        return list(ui.messages)[old + 1 :]

    replies = send("/state")
    assert len(replies) == 2 and all(r["role"] == "reply" for r in replies)
    assert "arm_right" in replies[1]["text"]
    original = ui.session.dispatch
    calls = []

    def dispatch(name, *args, **kwargs):
        calls.append(name)
        if name.endswith("get_body_state") and grant == "end_effector":
            raise TimeoutError
        return original(name, *args, **kwargs)

    monkeypatch.setattr(ui.session, "dispatch", dispatch)
    reply = send("/move arm_left 0.25 0.12 0.23")
    assert "已执行" in reply[0]["text"] and "未验证" in reply[0]["text"]
    assert calls.count("arm_left__move_to_pose") == 1
    assert (
        sum(
            e.tool == "move_to_pose" and e.event_type == "tool_call" and e.outcome == "ok"
            for e in ui.session.current.arbiter._audit.read_all()
        )
        == 1
    )
    rejected = send("/move arm_left 99 0 0")
    assert rejected[0]["role"] == "error"
    assert calls.count("arm_left__move_to_pose") == 2


def test_motion_response_lost_does_not_retry(ui, monkeypatch):
    original = ui.session.dispatch
    calls = []

    def lose_response(name, *args, **kwargs):
        calls.append(name)
        original(name, *args, **kwargs)
        raise TimeoutError

    monkeypatch.setattr(ui.session, "dispatch", lose_response)
    ui.command(
        "a",
        dict(
            action="task",
            channel="chat",
            text="/move arm_left 0.25 0.12 0.23",
            revision=ui.state("a")["revision"],
        ),
    )
    ui.job.join(5)
    assert calls == ["arm_left__move_to_pose"]
    assert "结果未知" in ui.messages[-1]["text"]
    events = ui.session.current.arbiter._audit.read_all()
    assert (
        sum(
            e.tool == "move_to_pose" and e.event_type == "tool_call" and e.outcome == "ok"
            for e in events
        )
        == 1
    )
