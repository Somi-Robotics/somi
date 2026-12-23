"""MuJoCo tabletop pick-and-place backend."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import mujoco
import numpy as np

from somi.core.errors import PluginError
from somi.hal.base import RobotBackend
from somi.plugins.vision import detect_tabletop_objects_from_rgbd

DEFAULT_SCENE = (
    Path(__file__).resolve().parents[3] / "sim" / "mujoco" / "scenes" / "tabletop_pick_place.xml"
)
_SCENE_OBJECTS = ("red_cube", "blue_cube", "tray")


class MuJoCoTabletopBackend(RobotBackend):
    """Simulated 3-DOF cartesian arm + parallel gripper in MuJoCo."""

    def __init__(
        self,
        scene_path: Path | None = None,
        *,
        gui: bool = False,
        realtime: bool = False,
    ) -> None:
        path = DEFAULT_SCENE if scene_path is None else scene_path
        self._model = mujoco.MjModel.from_xml_path(str(path))
        self._data = mujoco.MjData(self._model)
        self._realtime = realtime or gui
        self._estopped = False
        self._viewer: Any = None

        # Set initial end-effector pose above the table with gripper open
        self._data.qpos[self._joint_qpos_adr("joint_x")] = 0.0
        self._data.qpos[self._joint_qpos_adr("joint_y")] = 0.0
        self._data.qpos[self._joint_qpos_adr("joint_z")] = 0.25
        self._data.qpos[self._joint_qpos_adr("left_finger_joint")] = 0.035
        self._data.qpos[self._joint_qpos_adr("right_finger_joint")] = 0.035
        self._data.ctrl[:] = [0.0, 0.0, 0.25, 0.035, 0.035]
        mujoco.mj_forward(self._model, self._data)

        if gui:
            from mujoco import viewer as mj_viewer

            self._viewer = mj_viewer.launch_passive(self._model, self._data)

    @property
    def embodiment_id(self) -> str:
        return "sim_tabletop_cartesian_v1"

    def _joint_qpos_adr(self, name: str) -> int:
        jid = mujoco.mj_name2id(self._model, mujoco.mjtObj.mjOBJ_JOINT, name)
        return int(self._model.jnt_qposadr[jid])

    def _body_pos(self, name: str) -> list[float]:
        bid = mujoco.mj_name2id(self._model, mujoco.mjtObj.mjOBJ_BODY, name)
        return [round(float(v), 4) for v in self._data.xpos[bid]]

    def _ee_pos(self) -> np.ndarray[Any, np.dtype[np.float64]]:
        sid = mujoco.mj_name2id(self._model, mujoco.mjtObj.mjOBJ_SITE, "ee_site")
        return np.array(self._data.site_xpos[sid], dtype=np.float64)

    def _step(self, n: int = 1) -> None:
        dt = float(self._model.opt.timestep)
        for _ in range(n):
            mujoco.mj_step(self._model, self._data)
            if self._viewer is not None and self._viewer.is_running():
                self._viewer.sync()
            if self._realtime:
                time.sleep(dt)

    def render_rgbd(
        self, camera: str = "top_cam", width: int = 320, height: int = 240
    ) -> dict[str, Any]:
        """Render an RGB image, depth map (m) and camera intrinsics/extrinsics."""
        cam_id = mujoco.mj_name2id(self._model, mujoco.mjtObj.mjOBJ_CAMERA, camera)
        if cam_id < 0:
            raise PluginError(f"unknown camera: {camera!r}", camera=camera)

        renderer = mujoco.Renderer(self._model, height=height, width=width)
        try:
            renderer.update_scene(self._data, camera=camera)
            rgb = renderer.render().copy()
            renderer.enable_depth_rendering()
            renderer.update_scene(self._data, camera=camera)
            depth = renderer.render().copy()
        finally:
            renderer.close()

        fovy_deg = float(self._model.cam_fovy[cam_id])
        cam_pos = np.array(self._data.cam_xpos[cam_id], dtype=np.float64)
        cam_mat = np.array(self._data.cam_xmat[cam_id], dtype=np.float64).reshape(3, 3)
        return {
            "rgb": rgb,
            "depth": depth,
            "width": width,
            "height": height,
            "fovy_deg": fovy_deg,
            "cam_pos": cam_pos,
            "cam_mat": cam_mat,
        }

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

        # Brief settle
        if not self._estopped:
            self._step(40)

        pos = [round(float(v), 4) for v in self._ee_pos()]
        return {"reached_pos_m": pos, "frame": "base_link", "estopped": self._estopped}

    def set_gripper(self, state: str, force_limit: float = 20.0) -> dict[str, Any]:
        if state not in ("open", "close"):
            raise PluginError(f"invalid gripper state: {state!r}", state=state)
        self._estopped = False
        f = float(force_limit)
        self._model.actuator_forcerange[3] = [-f, f]
        self._model.actuator_forcerange[4] = [-f, f]
        target = 0.035 if state == "open" else -0.006
        self._data.ctrl[3] = target
        self._data.ctrl[4] = target
        self._step(120)
        return {"state": state, "force_limit_n": f}

    def stop_motion(self) -> dict[str, Any]:
        self.estop()
        return {"estopped": True, "pos_m": [round(float(v), 4) for v in self._ee_pos()]}

    def estop(self) -> None:
        self._estopped = True
        pos = self._ee_pos()
        self._data.ctrl[0] = float(pos[0])
        self._data.ctrl[1] = float(pos[1])
        self._data.ctrl[2] = float(pos[2])

    def state(self) -> dict[str, Any]:
        return {
            "embodiment_id": self.embodiment_id,
            "ee_pos_m": [round(float(v), 4) for v in self._ee_pos()],
            "frame": "base_link",
            "estopped": self._estopped,
        }

    def execute(self, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool_name == "get_scene_objects":
            return self.get_scene_objects()
        if tool_name == "detect_objects_vision":
            return detect_tabletop_objects_from_rgbd(self.render_rgbd())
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

    def close(self) -> None:
        if self._viewer is not None:
            if self._viewer.is_running():
                self._viewer.close()
                time.sleep(0.1)
            self._viewer = None
