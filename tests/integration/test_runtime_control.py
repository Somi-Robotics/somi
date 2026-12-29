from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from somi.contracts.evaluation import Evaluation
from somi.contracts.skill import MotionSkill
from somi.core.bus import BusToolRouter, InMemoryBus
from somi.core.errors import GuardRejectionError, PluginError
from somi.core.runtime.assembly import SomiRuntime
from somi.core.runtime.tasks import Task


@pytest.fixture
def rt(tmp_path):
    r = SomiRuntime.build(
        space_dir=tmp_path / "vault", robot_id="arm", body="cartesian", brain_mode="disabled"
    )
    try:
        yield r
    finally:
        r.close()


def install(rt):
    book = rt.skills
    for rev in (1, 2):
        skill = MotionSkill(
            name="shift",
            revision=rev,
            embodiment=rt.backend.embodiment_id,
            payload="empty",
            calibration="sim",
            max_distance_m=0.10,
            step_m=0.025,
            tolerance_m=0.012,
            timeout_s=5,
            uncertainty_m=0.001,
            requires_grasp=False,
        )
        book.propose(skill, "author")

        def verify(s):
            return str(s.revision), Evaluation("passed")

        with pytest.raises(ValueError):
            book.verify("shift", rev, reviewer="author", validate=verify)
        book.verify("shift", rev, reviewer="tester", validate=verify)
        book.activate("shift", rev)
    book.revoke("shift", 2)
    with pytest.raises(ValueError):
        book.activate("shift", 2)
    book.activate("shift", 1)


def test_relative_5cm_once_and_profile(rt):
    install(rt)
    ids = rt.identity.new_run()
    start = rt.backend.state()["ee_pos_m"]

    def shift():
        return rt.controller.move(
            "shift", (0.05, 0, 0), ids=ids, payload="empty", calibration="sim"
        )

    end = shift()
    assert end[0] == pytest.approx(start[0] + 0.05, abs=0.012)
    with pytest.raises(PluginError, match="Existing run"):
        shift()
    assert rt.backend.state()["ee_pos_m"] == pytest.approx(end)
    profile = rt.controller.profile("shift")
    assert rt.skills.distribution(profile)["samples"] == 2
    assert not rt.skills.samples(profile.model_copy(update={"payload": "loaded"}))
    assert Task(rt.space_dir / "audit", ids, recover=True).state == "unverified"


def test_driver_interrupt_during_steps(rt):
    install(rt)
    ids = rt.identity.new_run()
    count = 0

    def resistance_ok():
        nonlocal count
        count += 1
        return count < 25

    with pytest.raises(PluginError, match="interrupted"):
        rt.controller.move(
            "shift",
            (0.05, 0, 0),
            ids=ids,
            payload="empty",
            calibration="sim",
            interlock=resistance_ok,
        )
    assert rt.backend.state()["estopped"]
    assert Task(rt.space_dir / "audit", ids, recover=True).state == "interrupted"


def test_receipt_loss_retry_and_restart(rt):
    bus = InMemoryBus()
    rt.connect_bus(bus)
    router = BusToolRouter(bus)
    state = router.dispatch("arm__get_body_state", {})
    start = state["end_effector"]["position_m"]
    entered, release = Event(), Event()

    def delay(message):
        entered.set()
        release.wait()  # Always signalled in finally, including failed assertions.

    sub = bus.subscribe("*tool_call", delay)

    def call(timeout):
        return router.dispatch(
            "arm__move_to_pose",
            dict(x=start[0] + 0.05, y=start[1], z=start[2]),
            action_id="one",
            expected_seq=state["body_seq"],
            timeout_s=timeout,
        )

    with ThreadPoolExecutor() as pool:
        first = pool.submit(call, 0.2)
        try:
            assert entered.wait(2)
            duplicate = pool.submit(call, 3)
            with pytest.raises(PluginError, match="outcome unknown"):
                first.result()
            assert bus.action_status("one")["status"] == "pending"
        finally:
            release.set()
        assert duplicate.result() == call(1)
    sub.unsubscribe()
    assert rt.arbiter.action_seq == 2
    assert bus.action_status("one")["status"] == "received"
    with pytest.raises(GuardRejectionError, match="Stale"):
        router.dispatch("arm__get_body_state", {}, expected_seq=1)
    rt.connect_bus(bus)
    with pytest.raises(PluginError, match="conflict"):
        call(1)


def test_queued_call_pins_node_and_heartbeat(rt, monkeypatch):
    from somi.core.bus import memory_bus

    now = memory_bus.monotonic()
    monkeypatch.setattr(memory_bus, "monotonic", lambda: now)
    bus = InMemoryBus()
    rt.connect_bus(bus)
    router = BusToolRouter(bus)
    with ThreadPoolExecutor(max_workers=1) as pool:
        gate = Event()
        pool.submit(gate.wait, 3)
        queued = router.submit(
            pool,
            "arm__get_body_state",
            {},
            task_id="test",
            action_id="old",
            expected_seq=0,
            timeout_s=2,
        )
        rt.connect_bus(bus)
        gate.set()
        with pytest.raises(PluginError, match="Stale generation"):
            queued.result()
        state = router.submit(
            pool,
            "arm__get_body_state",
            {},
            task_id="test",
            action_id="new",
            expected_seq=0,
            timeout_s=2,
        ).result()
        assert state == bus.last_state("arm", max_age_ns=10**9)
        bus.heartbeat("arm", bus.get_node("arm").generation, 1)
        now += 2
        assert bus.last_state("arm", max_age_ns=10**9) is None
        with pytest.raises(PluginError, match="heartbeat"):
            router.dispatch("arm__get_body_state", {})


def test_lease_blocks_competing_motion_and_preserves_takeover(rt):
    key = "body/arm"
    rt.leases.acquire("other", {key: "exclusive"}, 10**9)
    with pytest.raises(GuardRejectionError, match="reserved"):
        rt.arbiter.dispatch("move_to_pose", dict(x=0.1, y=0, z=0.2))
    rt.arbiter.takeover()
    assert rt.arbiter.human_active
    rt.arbiter.release()
    rt.leases.release("other", uncertain=True)
    rt.arbiter.dispatch("stop_motion", {})
    with pytest.raises(GuardRejectionError, match="unconfirmed"):
        rt.arbiter.dispatch("move_to_pose", dict(x=0.1, y=0, z=0.2))


def test_cancel_is_terminal(rt):
    install(rt)
    ids = rt.identity.new_run()
    cancel = Event()
    cancel.set()
    with pytest.raises(PluginError):
        rt.controller.move(
            "shift", (0.05, 0, 0), ids=ids, payload="empty", calibration="sim", cancel=cancel
        )
    assert Task(rt.space_dir / "audit", ids, recover=True).state == "cancelled"


def test_cancel_one_driver_action(rt, monkeypatch):
    bus = InMemoryBus()
    rt.connect_bus(bus)
    router = BusToolRouter(bus)
    gate, entered = Event(), Event()
    step = rt.backend._step

    def delayed(*args, **kwargs):
        entered.set()
        gate.wait(3)
        return step(*args, **kwargs)

    monkeypatch.setattr(rt.backend, "_step", delayed)
    with ThreadPoolExecutor() as pool:
        job = router.submit(
            pool,
            "arm__move_to_pose",
            dict(x=0.1, y=0, z=0.2),
            task_id="task",
            action_id="move",
            expected_seq=0,
            timeout_s=3,
        )
        try:
            assert entered.wait(2)
            progress = bus.action_status("move")
            assert progress["phase"] == "executing" and progress["checks"] >= 1
            assert progress["updated_ns"] > 0
            assert not bus.cancel_action("next")
            assert bus.cancel_action("move")
        finally:
            gate.set()
        with pytest.raises(PluginError, match="cancelled"):
            job.result()
    assert router.dispatch("arm__get_body_state", {}, action_id="next")["action_id"] == "next"


def test_swept_uncertainty_rejects_near_miss(rt):
    from somi.safety.guard import AxisLimit, ForbiddenZone

    start = rt.backend.state()["ee_pos_m"]
    x, y, z = start
    zone = ForbiddenZone(
        name="edge",
        x=AxisLimit(min=x + 0.015, max=x + 0.025),
        y=AxisLimit(min=y + 0.01, max=y + 0.04),
        z=AxisLimit(min=z - 0.03, max=z + 0.03),
    )
    rt.guard._charter = rt.charter.model_copy(update={"forbidden_zones": [zone]})
    args = dict(x=x + 0.05, y=y, z=z)
    assert rt.arbiter.dispatch("check_reachability", args)["reachable"]
    query = rt.arbiter.dispatch("check_reachability", args, path_margin_m=0.011)
    assert not query["reachable"] and not query["path_allowed"]
    with pytest.raises(GuardRejectionError):
        rt.arbiter.dispatch("move_to_pose", args, path_margin_m=0.011)
    assert start == rt.backend.state()["ee_pos_m"]


def test_queued_move_expires_across_manual_control(rt):
    bus = InMemoryBus()
    rt.connect_bus(bus)
    router = BusToolRouter(bus)
    gate = Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        pool.submit(gate.wait, 3)
        queued = router.submit(
            pool,
            "arm__move_to_pose",
            dict(x=0.1, y=0, z=0.2),
            task_id="task",
            action_id="queued",
            expected_seq=rt.arbiter.action_seq,
            timeout_s=3,
        )
        rt.arbiter.takeover("operator")
        rt.arbiter.release()
        gate.set()
        with pytest.raises(GuardRejectionError, match="Stale"):
            queued.result()


def test_arm_preview_checks_intermediate_elbow_without_moving(tmp_path):
    from somi.safety.guard import AxisLimit, ForbiddenZone

    arm = SomiRuntime.build(space_dir=tmp_path / "preview", body="arm6dof", brain_mode="disabled")
    try:
        initial = arm.backend.get_body_state()["joints"]
        target = {"x": 0.25, "y": 0.2, "z": 0.15, "speed_scale": 0.4}
        preview = arm.arbiter.dispatch("check_reachability", target)
        assert preview["feasible"]
        duration = preview["prediction"]["nominal_duration_s"]
        slower = arm.arbiter.dispatch("check_reachability", dict(target, speed_scale=0.1))
        assert slower["prediction"]["nominal_duration_s"] > duration
        fast = arm.arbiter.dispatch("check_reachability", dict(target, speed_scale=0.9))
        assert not fast["feasible"] and fast["speed_margin"] < 0
        # Halfway through this joint interpolation, link4 passes above the TCP segment.
        zone = ForbiddenZone(
            name="elbow",
            x=AxisLimit(min=0.11, max=0.12),
            y=AxisLimit(min=0.20, max=0.22),
            z=AxisLimit(min=0.34, max=0.35),
        )
        arm.guard._charter = arm.charter.model_copy(update={"forbidden_zones": [zone]})
        blocked = arm.arbiter.dispatch("check_reachability", target)
        assert blocked["kinematic_reachable"] and blocked["charter_allowed"]
        assert not blocked["feasible"] and not blocked["path_allowed"]
        with pytest.raises(GuardRejectionError) as error:
            arm.arbiter.dispatch("move_to_pose", target)
        assert error.value.rule == blocked["failure_kind"]
        assert arm.backend.get_body_state()["joints"] == initial
    finally:
        arm.close()


@pytest.mark.parametrize(
    ("override", "failure"),
    [
        ({"capabilities": ("get_body_state",)}, "Unbound"),
        ({"axes": "tool_link"}, "Orientation"),
        ({"requires_interlock": True}, "interlock"),
        ({"requires_grasp": True}, "interlock"),
    ],
)
def test_motion_binding_rejects_missing_contract_before_dispatch(rt, override, failure):
    install(rt)
    skill = rt.skills.current("shift").model_copy(update={"revision": 3, **override})
    rt.skills.propose(skill, "author")
    rt.skills.verify(
        "shift", 3, reviewer="tester", validate=lambda _: ("sample", Evaluation("passed"))
    )
    rt.skills.activate("shift", 3)
    with pytest.raises(PluginError, match=failure):
        rt.controller.move(
            "shift",
            (0.02, 0, 0),
            ids=rt.identity.new_run(),
            payload="empty",
            calibration="sim",
            holding="block" if skill.requires_grasp else None,
        )
    assert rt.arbiter.action_seq == 0


def test_rebind_profile_and_knowledge_after_body_change(tmp_path):
    from contextlib import closing

    from somi.contracts.note import ExperienceMeta

    def build(body, robot="left"):
        return closing(
            SomiRuntime.build(
                space_dir=tmp_path / "shared",
                body=body,
                robot_id=robot,
                world_id="lab",
                brain_mode="disabled",
            )
        )

    with build("cartesian") as first:
        install(first)
        old = first.backend.embodiment_id
        for scope in ("universal", old):
            item = first.exp_engine.propose(
                topic="transfer",
                title=scope,
                lesson="Observe the target again before motion",
                scope=scope,
            )
            first.exp_engine.approve_entry("transfer", item["entry"]["entry_id"])
        cache = ExperienceMeta(
            schema_id="somi.experience/v1",
            embodiment_id=old,
            task="move",
            robot_id="left",
            world_id="lab",
        )
        assert first.exp_engine.owns_cache(cache)
        for delta in (0.05, -0.05):
            first.controller.move(
                "shift",
                (delta, 0, 0),
                ids=first.identity.new_run(),
                payload="empty",
                calibration="sim",
            )
        summary = first.controller.performance("shift")
        assert summary["samples"] == 4 and summary["runs"] == 2
        assert summary["p95_m"] >= summary["median_m"] >= 0

    for body, robot in (("arm6dof", "left"), ("cartesian", "right")):
        with build(body, robot) as other:
            assert not other.exp_engine.owns_cache(cache)
            with pytest.raises(ValueError, match="No active"):
                other.controller.performance("shift")
            install(other)
            assert other.controller.performance("shift")["samples"] == 0
            if body == "arm6dof":
                hits = other.exp_engine.search("target")["matches"]
                assert {item["applicability"] for item in hits} == {
                    "universal",
                    f"reference_only ({old})",
                }
    with build("cartesian") as restored:
        install(restored)
        assert restored.controller.performance("shift") == summary
        assert restored.controller.performance("shift") == summary
        assert restored.arbiter.action_seq == 0


def test_derived_recipe_rechecked_at_motion(rt):
    from somi.contracts.skill import DerivedRecipe, ExperienceRef
    from somi.core.runtime.skills import Skills

    install(rt)
    skill = rt.skills.current("shift").model_copy(update={"name": "derived"})
    engine = rt.exp_engine
    entry = engine.propose(topic="motion", title="Short moves", lesson="Use bounded steps")["entry"]
    ref = ExperienceRef(topic="motion", entry_id=entry["entry_id"], revision=1)
    engine.approve_entry(ref.topic, ref.entry_id)
    with pytest.raises(PluginError):
        rt.skills.derive(skill, ref, "planner")
    for run in ("a", "b", "c"):
        engine.record_evidence(**ref.model_dump(), run_id=run, outcome="success")
    proposal = Skills(engine).derive(skill, ref, "planner")
    rt.skills.import_proposal(DerivedRecipe.model_validate_json(proposal.model_dump_json()))
    with pytest.raises(ValueError):
        rt.skills.activate("derived", 1)
    with pytest.raises(ValueError, match="overlapping"):
        rt.skills.verify(
            "derived", 1, reviewer="human", validate=lambda _: ("a", Evaluation("passed"))
        )
    rt.skills.verify(
        "derived", 1, reviewer="human", validate=lambda _: ("holdout", Evaluation("passed"))
    )
    rt.skills.activate("derived", 1)

    def move():
        return rt.controller.move(
            "derived", (0.05, 0, 0), ids=rt.identity.new_run(), payload="empty", calibration="sim"
        )

    move()
    engine.record_evidence(**ref.model_dump(), run_id="counterexample", outcome="failure")
    with pytest.raises(PluginError, match="verified"):
        move()


def test_bus_events_are_out_of_band(rt):
    bus = InMemoryBus()
    received = []
    started, release, done = Event(), Event(), Event()

    def subscriber(msg):
        received.append(msg)
        if len(received) == 1:
            started.set()
            release.wait(2)
            raise ValueError("observer failed")
        done.set()

    node = rt.connect_bus(bus)
    with bus.subscribe("worlds/local/robots/arm/events", subscriber):
        try:
            with rt.identity.run() as ids, rt.arbiter.task_context(ids.task_id, ids.run_id):
                assert started.wait(1)
                rt.arbiter.dispatch("get_body_state", {}, actor="demo")
                assert len(received) == 1
            release.set()
            assert done.wait(2)
            assert node.event_errors == 1
            assert received[0].run_id == ids.run_id
            assert received[0].payload["event"]["name"] == "task.started"
            assert "args" not in received[1].payload["event"]
        finally:
            release.set()
            node.close()
            node._publisher.join(1)
            assert not node._publisher.is_alive()
            bus.close()


def test_history_speed_policy_uses_matched_runs(rt):
    from somi.contracts.skill import PerformanceSample

    install(rt)
    skill = rt.skills.current("shift").model_copy(update={"revision": 3, "history_speed": True})
    rt.skills.propose(skill, "author")
    rt.skills.verify(
        "shift", 3, reviewer="reviewer", validate=lambda s: ("validation", Evaluation("passed"))
    )
    rt.skills.activate("shift", 3)
    key = rt.controller.profile("shift")
    x, y, z = rt.backend.state()["ee_pos_m"]
    target = (x + 0.01, y, z)
    for index in range(5):
        ids = rt.identity.new_run()
        profile = key if index < 3 else key.model_copy(update={"payload": "other"})
        sample = PerformanceSample(
            profile=profile,
            run_id=ids.run_id,
            action_id=str(index),
            target=target,
            tolerance_m=0.012,
            measured=(x + 0.021, y, z),
        )
        t = Task(rt.space_dir / "audit", ids)
        t.checkpoint("feedback", **sample.model_dump())
        t.finish(Evaluation("passed"), model=None, robot=True, evidence={})
    ids = rt.identity.new_run()
    rt.controller.move("shift", (0.01, 0, 0), ids=ids, payload="empty", calibration="sim")
    history = Task(rt.space_dir / "audit", ids, recover=True).history()
    decision = next(r["evidence"] for r in history if r.get("event") == "preflight")
    assert len(decision["history_runs"]) == 3 and decision["speed_scale"] == 0.15
    assert all(
        e.args["speed_scale"] == 0.15
        for e in rt.audit.read_all()
        if e.event_type == "tool_call" and e.tool in ("check_reachability", "move_to_pose")
    )


def test_speed_provider_cannot_raise_approved_speed(rt, monkeypatch):
    from somi.contracts.skill import SpeedAdvice
    from somi.plugins.services.body_history.service import BodyHistory

    install(rt)
    skill = rt.skills.current("shift").model_copy(update={"revision": 3, "history_speed": True})
    rt.skills.propose(skill, "fixture")
    rt.skills.verify(
        "shift", 3, reviewer="check", validate=lambda s: ("validation", Evaluation("passed"))
    )
    rt.skills.activate("shift", 3)
    monkeypatch.setattr(
        BodyHistory, "speed_policy", lambda *args: lambda target: SpeedAdvice(speed=0.4)
    )
    with pytest.raises(PluginError, match="approved limits"):
        rt.controller.move(
            "shift", (0.01, 0.0, 0.0), ids=rt.identity.new_run(), payload="empty", calibration="sim"
        )
    assert not any(e.tool == "move_to_pose" for e in rt.audit.read_all())
