"""MuJoCo 6-DOF articulated revolute arm backend with Jacobian DLS IK."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import mujoco
import numpy as np

from somi.core.errors import PluginError
from somi.hal.base import RobotBackend
from somi.plugins.vision import detect_tabletop_objects_from_rgbd

ARM6DOF_SCENE = (
    Path(__file__).resolve().parents[3] / "sim" / "mujoco" / "scenes" / "arm6dof_cluttered.xml"
)
_ARM_JOINTS = ("j1_yaw", "j2_shoulder", "j3_elbow", "j4_roll", "j5_pitch", "j6_yaw")
_SCENE_OBJECTS = ("red_cube", "blue_cube", "yellow_cup", "tray", "divider")


class MuJoCoArm6DOFBackend(RobotBackend):
    """Simulated 6-DOF articulated arm + parallel gripper in MuJoCo."""

    def __init__(
        self,
        scene_path: Path | None = None,
        *,
        gui: bool = False,
        realtime: bool = False,
    ) -> None:
        path = ARM6DOF_SCENE if scene_path is None else scene_path
        self._model = mujoco.MjModel.from_xml_path(str(path))
        self._data = mujoco.MjData(self._model)
        self._ik_data = mujoco.MjData(self._model)
        self._realtime = realtime or gui
        self._estopped = False
        self._viewer: Any = None

        self._qpos_adrs = [self._joint_qpos_adr(j) for j in _ARM_JOINTS]
        self._dof_adrs = [self._joint_dof_adr(j) for j in _ARM_JOINTS]
        self._site_id = mujoco.mj_name2id(self._model, mujoco.mjtObj.mjOBJ_SITE, "ee_site")

        # Home pose: elbow bent forward, wrist pointing straight down
        home = [0.0, -0.55, -1.35, 0.0, -1.24, 0.0]
        for adr, val in zip(self._qpos_adrs, home, strict=True):
            self._data.qpos[adr] = val
        self._data.qpos[self._joint_qpos_adr("left_finger_joint")] = 0.035
        self._data.qpos[self._joint_qpos_adr("right_finger_joint")] = 0.035
        self._data.ctrl[:6] = home
        self._data.ctrl[6:] = [0.035, 0.035]
        mujoco.mj_forward(self._model, self._data)

        if gui:
            from mujoco import viewer as mj_viewer

            self._viewer = mj_viewer.launch_passive(self._model, self._data)

    @property
    def embodiment_id(self) -> str:
        return "sim_arm6dof_v1"

    def _joint_qpos_adr(self, name: str) -> int:
        jid = mujoco.mj_name2id(self._model, mujoco.mjtObj.mjOBJ_JOINT, name)
        return int(self._model.jnt_qposadr[jid])

    def _joint_dof_adr(self, name: str) -> int:
        jid = mujoco.mj_name2id(self._model, mujoco.mjtObj.mjOBJ_JOINT, name)
        return int(self._model.jnt_dofadr[jid])

    def _body_pos(self, name: str) -> list[float]:
        bid = mujoco.mj_name2id(self._model, mujoco.mjtObj.mjOBJ_BODY, name)
        return [round(float(v), 4) for v in self._data.xpos[bid]]

    def _ee_pos(self) -> np.ndarray[Any, np.dtype[np.float64]]:
        return np.array(self._data.site_xpos[self._site_id], dtype=np.float64)

    def _solve_ik(
        self, target_pos: np.ndarray[Any, np.dtype[np.float64]], max_iter: int = 80
    ) -> np.ndarray[Any, np.dtype[np.float64]]:
        """Damped least-squares Jacobian IK keeping gripper Z-axis pointing straight down."""
        self._ik_data.qpos[:] = self._data.qpos[:]
        q_lo = np.array([self._model.actuator_ctrlrange[i, 0] for i in range(6)])
        q_hi = np.array([self._model.actuator_ctrlrange[i, 1] for i in range(6)])
        desired_z = np.array([0.0, 0.0, -1.0], dtype=np.float64)
        jacp = np.zeros((3, self._model.nv), dtype=np.float64)
        jacr = np.zeros((3, self._model.nv), dtype=np.float64)
        damping = 0.05

        for _ in range(max_iter):
            mujoco.mj_forward(self._model, self._ik_data)
            cur_pos = self._ik_data.site_xpos[self._site_id]
            pos_err = target_pos - cur_pos

            cur_mat = self._ik_data.site_xmat[self._site_id].reshape(3, 3)
            cur_z = cur_mat[:, 2]
            ori_err = np.cross(cur_z, desired_z)

            if float(np.linalg.norm(pos_err)) < 1e-3 and float(np.linalg.norm(ori_err)) < 2e-2:
                break

            mujoco.mj_jacSite(self._model, self._ik_data, jacp, jacr, self._site_id)
            j_pos = jacp[:, self._dof_adrs]
            j_ori = jacr[:, self._dof_adrs]
            j_full = np.vstack([j_pos, 0.35 * j_ori])
            err_full = np.concatenate([pos_err, 0.35 * ori_err])

            jjt = j_full @ j_full.T + (damping**2) * np.eye(6)
            dq = j_full.T @ np.linalg.solve(jjt, err_full)
            dq = np.clip(dq, -0.2, 0.2)

            q = np.array([self._ik_data.qpos[a] for a in self._qpos_adrs]) + dq
            q = np.clip(q, q_lo, q_hi)
            for adr, val in zip(self._qpos_adrs, q, strict=True):
                self._ik_data.qpos[adr] = float(val)

        return np.array([self._ik_data.qpos[a] for a in self._qpos_adrs], dtype=np.float64)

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
        return {
            "rgb": rgb,
            "depth": depth,
            "width": width,
            "height": height,
            "fovy_deg": float(self._model.cam_fovy[cam_id]),
            "cam_pos": np.array(self._data.cam_xpos[cam_id], dtype=np.float64),
            "cam_mat": np.array(self._data.cam_xmat[cam_id], dtype=np.float64).reshape(3, 3),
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
        q_start = np.array([self._data.qpos[a] for a in self._qpos_adrs], dtype=np.float64)
        q_target = self._solve_ik(np.array([x, y, z], dtype=np.float64))
        dist = float(np.linalg.norm(q_target - q_start))
        speed_rps = max(0.2, 1.8 * float(speed_scale))
        duration = max(0.25, dist / speed_rps)
        steps = max(30, int(duration / float(self._model.opt.timestep)))

        for i in range(1, steps + 1):
            if self._estopped:
                break
            alpha = i / steps
            self._data.ctrl[:6] = q_start + alpha * (q_target - q_start)
            self._step(1)

        if not self._estopped:
            self._step(50)

        pos = [round(float(v), 4) for v in self._ee_pos()]
        return {"reached_pos_m": pos, "frame": "base_link", "estopped": self._estopped}

    def set_gripper(self, state: str, force_limit: float = 20.0) -> dict[str, Any]:
        if state not in ("open", "close"):
            raise PluginError(f"invalid gripper state: {state!r}", state=state)
        self._estopped = False
        f = float(force_limit)
        self._model.actuator_forcerange[6] = [-f, f]
        self._model.actuator_forcerange[7] = [-f, f]
        target = 0.035 if state == "open" else -0.006
        self._data.ctrl[6] = target
        self._data.ctrl[7] = target
        self._step(120)
        return {"state": state, "force_limit_n": f}

    def stop_motion(self) -> dict[str, Any]:
        self.estop()
        return {"estopped": True, "pos_m": [round(float(v), 4) for v in self._ee_pos()]}

    def estop(self) -> None:
        self._estopped = True
        for i, adr in enumerate(self._qpos_adrs):
            self._data.ctrl[i] = float(self._data.qpos[adr])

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
