from math import pi

import pytest

from somi.common.spatial import Platform, Transform
from somi.contracts.observation import Observation
from somi.contracts.spatial import Displacement, Point
from somi.core.events.timeline import CLOCK_DOMAIN


def test_rigid_transform_types_inverse_and_rotation_order():
    pose = Transform.from_rpy("camera", "base", (1, 2, 0), (0, 0, pi / 2))
    point = Point(frame="camera", xyz=(0.1, 0, 0))
    vector = Displacement(axes="camera", delta=(0.1, 0, 0))
    assert pose.point(point).xyz == pytest.approx((1, 2.1, 0))
    assert pose.vector(vector).delta == pytest.approx((0, 0.1, 0))
    assert pose.inverse().point(pose.point(point)).xyz == pytest.approx(point.xyz)
    assert pose.then(pose.inverse()).vector(vector).delta == pytest.approx(vector.delta)
    tool = Transform.from_rpy("tool", "camera", (0, 0, 0), (pi / 2, pi / 2, 0))
    assert tool.vector(Displacement(axes="tool", delta=(0, 1, 0))).delta == pytest.approx((1, 0, 0))
    with pytest.raises(ValueError):
        pose.vector(point)
    with pytest.raises(ValueError):
        pose.point(Point(frame="world", xyz=(0, 0, 0)))
    with pytest.raises(ValueError):
        pose.then(tool)
    with pytest.raises(ValueError):
        Transform("a", "b", (0, 0, 0), ((1, 0, 0), (0, 1, 0), (0, 0, -1)))


def reading(**kwargs):
    data = dict(
        world="w",
        observer="a",
        sensor="top",
        subject="board",
        frame="a/base_link",
        domain=CLOCK_DOMAIN,
        sampled_ns=20,
        ttl_ns=20,
        tick=0,
        sequence=5,
        body_seq=2,
        calibration="v1",
        error_m=0.001,
        observation_id="cam-1",
        task_id="t",
        run_id="r",
        point=(0.25, 0.1, 0.04),
        yaw_rad=pi / 2,
    )
    return Observation(**{**data, **kwargs})


def test_platform_alignment_requires_verified_shared_landmark():
    a = Platform(reading(), "board-v1", 0.01)
    other = dict(observer="b", frame="b/base_link", point=(0.1, 0.25, 0.04), yaw_rad=0)
    b = Platform(reading(**other), "board-v1", 0.01)
    assert a.align(b, 25).point(
        Point(frame="a/base_link", xyz=(0.25, 0.2, 0.04))
    ).xyz == pytest.approx((0.2, 0.25, 0.04))
    for change in (
        dict(subject="other"),
        dict(run_id="old"),
        dict(error_m=None),
        dict(tick=1),
        dict(yaw_rad=None),
        dict(frame="a/base_link"),
        dict(domain="foreign"),
    ):
        with pytest.raises(ValueError):
            a.align(Platform(reading(**{**other, **change}), "board-v1", 0.01), 25)
    with pytest.raises(ValueError):
        a.align(b, 40)
    with pytest.raises(ValueError):
        a.align(Platform(b.reading, "moved", 0.01), 25)


def test_target_origin_and_axes_are_independent():
    cup = Platform(reading(subject="cup/top_center", yaw_rad=None), "c", 0.0)
    up = Displacement(axes="a/base_link", delta=(0, 0, 0.1))

    def contact(offset, confidence="observed_now"):
        return cup.target(
            offset, now=21, clearance_m=0.003, confidence=confidence, intent="contact"
        )

    assert contact(up)[0].xyz == pytest.approx((0.25, 0.1, 0.14))
    with pytest.raises(ValueError):
        contact(Displacement(axes="cup/top_center", delta=(0, 0, 0.1)))
    for label in ("unknown", "remembered_recent", "inferred"):
        with pytest.raises(ValueError):
            contact(up, label)
    board = Platform(reading(), "v", 0.1)
    with pytest.raises(ValueError):
        board.target(
            Displacement(axes="board", delta=(0.1, 0, 0)),
            now=21,
            clearance_m=0.01,
            confidence="observed_now",
            intent="approach",
        )
