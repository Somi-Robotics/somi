"""Pair an encoder sample with a semantic measurement from the other arm's wrist."""

from __future__ import annotations

import json
import math
import random
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from tempfile import mkdtemp
from time import monotonic_ns
from typing import Any

from somi.common.station import StationPose
from somi.contracts.observation import Observation
from somi.core.audit import AuditEvent
from somi.core.errors import ConfigError, SomiError
from somi.core.identity import RunIds
from somi.core.runtime.evidence import Anchor, EvidenceStore
from somi.core.workspace.files import atomic_write
from somi.plugins.perception.peer_vision import CALIBRATION, SUBJECT
from somi.plugins.scenes.dual_handover.world import (
    DualVX300SSession,
    HandoverLayout,
    build_dual_vx300s_runtimes,
)

Row = dict[str, Any]
TTL = 1_000_000_000
SKEW = 500_000_000
# Measured fixture spacing for this experiment. No world pose lookup or implicit alignment.
LEFT_TO_RIGHT = StationPose((-0.60, 0.0, 0.0))


def _compare(
    body: Observation,
    peer: Observation,
    anchor: Anchor,
    *,
    fault: str = "",
    now: Callable[[], int] = monotonic_ns,
) -> Row:
    store = EvidenceStore(body.world, "arm_right", now, run_id=body.run_id)

    def access(allow: bool) -> None:
        store.share("arm_left", "wrist_cam", SUBJECT, allow=allow)

    access(True)
    own = store.receive(body, sender="arm_right")
    observed = store.receive(peer, sender="arm_left")
    if fault == "revoked":
        access(False)
    if fault == "forwarded":
        store.receive(peer, sender="arm_left")
    delta = store.compare(own, observed, anchor, skew_ns=SKEW)
    if peer.yaw_rad is None or body.yaw_rad is None:
        raise ValueError("unknown_yaw")
    angle = anchor.transform.local_to_world_yaw(peer.yaw_rad)
    yaw_error = math.degrees(math.remainder(angle - body.yaw_rad, 2 * math.pi))
    if abs(yaw_error) > 5 or math.hypot(*delta) > 0.010:
        raise ValueError("pose_conflict")
    return dict(
        point=anchor.resolve(peer, body.frame, now()),
        yaw_rad=angle,
        received_ns=observed.received_ns,
        residual_m=delta,
        residual_deg=yaw_error,
    )


def controls(body: Observation, peer: Observation, anchor: Anchor) -> dict[str, str]:
    faults: dict[str, Row] = {
        "wrong_arm": {"subject": "arm_left/pinch"},
        "wrong_source": {"observer": "arm_right"},
        "expired": {"ttl_ns": 1},
        "wrong_tick": {"tick": (body.tick or 0) + 1},
        "calibration": {"calibration": "unknown"},
        "conflict": {"point": (1.0, 1.0, 1.0)},
        "revoked": {},
        "forwarded": {},
        "unknown_error": {"error_m": None},
        "clock": {"domain": "remote"},
        "run": {"run_id": "replayed"},
        "orientation": {"yaw_rad": math.pi},
    }
    reasons = {}
    for name, change in faults.items():
        try:
            _compare(body, peer.model_copy(update=change), anchor, fault=name)
        except ValueError as exc:
            reasons[name] = str(exc)
        else:
            reasons[name] = "accepted"
    return reasons


def capture(pair: DualVX300SSession, ids: RunIds, index: int, seed: int | None) -> Row:
    def call(tool: str, **args: Any) -> Row:
        return pair.router.dispatch(
            tool,
            args,
            task_id=ids.task_id,
            bound_run_id=ids.run_id,
            action_id=ids.run_id + "-" + tool,
        )

    rng = random.Random(seed)
    x, y, z, yaw = (-0.30, 0.20, 0.13, 0.0)
    if seed is not None:
        x += rng.uniform(-0.012, 0.012)
        y += rng.uniform(-0.012, 0.012)
        z += rng.uniform(-0.008, 0.008)
        yaw += math.radians(rng.uniform(-10, 10))
    call("arm_right__move_to_pose", x=x, y=y, z=z, yaw_rad=yaw)
    call("arm_left__move_to_pose", x=0.21, y=0.068, z=0.36, yaw_rad=math.pi / 2)
    state = call("arm_right__get_body_state")
    eye = call("arm_left__detect_objects_vision", camera="wrist_cam")
    if not eye["observed"]:
        raise ValueError(eye["reason"])
    ee = state["end_effector"]
    common = dict(
        world=ids.world_id,
        task_id=ids.task_id,
        run_id=ids.run_id,
        ttl_ns=TTL,
        body_seq=state["body_seq"],
    )
    body = Observation(
        **common,
        observation_id=state["action_id"],
        observer="arm_right",
        subject=SUBJECT,
        sensor="encoder",
        frame="arm_right/base_link",
        sequence=state["body_seq"],
        sampled_ns=state["sampled_ns"],
        domain=state["clock_domain"],
        tick=state["tick"],
        calibration="sim-fk/v1",
        error_m=0.001,
        point=ee["position_m"],
        yaw_rad=ee["gripper_yaw_rad"],
    )
    peer = Observation(
        **common,
        observation_id=ids.run_id + "-arm_left__detect_objects_vision",
        observer="arm_left",
        subject=eye["subject"],
        sensor=eye["sensor"],
        frame=eye["frame"],
        sequence=index,
        sampled_ns=eye["sampled_ns"],
        domain=eye["domain"],
        tick=eye["tick"],
        calibration=eye["calibration"],
        error_m=0.008,
        point=tuple(eye["point"]),
        yaw_rad=eye["yaw_rad"],
    )
    anchor = Anchor(
        "arm_left/base_link",
        "arm_right/base_link",
        LEFT_TO_RIGHT,
        CALIBRATION,
        body.sampled_ns + TTL,
        0.001,
    )
    result = _compare(body, peer, anchor)
    point = list(body.point)
    point[0] += 0.006
    biased = body.model_copy(
        update={"point": tuple(point), "yaw_rad": ee["gripper_yaw_rad"] + math.radians(2)}
    )
    _compare(biased, peer, anchor)
    pair.arm_right.audit.record(
        AuditEvent(
            event_type="peer_observation",
            actor="observer",
            task_id=ids.task_id,
            run_id=ids.run_id,
            action_id=peer.observation_id,
            embodiment_id=pair.arm_right.backend.embodiment_id,
            args=dict(
                observer=peer.observer,
                sensor=peer.sensor,
                subject=peer.subject,
                calibration=peer.calibration,
                body_calibration=body.calibration,
            ),
            peer_residual_m=math.hypot(*result["residual_m"]),
        )
    )
    return dict(
        tick=body.tick,
        body=body.model_dump(),
        measurement=peer.model_dump(),
        peer=result,
        latency_ms=(result["received_ns"] - peer.sampled_ns) / 1e6,
        controls={**eye["optical_controls"], **controls(body, peer, anchor)},
    )


def run(
    *,
    output: Path,
    runs: int = 1,
    seed: int = 0,
    fixed: bool = False,
    gui: bool = False,
    hold_seconds: float | None = None,
    llm: bool = False,
    compare: bool = False,
    **_: Any,
) -> int:
    from somi.plugins.demos.peer_score import score, summarize

    if llm or compare:
        raise ConfigError("Peer observation is a local sensor test / 同伴观测只使用本地传感器")
    if runs < 1:
        raise ConfigError("At least one batch is required")
    planned = runs * (3 if fixed else 15)
    output.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(dir=output, prefix="peer-"))
    print(f"Report / 报告  {root}/report.json", flush=True)
    rows: list[Row] = []
    for batch in range(runs):
        cases: list[int | None] = [None] * 3
        if not fixed:
            first = (seed or 1401) + batch * 12
            cases.extend(range(first, first + 12))
        with closing(
            build_dual_vx300s_runtimes(
                root / str(batch), layout=HandoverLayout(peer_markers=True), gui=gui
            )
        ) as pair:
            for sample in cases:
                ids = RunIds(robot_id="coordinator", world_id=pair.router.world_id)
                row: Row = dict(ids=ids.model_dump(), seed=sample, index=len(rows))
                try:
                    with (
                        pair.arm_left.arbiter.task_context(ids.task_id, ids.run_id),
                        pair.arm_right.arbiter.task_context(ids.task_id, ids.run_id),
                    ):
                        measurement = capture(pair, ids, len(rows), sample)
                        score(pair.world, measurement)
                        row.update(measurement)
                except (ValueError, SomiError) as exc:
                    row["reason"] = str(exc)
                rows.append(row)
                report: Row = dict(
                    protocol="peer_observation/v1",
                    fixed=fixed,
                    rows=rows,
                    summary=summarize(rows, planned),
                )
                atomic_write(root / "report.json", json.dumps(report, indent=2, allow_nan=False))
            if gui:
                pair.world.hold_viewer(hold_seconds)
    print(json.dumps(report["summary"], indent=2))
    return 0 if report["summary"]["passed"] else 1
