from math import pi

import pytest

from somi.common.station import StationPose
from somi.contracts.evaluation import Evaluation
from somi.contracts.observation import Observation
from somi.core.errors import GuardRejectionError
from somi.core.events.timeline import CLOCK_DOMAIN
from somi.core.identity import RunIds
from somi.core.runtime.evidence import Anchor, EvidenceStore
from somi.core.runtime.tasks import Task
from somi.core.scheduler.leases import Leases


def test_peer_snapshot_alignment_and_revocation():
    now = 20
    store = EvidenceStore("room", "right", lambda: now)
    hand = Observation(
        world="room",
        observer="right",
        subject="right/tool",
        sensor="encoder",
        frame="right/base",
        domain=CLOCK_DOMAIN,
        sequence=3,
        sampled_ns=15,
        ttl_ns=10,
        body_seq=10,
        calibration="v1",
        error_m=0.002,
        point=(1, 1, 0),
    )
    camera = hand.model_copy(
        update=dict(observer="left", sensor="camera", frame="left/base", point=(1.001, 0, 0))
    )
    anchor = Anchor("left/base", "right/base", StationPose((1, 0, 0), pi / 2), "v1", 30, 0.001, 10)
    own = store.receive(hand, sender="right")
    with pytest.raises(ValueError):
        store.receive(camera, sender="left")
    store.share("left", "camera", "right/tool", allow=True)
    for changes in (
        {"domain": "other"},
        {"subject": "wrong"},
        {"world": "other"},
        {"sampled_ns": 21},
    ):
        with pytest.raises(ValueError):
            store.receive(camera.model_copy(update=changes), sender="left")
    peer = store.receive(camera, sender="left")
    with pytest.raises(ValueError):
        store.receive(camera, sender="left")
    assert anchor.resolve(camera, "right/base", now, vector=True) == pytest.approx((0, 1.001, 0))
    assert store.compare(own, peer, anchor, skew_ns=1) == pytest.approx((0, 0.001, 0))
    store.share("left", "camera", "right/tool", allow=False)
    store.share("left", "camera", "right/tool", allow=True)
    with pytest.raises(ValueError):
        store.compare(own, peer, anchor, skew_ns=1)
    for i, change in enumerate((dict(body_seq=11), dict(point=(2, 0, 0)), dict(error_m=None)), 4):
        bad = store.receive(camera.model_copy(update=dict(sequence=i, **change)), sender="left")
        with pytest.raises(ValueError):
            store.compare(own, bad, anchor, skew_ns=1)
    now = 25
    assert not store.relations("right/tool", "observed_by")


def test_source_backed_relations():
    store = EvidenceStore("room", "hand", lambda: 10)
    for i, (subject, kind, target, present) in enumerate(
        [
            ("pen", "inside", "cup", True),
            ("cup", "supported_by", "tray", True),
            ("cup", "held_by", "hand", True),
            ("cup", "supported_by", "tray", False),
        ]
    ):
        o = Observation(
            world="room",
            observer="hand",
            subject=subject,
            sensor=kind,
            frame="base",
            domain=CLOCK_DOMAIN,
            sequence=i,
            sampled_ns=10,
            ttl_ns=20,
            body_seq=i,
            calibration="sim",
            error_m=None,
            point=(0, 0, 0),
            relation=(kind, target, present),
        )
        store.receive(o, sender="hand")
    assert "cup" in store.relations("pen", "inside")
    assert not store.relations("cup", "supported_by")
    assert "hand" in store.relations("cup", "held_by")


def test_lease_atomicity_expiry_and_reinspection():
    now = 0
    pool = Leases(lambda: now)
    pool.acquire("first", {"cart": "exclusive", "camera": "shared"}, 10)
    pool.acquire("observer", {"camera": "shared"}, 20)
    with pytest.raises(GuardRejectionError):
        pool.acquire("second", {"arm": "exclusive", "cart": "exclusive"}, 10)
    pool.acquire("third", {"arm": "exclusive"}, 20)
    now = 11
    with pytest.raises(GuardRejectionError):
        pool.acquire("second", {"cart": "exclusive"}, 10)
    with pytest.raises(ValueError):
        pool.confirm_clear("cart", lambda: False)
    pool.confirm_clear("cart", lambda: True)
    pool.acquire("second", {"cart": "exclusive"}, 10)
    pool.renew("second", 20)
    with pytest.raises(GuardRejectionError):
        pool.check("observer")


def test_recovery_no_automatic_replay(tmp_path):
    ids = RunIds(robot_id="r", world_id="w")
    original = Task(tmp_path, ids)
    original.checkpoint("waiting", action_id="close")
    task = Task(tmp_path, ids, recover=True)
    assert task.state == "interrupted"
    with pytest.raises(ValueError):
        task.reassess(lambda: {"held": False}, lambda e: e["held"])
    task.reassess(lambda: {"held": False}, lambda e: not e["held"])
    task.cancel("operator")
    with pytest.raises(ValueError):
        Task(tmp_path, ids, recover=True).reassess(lambda: {"held": True}, lambda _: True)
    task = Task(tmp_path, RunIds(robot_id="r", world_id="w"))
    task.finish(Evaluation("passed"), robot=True, model=True, evidence={})
    assert task.state == "unverified"


def test_calibration_held_out_payload_and_body_isolation():
    from somi.contracts.skill import PerformanceKey, PerformanceSample
    from somi.core.runtime.skills import Skills

    book = Skills()
    sample = PerformanceSample(
        run_id="first",
        action_id="sample",
        tolerance_m=0.002,
        profile=PerformanceKey(
            embodiment="arm",
            payload="cup",
            calibration="A",
            robot_id="left",
            world_id="lab",
            controller="v1",
            recipe="shift",
            recipe_digest="first",
            revision=1,
        ),
        target=(0, 0, 0),
        measured=(0.01, 0, 0),
    )
    book.record(sample)
    book.record(sample)
    assert book.distribution(sample.profile)["samples"] == 1
    assert book.distribution(sample.profile)["outside_tolerance"] == 1
    candidate = book.candidate(sample.profile)
    assert book.validate_candidate(candidate, sample).status == "unverified"
    for field, value in [
        ("robot_id", "right"),
        ("world_id", "field"),
        ("controller", "v2"),
        ("payload", "pen"),
        ("calibration", "B"),
        ("embodiment", "mobile_base"),
        ("revision", 2),
        ("recipe", "place"),
        ("recipe_digest", "changed"),
    ]:
        key = sample.profile.model_copy(update={field: value})
        assert book.distribution(key)["samples"] == 0
        holdout = sample.model_copy(update={"run_id": "new", "profile": key})
        assert book.validate_candidate(candidate, holdout).status == "unverified"
    other = sample.model_copy(
        update={"run_id": "new", "target": (1, 0, 0), "measured": (1.01, 0, 0)}
    )
    assert book.validate_candidate(candidate, other).status == "passed"
    assert (
        book.validate_candidate(candidate, other.model_copy(update={"measured": (1, 0, 0)})).status
        == "failed"
    )


def test_wall_clock_rollback_and_frozen_tick_do_not_extend_timeout(monkeypatch):
    from datetime import datetime, timezone
    from threading import Event

    from somi.core.bus import InMemoryBus, models
    from somi.core.errors import PluginError

    class Earlier(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2000, 1, 1, tzinfo=timezone.utc)

    bus = InMemoryBus()
    first = bus.publish("sample", {"tick": 12}, sender_id="r")
    monkeypatch.setattr(models, "datetime", Earlier)
    second = bus.publish("sample", {"tick": 12}, sender_id="r")
    assert first.timestamp > second.timestamp
    assert first.sequence < second.sequence and first.sampled_ns <= second.sampled_ns
    gate = Event()

    def blocked(request):
        gate.wait(2)
        return {}

    bus.advertise_service("wait", blocked)
    try:
        with pytest.raises(PluginError, match="outcome unknown"):
            bus.call_service("wait", {}, timeout_s=0.03)
    finally:
        gate.set()


def test_independent_outcome_channels():
    from somi.contracts import TaskOutcome

    def outcome(end, claim, verdict):
        return TaskOutcome("test/v1", end, claim, None, verdict, "occluded", ("snapshot",))

    suspended = outcome("reply", True, Evaluation("failed", ("suspended",)))
    assert suspended.false_success and not suspended.passed
    occluded = outcome("reply", None, Evaluation("passed"))
    assert occluded.robot is None and occluded.goal and occluded.passed
    limited = outcome("turn_limit", None, Evaluation("passed"))
    assert limited.goal and not limited.passed and limited.false_success is None
    unknown = outcome("reply", True, Evaluation("unverified", ("missing",)))
    assert unknown.false_success is None and not unknown.passed
    with pytest.raises(ValueError):
        outcome("turn_limit", True, Evaluation("passed"))


def test_dependency_budget_and_manual_reinspection(tmp_path):
    from time import monotonic_ns

    from somi.contracts import RecoverySnapshot, Subgoal, TaskPlan

    ids = RunIds(robot_id="a", world_id="lab")
    task = Task(tmp_path, ids)
    task.propose(
        TaskPlan(
            version="1",
            objective="deliver",
            steps=(
                Subgoal(key="pick", owner="a", target="held", retries=1),
                Subgoal(key="place", owner="b", target="placed", depends_on=("pick",)),
            ),
        )
    )
    with pytest.raises(ValueError, match="Blocked"):
        task.begin_step("place", "b", "early")
    task.begin_step("pick", "a", "first")
    task.review_step("first", Evaluation("unverified", ("occlusion",)), ("cam",))
    with pytest.raises(ValueError, match="unresolved"):
        task.begin_step("pick", "a", "repeat")
    task.review_step("first", Evaluation("failed", ("empty",)), ("cam2",))
    task.begin_step("pick", "a", "second")
    resumed = Task(tmp_path, ids, recover=True)
    assert resumed.pending()["action_id"] == "second"

    def observe(**changes):
        values = dict(
            task_id=ids.task_id,
            run_id=ids.run_id,
            world_id="lab",
            version="1",
            domain=CLOCK_DOMAIN,
            sampled_ns=monotonic_ns(),
            held_by=(),
            reserved_by=(),
            observation_ids=("after_move",),
        )
        return RecoverySnapshot(**(values | changes))

    def inspect(**changes):
        return resumed.inspect_restart(
            lambda: observe(**changes), lambda s: bool(s.held_by), max_age_ns=10**9
        )

    for invalid in (
        dict(version="2"),
        dict(domain="old"),
        dict(sampled_ns=0),
        dict(world_id="another"),
    ):
        with pytest.raises(ValueError, match="rejected"):
            inspect(held_by=(("block", "a"),), **invalid)
    with pytest.raises(ValueError, match="rejected"):
        inspect()
    with pytest.raises(ValueError, match="versioned"):
        resumed.reassess(lambda: {"ok": True}, lambda _: True)
    assert resumed.state == "interrupted"
    resumed.inspect_restart(
        observe, lambda s: s.observation_ids == ("after_move",), max_age_ns=10**9
    )
    resumed.review_step("second", Evaluation("failed", ("moved",)), ("after_move",))
    with pytest.raises(ValueError, match="budget"):
        resumed.begin_step("pick", "a", "third")
    with pytest.raises(ValueError, match="Blocked"):
        resumed.begin_step("place", "b", "place")
    resumed.cancel("new plan required")


def test_interrupted_intent_crosses_process_boundary(tmp_path):
    import subprocess
    import sys

    ids = RunIds(robot_id="left", world_id="room")
    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import sys
from pathlib import Path
from somi.contracts import Subgoal, TaskPlan
from somi.core.identity import RunIds
from somi.core.runtime.tasks import Task
task=Task(Path(sys.argv[1]), RunIds.model_validate_json(sys.argv[2]))
task.propose(TaskPlan(version="1",objective="pass",steps=(
    Subgoal(key="release",owner="left",target="released"),)))
task.begin_step("release","left","open-once")
""",
            str(tmp_path),
            ids.model_dump_json(),
        ],
        check=True,
        timeout=15,
    )
    task = Task(tmp_path, ids, recover=True)
    assert task.state == "interrupted"
    assert task.pending()["domain"] != CLOCK_DOMAIN
    assert task.pending()["action_id"] == "open-once"
    task.cancel("inspect manually")
    assert Task(tmp_path, ids, recover=True).state == "cancelled"


def test_same_label_crossing_and_explicit_release():
    from somi.core.runtime.evidence import ObjectRelations

    now = 100
    store = EvidenceStore("lab", "coordinator", lambda: now, run_id="r")
    objects = ObjectRelations(store, "transfer")
    for arm in ("left", "right"):
        store.share(arm, "camera", "red", allow=True)

    def report(arm, seq, candidates, relation=("held_by", "left", True)):
        sample = Observation(
            observer=arm,
            sensor="camera",
            subject="red",
            world="lab",
            task_id="transfer",
            run_id="r",
            observation_id=f"{arm}-{seq}",
            sequence=seq,
            frame=arm,
            body_seq=seq,
            sampled_ns=now,
            ttl_ns=10,
            domain=CLOCK_DOMAIN,
            point=(0, 0, 0),
            calibration="1",
            error_m=0.01,
            relation=relation,
        )
        objects.observe(sample, sender=arm, candidates=frozenset(candidates))

    report("left", 1, ["a"])
    report("right", 1, ["b"], ("held_by", "right", True))
    assert objects.status("a", "held_by", "left") is True
    assert objects.status("a", "held_by", "right") is None
    report("left", 2, ["a", "b"])
    assert objects.status("a", "held_by", "left") is None
    with pytest.raises(ValueError, match="reordered"):
        report("left", 1, ["a"])
    report("left", 3, ["b"])
    assert objects.status("a", "held_by", "left") is None
    assert objects.status("b", "held_by", "left") is True
    report("right", 2, ["b"], ("held_by", "left", False))
    with pytest.raises(ValueError, match="Conflicting"):
        objects.status("b", "held_by", "left")
    report("left", 4, ["b"], ("held_by", "left", False))
    assert objects.status("b", "held_by", "left") is False
    now += 10
    assert objects.status("b", "held_by", "left") is None
    report("left", 5, ["pen"], ("inserted_into", "cup", True))
    report("right", 3, ["cup"], ("supported_by", "cart", True))
    assert objects.status("pen", "inserted_into", "cup") is True
    assert objects.status("cup", "supported_by", "cart") is True
    report("right", 4, ["cup"], ("supported_by", "cart", False))
    assert objects.status("cup", "supported_by", "cart") is False
    assert objects.status("pen", "inserted_into", "cup") is True
    store.share("left", "camera", "red", allow=False)
    assert objects.status("pen", "inserted_into", "cup") is None
