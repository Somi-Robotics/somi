"""Tool adapter shared by the built-in MuJoCo tabletop drivers."""

import math
from abc import abstractmethod
from typing import Any

from somi.contracts.view import Signal
from somi.core.errors import PluginError
from somi.plugins.simulators.mujoco.base import MuJoCoBaseBackend


class TabletopBackend(MuJoCoBaseBackend):
    """Translate validated tool arguments without changing driver control policies."""

    def display_state(self) -> dict[str, Any]:
        return self.get_body_state()

    def display_signals(self) -> tuple[Signal, ...]:
        joints = self.get_body_state().get("joints", {})
        specs = [
            Signal(
                field="xyz",
                group="end_effector",
                key="position_m",
                label="末端位置",
                unit="mm",
                scale=1000,
                axes=("X", "Y", "Z"),
                frame="base_link",
            ),
            Signal(
                field="opening",
                group="gripper",
                key="opening_m",
                label="夹爪开度",
                unit="mm",
                scale=1000,
            ),
        ]
        for key, field, label, unit, scale in (
            ("position_rad", "joints", "关节角", "°", 180 / math.pi),
            ("position_m", "joints", "滑轨位置", "mm", 1000.0),
            ("velocity_rad_s", "velocity", "关节速度", "°/s", 180 / math.pi),
        ):
            if key in joints:
                specs.append(
                    Signal(
                        field=field, group="joints", key=key, label=label, unit=unit, scale=scale
                    )
                )
        return tuple(specs)

    def _joint_steps(
        self, distance: float, speed_scale: float, *, minimum: float, steps: int
    ) -> int:
        speed = max(0.2, 1.8 * speed_scale)
        return max(steps, int(max(minimum, distance / speed) / float(self._model.opt.timestep)))

    @abstractmethod
    def get_body_state(self) -> dict[str, Any]: ...

    @abstractmethod
    def get_scene_objects(self) -> dict[str, Any]: ...

    @abstractmethod
    def check_reachability(
        self, x: float, y: float, z: float, *, speed_scale: float = 0.3
    ) -> dict[str, Any]: ...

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
            return self.check_reachability(
                **self._pose_arguments(args), speed_scale=float(args.get("speed_scale", 0.3))
            )
        if tool_name == "get_scene_objects":
            return self.get_scene_objects()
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
