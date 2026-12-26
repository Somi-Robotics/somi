"""MuJoCo 3-DOF Cartesian tabletop pick-and-place backend."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import mujoco
import numpy as np

from somi.core.errors import PluginError
from somi.hal.mujoco_base import MuJoCoBaseBackend
from somi.plugins.vision import detect_tabletop_objects_from_rgbd
from somi.resources import RESOURCE_ROOT

DEFAULT_SCENE = RESOURCE_ROOT / "sim" / "mujoco" / "scenes" / "tabletop_pick_place.xml"
_SCENE_OBJECTS = ("red_cube", "blue_cube", "tray")


class MuJoCoTabletopBackend(MuJoCoBaseBackend):
    """Simulated 3-DOF cartesian arm + parallel gripper in MuJoCo."""

    def __init__(
        self,
        scene_path: Path | None = None,
        *,
        gui: bool = False,
        realtime: bool = False,
    ) -> None:
        super().__init__(
            DEFAULT_SCENE if scene_path is None else scene_path, gui=gui, realtime=realtime
        )

        self._data.qpos[self._joint_qpos_adr("joint_x")] = 0.0
        self._data.qpos[self._joint_qpos_adr("joint_y")] = 0.0
        self._data.qpos[self._joint_qpos_adr("joint_z")] = 0.25
        self._data.qpos[self._joint_qpos_adr("left_finger_joint")] = 0.035
        self._data.qpos[self._joint_qpos_adr("right_finger_joint")] = 0.035
        self._data.ctrl[:] = [0.0, 0.0, 0.25, 0.035, 0.035]
        mujoco.mj_forward(self._model, self._data)
        self._launch_viewer_if_requested(gui)

    @property
    def embodiment_id(self) -> str:
        return "sim_tabletop_cartesian_v1"

    def get_scene_objects(self) -> dict[str, Any]:
        objects = {
            name: {"pos_m": self._body_pos(name), "frame": "base_link"} for name in _SCENE_OBJECTS
        }
        return {"objects": objects}

    def move_to_pose(
        self, x: float, y: float, z: float, speed_scale: float = 0.3
    ) -> dict[str, Any]:
        self._estopped = False
        start = self._ee_pos()
        target = np.array([x, y, z], dtype=np.float64)
        dist = float(np.linalg.norm(target - start))
        speed_mps = max(0.05, 0.6 * float(speed_scale))
        duration = max(0.2, dist / speed_mps)
        dt = float(self._model.opt.timestep)
        steps = max(20, int(duration / dt))

        for i in range(1, steps + 1):
            if self._estopped:
                break
            alpha = i / steps
            wp = start + alpha * (target - start)
            self._data.ctrl[0] = float(wp[0])
            self._data.ctrl[1] = float(wp[1])
            self._data.ctrl[2] = float(wp[2])
            self._step(1)

        if not self._estopped:
            self._step(40)

        pos = [round(float(v), 4) for v in self._ee_pos()]
        error = float(np.linalg.norm(self._ee_pos() - np.array([x, y, z])))
        if self._estopped or not error < 0.03:
            raise PluginError("Motion incomplete", error_m=error, reached_pos_m=pos)
        return {"reached_pos_m": pos, "frame": "base_link", "estopped": self._estopped}

    def set_gripper(self, state: str, force_limit: float = 20.0) -> dict[str, Any]:
        if state not in ("open", "close"):
            raise PluginError(f"invalid gripper state: {state!r}", state=state)
        self.check_cancelled()
        self._estopped = False
        f = float(force_limit)
        self._model.actuator_forcerange[3] = [-f, f]
        self._model.actuator_forcerange[4] = [-f, f]
        target = 0.035 if state == "open" else -0.006
        self._data.ctrl[3] = target
        self._data.ctrl[4] = target
        self._step(120)
        return {"state": state, "force_limit_n": f}

    def estop(self) -> None:
        self._estopped = True
        for i, joint in enumerate(("left_finger_joint", "right_finger_joint"), start=3):
            self._data.ctrl[i] = self._data.qpos[self._joint_qpos_adr(joint)]
        pos = self._ee_pos()
        self._data.ctrl[0] = float(pos[0])
        self._data.ctrl[1] = float(pos[1])
        self._data.ctrl[2] = float(pos[2])

    def get_body_state(self) -> dict[str, Any]:
        """Proprioceptive state snapshot (no side effects)."""
        ee = [round(float(v), 4) for v in self._ee_pos()]
        lf = float(self._data.qpos[self._joint_qpos_adr("left_finger_joint")])
        rf = float(self._data.qpos[self._joint_qpos_adr("right_finger_joint")])
        opening_m = round(max(0.0, 0.056 + lf + rf), 4)
        return {
            "embodiment_id": self.embodiment_id,
            **self.identity.current.model_dump(),
            "mount_pose": self.identity.robot.mount_pose.model_dump(mode="json"),
            "end_effector": {"position_m": ee, "frame": "base_link"},
            "joints": {
                "names": ["joint_x", "joint_y", "joint_z"],
                "position_m": ee,
            },
            "gripper": {"opening_m": opening_m, "holding_object": self._detect_held_object()},
            "motion": {"estopped": self._estopped},
        }

    def check_reachability(self, x: float, y: float, z: float) -> dict[str, Any]:
        """Non-executing reachability check for the Cartesian gantry."""
        in_x = -0.6 <= x <= 0.6
        in_y = -0.6 <= y <= 0.6
        in_z = 0.02 <= z <= 0.6
        reachable = in_x and in_y and in_z
        reason = "within cartesian joint limits" if reachable else "outside cartesian joint limits"
        return {
            "reachable": reachable,
            "target_pos_m": [round(x, 4), round(y, 4), round(z, 4)],
            "estimated_error_m": 0.0 if reachable else None,
            "orientation_error_rad": 0.0,
            "failure_kind": None if reachable else "position_unreachable",
            "reason": reason,
        }

    def execute(self, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool_name == "get_body_state":
            return self.get_body_state()
        if tool_name == "check_reachability":
            return self.check_reachability(
                x=float(args["x"]),
                y=float(args["y"]),
                z=float(args["z"]),
            )
        if tool_name == "get_scene_objects":
            return self.get_scene_objects()
        if tool_name == "detect_objects_vision":
            cam = str(args.get("camera", "top_cam"))
            return detect_tabletop_objects_from_rgbd(self.render_rgbd(camera=cam))
        if tool_name == "move_to_pose":
            return self.move_to_pose(
                x=float(args["x"]),
                y=float(args["y"]),
                z=float(args["z"]),
                speed_scale=float(args.get("speed_scale", 0.3)),
            )
        if tool_name == "set_gripper":
            return self.set_gripper(
                state=str(args["state"]),
                force_limit=float(args.get("force_limit", 20.0)),
            )
        if tool_name == "stop_motion":
            return self.stop_motion()
        raise PluginError(f"unsupported tool: {tool_name!r}", tool=tool_name)
