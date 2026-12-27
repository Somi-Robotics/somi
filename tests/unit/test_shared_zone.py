"""Regression cases for crossings between former sampling points."""

import math

import pytest

from somi.core.errors import GuardRejectionError
from somi.safety.guard.shared_zone import SharedZoneCoordinator


@pytest.mark.parametrize(
    "start,end",
    [
        ((0, 0, 0), (1, 0, 0)),
        ((1, 0, 0), (0, 0, 0)),
        ((0, 0.01, 0), (1, 0.01, 0)),
        ((0, 0, 0), (0.025, 0, 0)),
        ((0.027, 0, 0), (0.027, 0, 0)),
        ((0, 0, math.nan), (0, 0, 0)),
    ],
)
def test_reserved_segment(start, end):
    zones = SharedZoneCoordinator()
    zones.register("thin", (0.025, -0.01, -0.01), (0.030, 0.01, 0.01))
    zones.acquire("thin", "left")
    for samples in (1, 6, 16):
        with pytest.raises(GuardRejectionError) as blocked:
            zones.check_world_segment("right", start, end, samples=samples)
        assert blocked.value.details["rule"] == "coordination.shared_zone_conflict"


def test_segment_permissions_and_near_misses():
    zones = SharedZoneCoordinator()
    zones.register("thin", (0.025, -0.01, -0.01), (0.03, 0.01, 0.01))
    zones.acquire("thin", "left")
    zones.check_world_segment("left", (0, 0, 0), (1, 0, 0))
    zones.check_world_segment("right", (0, 0.011, 0), (1, 0.011, 0))
    zones.check_world_segment("right", (0, 0, 0), (0.024, 0, 0))
    assert zones.release("thin", "left")
    zones.check_world_segment("right", (0, 0, 0), (1, 0, 0))
