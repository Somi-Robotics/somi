"""Legacy HAL imports and packaged driver entrypoints share the same classes."""

from unittest.mock import Mock

import pytest

from somi import hal
from somi.core.errors import PluginError
from somi.plugins.mujoco import tabletop
from somi.plugins.mujoco.arm6dof import MuJoCoArm6DOFBackend
from somi.plugins.mujoco.cartesian import MuJoCoTabletopBackend
from somi.plugins.mujoco.vx300s import MuJoCoVX300SBackend


@pytest.mark.parametrize(
    "driver", [MuJoCoTabletopBackend, MuJoCoArm6DOFBackend, MuJoCoVX300SBackend]
)
def test_dispatch(driver, monkeypatch):
    assert getattr(hal, driver.__name__) is driver
    backend = driver.__new__(driver)
    backend.move_to_pose = Mock()
    backend.check_reachability = Mock()
    backend.set_gripper = Mock()
    backend.render_rgbd = Mock()
    detector = Mock()
    monkeypatch.setattr(tabletop, "detect_tabletop_objects_from_rgbd", detector)
    pose = {"x": 0.1, "y": 0.2, "z": 0.3}
    backend.execute("move_to_pose", dict(pose, yaw_rad=None))
    backend.move_to_pose.assert_called_once_with(**pose, speed_scale=0.3)
    backend.execute("set_gripper", {"state": "close"})
    backend.set_gripper.assert_called_once_with(state="close", force_limit=20.0)
    backend.execute("detect_objects_vision", {})
    backend.render_rgbd.assert_called_once_with(camera="top_cam")
    detector.assert_called_once_with(backend.render_rgbd.return_value)
    if driver is MuJoCoVX300SBackend:
        pose["yaw_rad"] = 1.23
    backend.execute("check_reachability", pose)
    backend.check_reachability.assert_called_once_with(**pose)
    backend.execute("move_to_pose", dict(pose, speed_scale=0.2))
    backend.move_to_pose.assert_called_with(**pose, speed_scale=0.2)
    with pytest.raises(PluginError, match="unsupported tool"):
        backend.execute("missing", {})
