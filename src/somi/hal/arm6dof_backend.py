"""MuJoCo 6-DOF articulated revolute arm backend with Jacobian DLS IK."""

from __future__ import annotations

import itertools
from pathlib import Path
from typing import Any

import mujoco
import numpy as np

from somi.core.errors import PluginError
from somi.hal.mujoco_base import MuJoCoBaseBackend
from somi.plugins.vision import detect_tabletop_objects_from_rgbd
from somi.resources import RESOURCE_ROOT

ARM6DOF_SCENE = RESOURCE_ROOT / "sim" / "mujoco" / "scenes" / "arm6dof_cluttered.xml"
_ARM_JOINTS = ("j1_yaw", "j2_shoulder", "j3_elbow", "j4_roll", "j5_pitch", "j6_yaw")
_ARM_SWEPT_BODIES = ("link2", "link3", "link4", "link5", "ee_body", "left_finger", "right_finger")
_SCENE_OBJECTS = ("red_cube", "blue_cube", "yellow_cup", "tray", "divider")


class MuJoCoArm6DOFBackend(MuJoCoBaseBackend):
    """Simulated 6-DOF articulated arm + parallel gripper in MuJoCo."""

    def __init__(
        self,
        scene_path: Path | None = None,
        *,
        gui: bool = False,
        realtime: bool = False,
    ) -> None:
        super().__init__(
            ARM6DOF_SCENE if scene_path is None else scene_path, gui=gui, realtime=realtime
        )
        self._ik_data = mujoco.MjData(self._model)
        self._qpos_adrs = [self._joint_qpos_adr(j) for j in _ARM_JOINTS]
        self._dof_adrs = [self._joint_dof_adr(j) for j in _ARM_JOINTS]
        self._swept_body_ids = [
            mujoco.mj_name2id(self._model, mujoco.mjtObj.mjOBJ_BODY, b) for b in _ARM_SWEPT_BODIES
        ]

        home = [0.0, -0.55, -1.35, 0.0, -1.24, 0.0]
        for adr, val in zip(self._qpos_adrs, home, strict=True):
            self._data.qpos[adr] = val
        self._data.qpos[self._joint_qpos_adr("left_finger_joint")] = 0.035
        self._data.qpos[self._joint_qpos_adr("right_finger_joint")] = 0.035
        self._data.ctrl[:6] = home
        self._data.ctrl[6:] = [0.035, 0.035]
        mujoco.mj_forward(self._model, self._data)
        self._launch_viewer_if_requested(gui)

    @property
    def embodiment_id(self) -> str:
        return "sim_arm6dof_v1"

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
            self.check_cancelled()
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
        else:
            raise PluginError("Inverse kinematics did not converge")
        return np.array([self._ik_data.qpos[a] for a in self._qpos_adrs], dtype=np.float64)

    def _check_ik_links_against_zones(self) -> None:
        if self.check_point is None and self.check_segment is None:
            return
        pts = [self._ik_data.xpos[bid].tolist() for bid in self._swept_body_ids if bid >= 0]
        if self.check_point is not None:
            for pt in pts:
                self.check_point(pt)
        # Check capsules connecting consecutive joints (link2 -> link3 -> link4 -> link5 -> ee)
        if self.check_segment is not None:
            for a, b in itertools.pairwise(pts):
                self.check_segment(a, b)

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

        if self.check_segment is not None or self.check_point is not None:
            self._ik_data.qpos[:] = self._data.qpos[:]
            previous = self._ee_pos().tolist()
            for i in range(1, steps + 1):
                self.check_cancelled()
                self._ik_data.qpos[self._qpos_adrs] = q_start + (i / steps) * (q_target - q_start)
                mujoco.mj_forward(self._model, self._ik_data)
                point = self._ik_data.site_xpos[self._site_id].tolist()
                if self.check_segment is not None:
                    self.check_segment(previous, point)
                self._check_ik_links_against_zones()
                previous = point

        for i in range(1, steps + 1):
            if self._estopped:
                break
            alpha = i / steps
            self._data.ctrl[:6] = q_start + alpha * (q_target - q_start)
            self._step(1)

        if not self._estopped:
            self._step(50)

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
        self._model.actuator_forcerange[6] = [-f, f]
        self._model.actuator_forcerange[7] = [-f, f]
        target = 0.035 if state == "open" else -0.006
        self._data.ctrl[6] = target
        self._data.ctrl[7] = target
        self._step(120)
        return {"state": state, "force_limit_n": f}

    def estop(self) -> None:
        self._estopped = True
        for i, joint in enumerate(("left_finger_joint", "right_finger_joint"), start=6):
            self._data.ctrl[i] = self._data.qpos[self._joint_qpos_adr(joint)]
        for i, adr in enumerate(self._qpos_adrs):
            self._data.ctrl[i] = float(self._data.qpos[adr])

    def get_body_state(self) -> dict[str, Any]:
        """Proprioceptive state snapshot (no side effects)."""
        ee = [round(float(v), 4) for v in self._ee_pos()]
        qpos = [round(float(self._data.qpos[a]), 4) for a in self._qpos_adrs]
        qvel = [round(float(self._data.qvel[a]), 4) for a in self._dof_adrs]
        lf = float(self._data.qpos[self._joint_qpos_adr("left_finger_joint")])
        rf = float(self._data.qpos[self._joint_qpos_adr("right_finger_joint")])
        opening_m = round(max(0.0, 0.056 + lf + rf), 4)
        return {
            "embodiment_id": self.embodiment_id,
            **self.identity.current.model_dump(),
            "mount_pose": self.identity.robot.mount_pose.model_dump(mode="json"),
            "end_effector": {"position_m": ee, "frame": "base_link"},
            "joints": {
                "names": list(_ARM_JOINTS),
                "position_rad": qpos,
                "velocity_rad_s": qvel,
            },
            "gripper": {"opening_m": opening_m, "holding_object": self._detect_held_object()},
            "motion": {"estopped": self._estopped},
        }

    def _orientation_error_rad(self) -> float:
        """Compute angular error (rad) between current ``_ik_data`` gripper Z and downward."""
        cur_z = self._ik_data.site_xmat[self._site_id].reshape(3, 3)[:, 2]
        nz = float(np.linalg.norm(cur_z))
        if nz < 1e-9:
            return 0.0
        cos_theta = float(np.clip(np.dot(cur_z / nz, np.array([0.0, 0.0, -1.0])), -1.0, 1.0))
        return round(float(np.arccos(cos_theta)), 4)

    def check_reachability(self, x: float, y: float, z: float) -> dict[str, Any]:
        """Non-executing IK reachability check (does not move the robot)."""
        target = np.array([x, y, z], dtype=np.float64)
        try:
            self._solve_ik(target)
            mujoco.mj_forward(self._model, self._ik_data)
            reached = self._ik_data.site_xpos[self._site_id]
            err = round(float(np.linalg.norm(reached - target)), 4)
            ori_err = self._orientation_error_rad()
            return {
                "reachable": True,
                "target_pos_m": [round(x, 4), round(y, 4), round(z, 4)],
                "estimated_error_m": err,
                "orientation_error_rad": ori_err,
                "failure_kind": None,
                "reason": "IK converged within tolerance",
            }
        except PluginError:
            mujoco.mj_forward(self._model, self._ik_data)
            reached = self._ik_data.site_xpos[self._site_id]
            err = round(float(np.linalg.norm(reached - target)), 4)
            ori_err = self._orientation_error_rad()
            if err >= 0.015:
                kind = "position_unreachable"
                reason = (
                    f"Target position unreachable (pos_err={err:.4f}m, ori_err={ori_err:.4f}rad)"
                )
            elif ori_err >= 0.02:
                kind = "orientation_unreachable"
                reason = (
                    "Target position reachable but downward orientation cannot be satisfied "
                    f"within joint limits (ori_err={ori_err:.4f}rad)"
                )
            else:
                kind = "ik_not_converged"
                reason = (
                    "IK did not converge within tolerance "
                    f"(pos_err={err:.4f}m, ori_err={ori_err:.4f}rad)"
                )
            return {
                "reachable": False,
                "target_pos_m": [round(x, 4), round(y, 4), round(z, 4)],
                "estimated_error_m": err,
                "orientation_error_rad": ori_err,
                "failure_kind": kind,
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
