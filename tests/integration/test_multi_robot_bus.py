from __future__ import annotations

import math
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from threading import Event
from typing import Any
from unittest.mock import patch

import pytest

from somi.contracts.capability import ToolSpec
from somi.core.bus import BusToolRouter, InMemoryBus, parse_namespaced_tool
from somi.core.errors import ConfigError, GuardRejectionError, PluginError
from somi.core.runtime.assembly import SomiRuntime
from somi.core.workspace.paths import ensure_vault
from somi.safety.guard import Charter, CoordinationPolicy


@pytest.fixture
def make_runtime(tmp_path: Path):
    space = tmp_path / "vault"
    ensure_vault(space)
    with (
        ExitStack() as stack,
        patch(
            "somi.core.runtime.assembly.BrainConfig.from_env", side_effect=ConfigError("offline")
        ),
    ):

        def create(
            robot_id: str,
            world_id: str = "lab",
            body: str = "cartesian",
            *,
            peer_pause: bool = True,
        ) -> SomiRuntime:
            rt = SomiRuntime.build(
                space_dir=space,
                body=body,
                require_brain=False,
                robot_id=robot_id,
                world_id=world_id,
                audit_filename=f"{robot_id}.jsonl",
            )
            if not peer_pause:
                updated = rt.charter.model_copy(
                    update={"coordination": CoordinationPolicy(peer_pause_on_takeover=False)}
                )
                rt.charter = updated
                rt.guard._charter = updated
            stack.callback(rt.close)
            return rt

        yield create


def test_bus_discovery_and_namespaced_tool_routing(make_runtime) -> None:
    bus = InMemoryBus()
    rt_left = make_runtime("arm_left", world_id="lab", body="cartesian")
    rt_right = make_runtime("arm_right", world_id="lab", body="arm6dof")
    rt_other = make_runtime("arm_other", world_id="other_lab", body="cartesian")

    rt_left.connect_bus(bus)
    rt_right.connect_bus(bus)
    rt_other.connect_bus(bus)

    router = BusToolRouter(bus, world_id="lab", caller_id="coord_01")
    registry = router.build_registry()
    names = {t.name for t in registry.list_tools()}

    assert "arm_left__move_to_pose" in names
    assert "arm_right__move_to_pose" in names
    assert "arm_other__move_to_pose" not in names

    # Full parameter schema preserved through namespacing
    openai_tools = {t["function"]["name"]: t["function"] for t in router.to_openai_tools()}
    move_fn = openai_tools["arm_left__move_to_pose"]
    assert "[robot_id=arm_left, body=sim_tabletop_cartesian_v1]" in move_fn["description"]
    assert "unit=m" in move_fn["parameters"]["properties"]["x"]["description"]
    assert set(move_fn["parameters"]["required"]) == {"x", "y", "z"}

    # Route calls to both robots under shared task_id
    res_left = router.dispatch(
        "arm_left__move_to_pose", {"x": 0.12, "y": 0.0, "z": 0.22}, task_id="handover_01"
    )
    res_right = router.dispatch(
        "arm_right__move_to_pose", {"x": 0.20, "y": 0.20, "z": 0.18}, task_id="handover_01"
    )
    assert res_left["reached_pos_m"][0] == pytest.approx(0.12, abs=0.03)
    assert res_right["reached_pos_m"][0] == pytest.approx(0.20, abs=0.03)

    # Audit logs correlate shared task_id with distinct robot_id, run_id and action_id
    left_call = [e for e in rt_left.audit.read_all() if e.event_type == "tool_call"][-1]
    right_call = [e for e in rt_right.audit.read_all() if e.event_type == "tool_call"][-1]
    assert left_call.task_id == right_call.task_id == "handover_01"
    assert left_call.robot_id == "arm_left"
    assert right_call.robot_id == "arm_right"
    assert left_call.run_id != right_call.run_id
    assert left_call.action_id and right_call.action_id
    assert left_call.action_id != right_call.action_id

    # Guard rejections propagate over the bus as GuardRejectionError
    with pytest.raises(GuardRejectionError) as exc_info:
        router.dispatch(
            "arm_right__move_to_pose", {"x": 0.20, "y": 0.20, "z": -0.05}, task_id="handover_01"
        )
    assert exc_info.value.rule == "interface.move_to_pose.z.range"

    # Cross-world call refused
    with pytest.raises(PluginError, match="belongs to world"):
        router.dispatch("arm_other__get_body_state", {})

    with pytest.raises(PluginError):
        parse_namespaced_tool("invalid_name")

    assert set(router.finish_task("handover_01")) == {"arm_left", "arm_right"}
    bus.close()


def _attach_controlled_wait_tool(
    rt: SomiRuntime,
    started: Event,
    release: Event,
    finished: Event,
    *,
    hang_timeout_s: float = 10.0,
) -> None:
    """Register a deterministic blocking tool controlled by explicit start/release/cancel."""
    from somi.contracts.capability import InterfaceSpec, PluginMeta

    rt.registry.register(
        InterfaceSpec(
            schema_id="somi.interface/v1",
            plugin=PluginMeta(
                id=f"slow_{rt.identity.robot.robot_id}", kind="capability", version="0.1.0"
            ),
            tools=[
                ToolSpec(name="hold_work", summary="Simulated long step", capability="test.hold")
            ],
        )
    )

    def _hold(_args: dict[str, Any]) -> dict[str, Any]:
        started.set()
        cancel = rt.backend.cancel_event
        assert cancel is not None
        deadline = time.monotonic() + hang_timeout_s
        while time.monotonic() < deadline:
            if cancel.is_set():
                raise GuardRejectionError("cancelled by event", rule="arbiter.human_preempted")
            if release.is_set():
                finished.set()
                return {"done": True}
            cancel.wait(timeout=0.01)
        raise TimeoutError("hold_work timed out waiting for cancel or release")

    rt.arbiter.register_handlers({"hold_work": _hold})


def test_same_task_chained_pause_isolates_unrelated_tasks(make_runtime) -> None:
    bus = InMemoryBus()
    rt_left = make_runtime("arm_left", world_id="lab")
    rt_right = make_runtime("arm_right", world_id="lab")
    rt_cleaner = make_runtime("arm_cleaner", world_id="lab")

    left_started, left_release, left_done = Event(), Event(), Event()
    right_started, right_release, right_done = Event(), Event(), Event()
    clean_started, clean_release, clean_done = Event(), Event(), Event()

    _attach_controlled_wait_tool(rt_left, left_started, left_release, left_done)
    _attach_controlled_wait_tool(rt_right, right_started, right_release, right_done)
    _attach_controlled_wait_tool(rt_cleaner, clean_started, clean_release, clean_done)

    rt_left.connect_bus(bus)
    rt_right.connect_bus(bus)
    rt_cleaner.connect_bus(bus)

    router = BusToolRouter(bus, world_id="lab")

    with ThreadPoolExecutor(max_workers=3) as pool:
        f_left = pool.submit(router.dispatch, "arm_left__hold_work", {}, task_id="handover")
        f_right = pool.submit(router.dispatch, "arm_right__hold_work", {}, task_id="handover")
        f_clean = pool.submit(router.dispatch, "arm_cleaner__hold_work", {}, task_id="cleaning")

        assert left_started.wait(5.0)
        assert right_started.wait(5.0)
        assert clean_started.wait(5.0)

        # Human takes over left arm mid-handover
        rt_left.arbiter.takeover("operator grabbed left arm")

        with pytest.raises(GuardRejectionError):
            f_left.result(timeout=5.0)
        with pytest.raises(GuardRejectionError):
            f_right.result(timeout=5.0)

        # Release cleaner explicitly after verifying peer pause isolated it
        clean_release.set()
        clean_res = f_clean.result(timeout=5.0)
        assert clean_res == {"done": True}
        assert clean_done.is_set()

    # Left arm entered human takeover; right arm only paused (NOT human_active)
    assert rt_left.arbiter.human_active is True
    assert rt_right.arbiter.human_active is False
    assert rt_right.backend.state()["estopped"] is True

    # Right arm's audit recorded peer_pause with its own robot_id and shared task_id
    peer_pauses = [e for e in rt_right.audit.read_all() if e.event_type == "peer_pause"]
    assert len(peer_pauses) == 1
    assert peer_pauses[0].robot_id == "arm_right"
    assert peer_pauses[0].task_id == "handover"
    assert peer_pauses[0].action_id is not None

    # Further calls to the paused task on right arm are rejected
    with pytest.raises(GuardRejectionError) as exc_info:
        router.dispatch("arm_right__get_body_state", {}, task_id="handover")
    assert exc_info.value.rule == "bus.peer_takeover"

    # A brand-new task on right arm works without requiring /release
    fresh = router.dispatch("arm_right__get_body_state", {}, task_id="next_job")
    assert fresh["task_id"] == "next_job"
    bus.close()


def test_charter_can_disable_peer_pause(make_runtime) -> None:
    bus = InMemoryBus()
    rt_left = make_runtime("arm_left", world_id="lab")
    rt_right = make_runtime("arm_right", world_id="lab", peer_pause=False)

    assert isinstance(rt_right.guard.charter, Charter)
    assert rt_right.guard.charter.coordination.peer_pause_on_takeover is False

    left_started, left_release, left_done = Event(), Event(), Event()
    right_started, right_release, right_done = Event(), Event(), Event()
    _attach_controlled_wait_tool(rt_left, left_started, left_release, left_done)
    _attach_controlled_wait_tool(rt_right, right_started, right_release, right_done)

    rt_left.connect_bus(bus)
    rt_right.connect_bus(bus)
    router = BusToolRouter(bus, world_id="lab")

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_left = pool.submit(router.dispatch, "arm_left__hold_work", {}, task_id="handover")
        f_right = pool.submit(router.dispatch, "arm_right__hold_work", {}, task_id="handover")

        assert left_started.wait(5.0)
        assert right_started.wait(5.0)
        rt_left.arbiter.takeover("operator grabbed left arm")

        with pytest.raises(GuardRejectionError):
            f_left.result(timeout=5.0)

        # Explicitly allow right arm to complete normally once takeover is verified
        right_release.set()
        assert f_right.result(timeout=5.0) == {"done": True}
        assert right_done.is_set()

    assert rt_right.arbiter.human_active is False
    assert not any(e.event_type == "peer_pause" for e in rt_right.audit.read_all())
    bus.close()


def test_takeover_between_actions_during_llm_wait_pauses_peer(make_runtime) -> None:
    """Task lifecycle stays attached between tool calls so takeover still pauses peers."""
    bus = InMemoryBus()
    rt_left = make_runtime("arm_left", world_id="lab")
    rt_right = make_runtime("arm_right", world_id="lab")

    right_started, right_release, right_done = Event(), Event(), Event()
    _attach_controlled_wait_tool(rt_right, right_started, right_release, right_done)

    rt_left.connect_bus(bus)
    rt_right.connect_bus(bus)
    router = BusToolRouter(bus, world_id="lab")

    # Left arm completes an action and is now idle (simulating waiting for next LLM turn).
    router.dispatch("arm_left__get_body_state", {}, task_id="handover")
    assert rt_left.arbiter.active_action_id is None
    assert rt_left.arbiter.active_task_id == "handover"

    with ThreadPoolExecutor(max_workers=1) as pool:
        f_right = pool.submit(router.dispatch, "arm_right__hold_work", {}, task_id="handover")
        assert right_started.wait(5.0)

        # Human takes over left arm while it has NO in-flight tool call.
        rt_left.arbiter.takeover("takeover during LLM wait")

        with pytest.raises(GuardRejectionError):
            f_right.result(timeout=5.0)

    assert rt_left.arbiter.human_active is True
    assert rt_right.arbiter.human_active is False
    assert rt_right.backend.state()["estopped"] is True

    # Delayed LLM tool call for the same task is also rejected on right arm.
    with pytest.raises(GuardRejectionError) as exc_info:
        router.dispatch("arm_right__get_body_state", {}, task_id="handover")
    assert exc_info.value.rule == "bus.peer_takeover"

    # Left takeover recorded handover task_id with action_id=None (between actions).
    left_takeover = [e for e in rt_left.audit.read_all() if e.event_type == "human_takeover"][-1]
    assert left_takeover.robot_id == "arm_left"
    assert left_takeover.task_id == "handover"
    assert left_takeover.action_id is None

    bus.close()


def test_audit_attribution_stop_motion_and_explicit_resume(make_runtime) -> None:
    bus = InMemoryBus()
    rt_left = make_runtime("arm_left", world_id="lab")
    rt_right = make_runtime("arm_right", world_id="lab")
    rt_left.connect_bus(bus)
    rt_right.connect_bus(bus)
    router = BusToolRouter(bus, world_id="lab")

    # Both robots participate in "handover".
    router.dispatch("arm_left__get_body_state", {}, task_id="handover")
    router.dispatch("arm_right__get_body_state", {}, task_id="handover")

    # Local stop_motion stops ONLY arm_left and does NOT trigger takeover or peer_pause.
    stop_res = router.dispatch("arm_left__stop_motion", {}, task_id="handover")
    assert stop_res["estopped"] is True
    assert rt_left.arbiter.human_active is False
    assert rt_right.backend.state()["estopped"] is False
    assert not any(e.event_type == "peer_pause" for e in rt_right.audit.read_all())

    # Now human takeover on arm_left pauses arm_right (even while both are between actions).
    rt_left.arbiter.takeover("operator paused")
    assert rt_left.arbiter.human_active is True
    assert rt_right.arbiter.human_active is False
    assert rt_right.backend.state()["estopped"] is True

    # Cannot resume while peer is still in human takeover.
    with pytest.raises(GuardRejectionError) as exc_info:
        router.resume_task("handover")
    assert exc_info.value.rule == "bus.peer_human_active"

    # Releasing arm_left does NOT automatically unpause handover on arm_right.
    rt_left.arbiter.release()
    with pytest.raises(GuardRejectionError) as exc_info:
        router.dispatch("arm_right__get_body_state", {}, task_id="handover")
    assert exc_info.value.rule == "bus.peer_takeover"

    # Verify audit attribution on both robots (no cross-robot leakage).
    left_events = rt_left.audit.read_all()
    right_events = rt_right.audit.read_all()
    assert all(e.robot_id == "arm_left" and e.world_id == "lab" for e in left_events)
    assert all(e.robot_id == "arm_right" and e.world_id == "lab" for e in right_events)

    peer_pause = [e for e in right_events if e.event_type == "peer_pause"][-1]
    assert peer_pause.task_id == "handover"
    assert peer_pause.run_id is not None

    rejected = [
        e for e in right_events if e.event_type == "guard_reject" and e.rule == "bus.peer_takeover"
    ][-1]
    assert rejected.task_id == "handover"
    assert rejected.run_id is not None

    # Explicit resume clears the latch and allows the task to continue.
    resumed = router.resume_task("handover")
    assert resumed["arm_right"] is True
    state = router.dispatch("arm_right__get_body_state", {}, task_id="handover")
    assert state["task_id"] == "handover"
    bus.close()


def test_real_mujoco_dual_arm_motion_chained_pause(make_runtime) -> None:
    bus = InMemoryBus()
    rt_left = make_runtime("arm_left", world_id="lab", body="cartesian")
    rt_right = make_runtime("arm_right", world_id="lab", body="arm6dof")

    rt_left.connect_bus(bus)
    rt_right.connect_bus(bus)
    router = BusToolRouter(bus, world_id="lab")

    left_moved = Event()
    right_moved = Event()

    orig_left_step = rt_left.backend._step  # type: ignore[attr-defined]
    orig_right_step = rt_right.backend._step  # type: ignore[attr-defined]
    left_steps = 0
    right_steps = 0

    def tracked_left_step(n: int = 1) -> None:
        nonlocal left_steps
        left_steps += n
        if left_steps >= 5:
            left_moved.set()
        orig_left_step(n)

    def tracked_right_step(n: int = 1) -> None:
        nonlocal right_steps
        right_steps += n
        if right_steps >= 5:
            right_moved.set()
        orig_right_step(n)

    rt_left.backend._step = tracked_left_step  # type: ignore[attr-defined]
    rt_right.backend._step = tracked_right_step  # type: ignore[attr-defined]

    target_left = (0.35, 0.0, 0.25)
    target_right = (0.20, 0.25, 0.18)

    with ThreadPoolExecutor(max_workers=2) as pool:
        f_left = pool.submit(
            router.dispatch,
            "arm_left__move_to_pose",
            {"x": target_left[0], "y": target_left[1], "z": target_left[2], "speed_scale": 0.08},
            task_id="dual_move",
        )
        f_right = pool.submit(
            router.dispatch,
            "arm_right__move_to_pose",
            {"x": target_right[0], "y": target_right[1], "z": target_right[2], "speed_scale": 0.08},
            task_id="dual_move",
        )

        assert left_moved.wait(5.0)
        assert right_moved.wait(5.0)

        t0 = time.perf_counter()
        rt_left.arbiter.takeover("emergency dual stop")
        with pytest.raises((GuardRejectionError, PluginError), match="cancel"):
            f_left.result(timeout=5.0)
        with pytest.raises((GuardRejectionError, PluginError), match="cancel"):
            f_right.result(timeout=5.0)
        stop_latency_s = time.perf_counter() - t0

    assert stop_latency_s < 1.0
    left_state = rt_left.backend.state()
    right_state = rt_right.backend.state()

    assert rt_left.arbiter.human_active is True
    assert rt_right.arbiter.human_active is False
    assert left_state["estopped"] is True
    assert right_state["estopped"] is True

    # Both real MuJoCo arms stopped short of their targets
    assert math.dist(left_state["ee_pos_m"], target_left) > 0.05
    assert math.dist(right_state["ee_pos_m"], target_right) > 0.05

    # Audit events carry exact owning robot_id, task_id and action_id
    left_takeover = [e for e in rt_left.audit.read_all() if e.event_type == "human_takeover"][-1]
    right_pause = [e for e in rt_right.audit.read_all() if e.event_type == "peer_pause"][-1]
    assert left_takeover.robot_id == "arm_left"
    assert left_takeover.task_id == "dual_move"
    assert left_takeover.action_id is not None
    assert right_pause.robot_id == "arm_right"
    assert right_pause.task_id == "dual_move"
    assert right_pause.action_id is not None
    bus.close()


def test_shared_brain_factory_without_model_config(make_runtime):
    from unittest.mock import Mock

    from somi.core.runtime.session import SomiSession

    bus = InMemoryBus()
    members = [make_runtime("arm_left"), make_runtime("arm_right")]
    for rt in members:
        rt.connect_bus(bus)
    router = BusToolRouter(bus, world_id="lab", caller_id="coord")
    factory = Mock()
    cleanup = Mock()
    session = SomiSession.shared("lab", members, router, cleanup, None, brain_factory=factory)
    ctx = factory.call_args.args[0]
    assert ctx.arbiter is session
    assert ctx.config is None
    assert "arm_left" in ctx.session_description
    assert "arm_right" in ctx.session_description
    session.close()
    session.close()
    factory.return_value.close.assert_called_once_with()
    cleanup.assert_called_once_with()
    assert all(session._interrupted not in rt.arbiter._takeover_listeners for rt in members)


def test_control_precedes_blocked_ordinary_subscriber(make_runtime):
    from concurrent.futures import ThreadPoolExecutor

    bus = InMemoryBus()
    entered, gate = Event(), Event()

    def congested(message):
        entered.set()
        gate.wait(3)

    bus.subscribe("*takeover", congested)
    left = make_runtime("left", world_id="lab")
    right = make_runtime("right", world_id="lab")
    for arm in (left, right):
        arm.connect_bus(bus)
        arm.arbiter.bind_task("shared")
    token = right.arbiter.token
    with ThreadPoolExecutor() as pool:
        pending = pool.submit(left.arbiter.takeover)
        try:
            assert entered.wait(2)
            assert token.is_set() and not right.arbiter.human_active
        finally:
            gate.set()
        pending.result()


def test_expiry_during_planning_pauses_moving_peer_and_late_joiner(make_runtime):
    bus = InMemoryBus()
    source, peer, unrelated = [make_runtime(name) for name in ("source", "peer", "other")]
    started, release = Event(), Event()
    _attach_controlled_wait_tool(peer, started, release, Event())
    for rt in (source, peer, unrelated):
        rt.connect_bus(bus)
    source.arbiter.bind_task("carry")
    unrelated.arbiter.bind_task("inspect")
    router = BusToolRouter(bus, world_id="lab")
    lost = Event()
    bus.subscribe("*heartbeat_lost", lambda _: lost.set())
    generation = bus.get_node("source").generation
    with ThreadPoolExecutor() as pool:
        job = pool.submit(router.dispatch, "peer__hold_work", {}, task_id="carry")
        try:
            assert started.wait(3)
            bus.heartbeat("source", generation, 0.03)
            assert lost.wait(3)
            with pytest.raises(GuardRejectionError):
                job.result(timeout=3)
        finally:
            release.set()
    assert unrelated.arbiter.active_task_id == "inspect"
    assert not peer.arbiter.human_active
    assert source.arbiter.active_task_id is None
    late = make_runtime("late")
    late.connect_bus(bus)
    assert bus.call_service("robots/late/state", {})["paused_task_ids"] == ("carry",)
    with pytest.raises(GuardRejectionError, match="heartbeat"):
        router.resume_task("carry")
    bus.heartbeat("source", generation, 30)
    with pytest.raises(GuardRejectionError, match="paused"):
        router.dispatch("late__get_body_state", {}, task_id="carry")
    assert router.resume_task("carry")["late"]
    router.dispatch("late__get_body_state", {}, task_id="carry")
    router.finish_task("carry")


def test_takeover_replay_is_world_scoped_and_no_pause_eviction(make_runtime):
    bus = InMemoryBus()
    source = make_runtime("source")
    source.connect_bus(bus)
    source.arbiter.bind_task("first")
    source.arbiter.takeover("manual")
    assert bus.get_node("source").human_active
    late = make_runtime("late")
    late.connect_bus(bus)
    foreign = make_runtime("foreign", world_id="outside")
    foreign.connect_bus(bus)
    assert not foreign.bus_node.paused_task_ids
    source.arbiter.release()
    for index in range(129):
        bus.call_service("robots/late/pause_task", {"task_id": str(index)})
    assert "first" in late.bus_node.paused_task_ids
    router = BusToolRouter(bus, world_id="lab")
    router.dispatch("late__stop_motion", {}, task_id="first")
    assert router.resume_task("first")["late"]
    newcomer = make_runtime("new")
    newcomer.connect_bus(bus)
    assert not newcomer.bus_node.paused_task_ids
