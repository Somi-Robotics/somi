import math

import pytest

from somi.core.errors import PluginError
from somi.plugins.demos.opposed_grasp import Jaw, OpposedGrasp

JAW = Jaw(0.0305, 0.03525, 0.089)


@pytest.mark.parametrize(("length", "width"), [(0.13, 0.05), (0.16, 0.09), (0.16, float("nan"))])
def test_impossible_grasps(length, width):
    with pytest.raises(PluginError):
        OpposedGrasp.plan(length, width, JAW, JAW)


def test_different_length_and_exposed_end():
    short = OpposedGrasp.plan(0.16, 0.052, JAW, JAW)
    long = OpposedGrasp.plan(0.19, 0.052, JAW, JAW)
    assert long.left_offset - short.left_offset == pytest.approx(0.015)

    def detect(length):
        return dict(axis_center_m=[0.08 - length / 2, 0], axis_size_m=[length, 0.05], yaw_rad=0.0)

    assert short.target(detect(0.10), receiver=True) == pytest.approx(
        short.target(detect(0.16), receiver=True)
    )
    with pytest.raises(PluginError):
        short.target(detect(0.02), receiver=True)
    with pytest.raises(PluginError):
        short.target(dict(detect(0.16), yaw_rad=math.pi / 2), receiver=False)
