"""Built-in drivers expose only backend operations."""

from unittest.mock import Mock

import pytest

from somi.core.errors import PluginError
from somi.plugins.drivers.mujoco_arm6dof.driver import MuJoCoArm6DOFBackend
from somi.plugins.drivers.mujoco_tabletop.driver import MuJoCoTabletopBackend
from somi.plugins.drivers.mujoco_vx300s.driver import MuJoCoVX300SBackend


@pytest.mark.parametrize(
    "driver", [MuJoCoTabletopBackend, MuJoCoArm6DOFBackend, MuJoCoVX300SBackend]
)
def test_dispatch(driver):
    backend = driver.__new__(driver)
    backend.move_to_pose = Mock()
    backend.check_reachability = Mock()
    backend.set_gripper = Mock()
    backend.render_rgbd = Mock()
    pose = {"x": 0.1, "y": 0.2, "z": 0.3}
    backend.execute("move_to_pose", dict(pose, yaw_rad=None))
    backend.move_to_pose.assert_called_once_with(**pose, speed_scale=0.3)
    backend.execute("set_gripper", {"state": "close"})
    backend.set_gripper.assert_called_once_with(state="close", force_limit=20.0)
    with pytest.raises(PluginError, match="unsupported tool"):
        backend.execute("detect_objects_vision", {})
    backend.render_rgbd.assert_not_called()
    if driver is MuJoCoVX300SBackend:
        pose["yaw_rad"] = 1.23
    backend.execute("check_reachability", pose)
    backend.check_reachability.assert_called_once_with(**pose, speed_scale=0.3)
    backend.execute("check_reachability", dict(pose, speed_scale=0.2))
    backend.check_reachability.assert_called_with(**pose, speed_scale=0.2)
    backend.execute("move_to_pose", dict(pose, speed_scale=0.2))
    backend.move_to_pose.assert_called_with(**pose, speed_scale=0.2)
    with pytest.raises(PluginError, match="unsupported tool"):
        backend.execute("missing", {})
