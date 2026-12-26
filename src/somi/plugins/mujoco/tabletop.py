"""Tool adapter shared by the built-in MuJoCo tabletop drivers."""

from abc import abstractmethod
from typing import Any

from somi.core.errors import PluginError
from somi.plugins.mujoco.base import MuJoCoBaseBackend
from somi.plugins.vision import detect_tabletop_objects_from_rgbd


class TabletopBackend(MuJoCoBaseBackend):
    """Translate validated tool arguments without changing driver control policies."""

    @abstractmethod
    def get_body_state(self) -> dict[str, Any]: ...

    @abstractmethod
    def get_scene_objects(self) -> dict[str, Any]: ...

    @abstractmethod
    def check_reachability(self, x: float, y: float, z: float) -> dict[str, Any]: ...

    @abstractmethod
    def move_to_pose(
        self, x: float, y: float, z: float, speed_scale: float = 0.3
    ) -> dict[str, Any]: ...

    @abstractmethod
    def set_gripper(self, state: str, force_limit: float = 20.0) -> dict[str, Any]: ...

    def _pose_arguments(self, args: dict[str, Any]) -> dict[str, float]:
        return {axis: float(args[axis]) for axis in ("x", "y", "z")}

    def execute(self, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool_name == "get_body_state":
            return self.get_body_state()
        if tool_name == "check_reachability":
            return self.check_reachability(**self._pose_arguments(args))
        if tool_name == "get_scene_objects":
            return self.get_scene_objects()
        if tool_name == "detect_objects_vision":
            camera = str(args.get("camera", "top_cam"))
            return detect_tabletop_objects_from_rgbd(self.render_rgbd(camera=camera))
        if tool_name == "move_to_pose":
            return self.move_to_pose(
                **self._pose_arguments(args), speed_scale=float(args.get("speed_scale", 0.3))
            )
        if tool_name == "set_gripper":
            return self.set_gripper(
                state=str(args["state"]), force_limit=float(args.get("force_limit", 20.0))
            )
        if tool_name == "stop_motion":
            return self.stop_motion()
        raise PluginError(f"unsupported tool: {tool_name!r}", tool=tool_name)
