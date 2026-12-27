from __future__ import annotations

from pathlib import Path

import pytest

from somi.core import GuardRejectionError
from somi.core.audit import AuditLogger
from somi.core.resources import TEMPLATE_DIR
from somi.safety.guard import AxisLimit, Charter, ForbiddenZone, Guard, WorkspaceBounds

TEMPLATE_CHARTER = TEMPLATE_DIR / "charter.yaml"


def test_load_template_charter() -> None:
    charter = Charter.from_yaml(TEMPLATE_CHARTER)
    assert charter.workspace.z.min_si() == pytest.approx(0.02)
    assert charter.limits.max_speed_scale == pytest.approx(0.5)


def test_guard_allows_safe_command_and_audits(tmp_path: Path) -> None:
    charter = Charter.from_yaml(TEMPLATE_CHARTER)
    audit = AuditLogger(tmp_path / "audit.jsonl")
    guard = Guard(charter, audit=audit, embodiment_id="sim_arm")

    guard.check("move_to_pose", {"x": 0.3, "y": 0.1, "z": 0.15, "speed_scale": 0.3})
    events = audit.read_all()
    assert len(events) == 1
    assert events[0].event_type == "guard_allow"
    assert events[0].outcome == "ok"


@pytest.mark.parametrize(
    ("args", "expected_rule"),
    [
        ({"x": 0.3, "y": 0.0, "z": 0.0}, "workspace.z.min"),
        ({"x": 1.2, "y": 0.0, "z": 0.2}, "workspace.x.max"),
        ({"x": 0.3, "y": 0.0, "z": 0.2, "speed_scale": 0.9}, "limits.max_speed_scale"),
        ({"force_limit": 60.0}, "limits.max_gripper_force"),
    ],
)
def test_guard_rejects_violations(
    tmp_path: Path, args: dict[str, float], expected_rule: str
) -> None:
    charter = Charter.from_yaml(TEMPLATE_CHARTER)
    audit = AuditLogger(tmp_path / "audit.jsonl")
    guard = Guard(charter, audit=audit)

    with pytest.raises(GuardRejectionError) as exc_info:
        guard.check("move_to_pose", args)

    assert exc_info.value.rule == expected_rule
    events = audit.read_all()
    assert len(events) == 1
    assert events[0].event_type == "guard_reject"
    assert events[0].rule == expected_rule


def test_guard_rejects_forbidden_zone(tmp_path: Path) -> None:
    charter = Charter(
        schema="somi.charter/v1",
        workspace=WorkspaceBounds(
            x=AxisLimit(min=-0.8, max=0.8),
            y=AxisLimit(min=-0.8, max=0.8),
            z=AxisLimit(min=0.02, max=1.0),
        ),
        forbidden_zones=[
            ForbiddenZone(
                name="laptop",
                x=AxisLimit(min=0.2, max=0.4),
                y=AxisLimit(min=0.2, max=0.4),
                z=AxisLimit(min=0.02, max=0.3),
            )
        ],
    )
    guard = Guard(charter, audit=AuditLogger(tmp_path / "audit.jsonl"))

    with pytest.raises(GuardRejectionError) as exc_info:
        guard.check("move_to_pose", {"x": 0.3, "y": 0.3, "z": 0.1})
    assert exc_info.value.rule == "forbidden_zone.laptop"


def test_concurrent_audit_appends_and_snapshots(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from somi.core.audit import AuditEvent

    path = tmp_path / "shared.jsonl"
    readers = AuditLogger(path)
    barrier = Barrier(5)

    def append(worker: int) -> None:
        logger = AuditLogger(path)
        barrier.wait(timeout=10)
        for i in range(40):
            logger.record(
                AuditEvent(
                    event_type="peer_pause", actor=f"{worker}:{i}", reason="联停" * (i * 40 + 1)
                )
            )

    with ThreadPoolExecutor(max_workers=5) as pool:
        writers = [pool.submit(append, i) for i in range(4)]
        barrier.wait(timeout=10)
        for _ in range(10):
            snapshot = readers.read_all()
            assert len(snapshot) == len({e.actor for e in snapshot})
        for future in writers:
            future.result(timeout=10)

    events = readers.read_all()
    assert len(events) == len(path.read_bytes().splitlines()) == 160
    assert {e.actor: e.reason for e in events} == {
        f"{worker}:{i}": "联停" * (i * 40 + 1) for worker in range(4) for i in range(40)
    }
