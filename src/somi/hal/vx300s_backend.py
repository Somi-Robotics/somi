"""MuJoCo Trossen ViperX 300S 6-DOF backend aligned with Somi Relay."""

from __future__ import annotations

import itertools
import math
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import mujoco
import numpy as np

from somi.core.errors import ConfigError, PluginError
from somi.hal.mujoco_base import MuJoCoBaseBackend
from somi.plugins.vision import detect_tabletop_objects_from_rgbd

REPO_ROOT = Path(__file__).resolve().parents[3]
VX300S_VENDOR_XML = (
    REPO_ROOT / "sim" / "mujoco" / "relay" / "vendor" / "trossen_vx300s" / "vx300s.xml"
)
_ARM_JOINTS = ("waist", "shoulder", "elbow", "forearm_roll", "wrist_angle", "wrist_rotate")
_ARM_SWEPT_BODIES = (
    "upper_arm_link",
    "upper_forearm_link",
    "lower_forearm_link",
    "wrist_link",
    "gripper_link",
    "left_finger_link",
    "right_finger_link",
)
_SCENE_OBJECTS = ("red_cube", "blue_cube", "yellow_cup", "tray", "divider")
_BASE_POS = (0.0, -0.18, 0.0)
_HOME_QPOS = (0.0, -0.5, 0.7, 0.0, 1.37, 0.0)
_GRIPPER_OPEN = 0.057
_GRIPPER_CLOSE = 0.021


def _build_vx300s_tabletop_xml(vendor_xml: Path) -> str:
    """Build a tabletop pick-and-place MJCF from the unmodified Menagerie vx300s model."""
    if not vendor_xml.exists():
        raise ConfigError(
            "Missing VX300S XML. Run: python sim/mujoco/relay/fetch.py --model vx300s",
            path=str(vendor_xml),
        )

    root = ET.parse(vendor_xml).getroot()
    kf = root.find("keyframe")
    if kf is not None:
        root.remove(kf)

    compiler = root.find("compiler")
    if compiler is not None:
        compiler.attrib.pop("meshdir", None)
        compiler.attrib.pop("texturedir", None)

    assets = root.find("asset")
    if assets is None:
        assets = ET.SubElement(root, "asset")
    asset_dir = vendor_xml.parent / "assets"
    for item in assets:
        if "file" in item.attrib:
            mesh_file = Path(item.attrib["file"])
            if not (asset_dir / mesh_file).is_file():
                raise ConfigError(
                    "Missing VX300S asset. Run: python sim/mujoco/relay/fetch.py --model vx300s",
                    path=str(asset_dir / mesh_file),
                )
            item.set("name", item.attrib.get("name", mesh_file.stem))
            item.set("file", str(asset_dir / mesh_file))

    ET.SubElement(
        assets,
        "texture",
        name="table_grid",
        type="2d",
        builtin="checker",
        rgb1="0.90 0.91 0.93",
        rgb2="0.82 0.84 0.87",
        width="512",
        height="512",
    )
    ET.SubElement(
        assets,
        "material",
        name="table_mat",
        texture="table_grid",
        texrepeat="6 6",
        reflectance="0.08",
    )

    option = root.find("option")
    if option is None:
        option = ET.SubElement(root, "option")
    option.set("timestep", "0.002")
    option.set("gravity", "0 0 -9.81")
    option.set("integrator", "implicitfast")

    ET.SubElement(root, "statistic", center="0.0 0.14 0.16", extent="0.95")
    visual = root.find("visual")
    if visual is None:
        visual = ET.SubElement(root, "visual")
    ET.SubElement(
        visual,
        "global",
        offwidth="960",
        offheight="720",
        azimuth="90",
        elevation="-35",
        fovy="45",
    )
    ET.SubElement(visual, "quality", shadowsize="512", offsamples="0")
    ET.SubElement(visual, "headlight", diffuse="0.7 0.7 0.7", ambient="0.32 0.32 0.32")

    world = root.find("worldbody")
    if world is None:
        raise ConfigError("Invalid vx300s MJCF: missing <worldbody>", path=str(vendor_xml))

    base = world.find("body")
    if base is None:
        raise ConfigError("Invalid vx300s MJCF: missing arm base <body>", path=str(vendor_xml))
    base.set("pos", f"{_BASE_POS[0]} {_BASE_POS[1]} {_BASE_POS[2]}")
    base.set("euler", f"0 0 {math.pi / 2:.11f}")

    # First-person wrist camera looking along gripper local +X (toward pinch site).
    gripper_body = base.find(".//body[@name='gripper_link']")
    if gripper_body is not None:
        ET.SubElement(
            gripper_body,
            "camera",
            name="wrist_cam",
            pos="0.02 0 0.045",
            xyaxes="0 -1 0 0 0 1",
            fovy="62",
        )

    ET.SubElement(
        world,
        "light",
        pos="0 0 2.2",
        dir="0 0 -1",
        directional="true",
        castshadow="false",
    )
    ET.SubElement(
        world, "camera", name="overview", pos="0.0 -1.05 0.78", xyaxes="1 0 0 0 0.62 0.78"
    )
    ET.SubElement(
        world, "camera", name="top_cam", pos="0.0 0.0 1.25", xyaxes="1 0 0 0 1 0", fovy="52"
    )
    ET.SubElement(
        world,
        "camera",
        name="side_cam",
        pos="0.0 -0.85 0.45",
        xyaxes="1 0 0 0 0.45 0.89",
        fovy="52",
    )

    ET.SubElement(
        world,
        "geom",
        name="table",
        type="plane",
        pos="0 0 0",
        size="1.2 1.2 0.05",
        material="table_mat",
        condim="4",
        friction="1.5 0.01 0.001",
    )

    tray = ET.SubElement(world, "body", name="tray", pos="-0.25 0.22 0.005")
    ET.SubElement(
        tray, "geom", name="tray_base", type="box", size="0.10 0.10 0.005", rgba="0.18 0.65 0.35 1"
    )

    divider = ET.SubElement(world, "body", name="divider", pos="0.0 0.25 0.03")
    ET.SubElement(
        divider,
        "geom",
        name="divider_geom",
        type="box",
        size="0.015 0.10 0.03",
        rgba="0.45 0.45 0.48 1",
    )

    for bname, bpos, btype, bsize, bmass, brgba in (
        ("red_cube", "0.25 0.20 0.025", "box", "0.025 0.025 0.025", "0.05", "0.88 0.22 0.22 1"),
        ("blue_cube", "0.28 0.02 0.025", "box", "0.025 0.025 0.025", "0.05", "0.12 0.30 0.92 1"),
        ("yellow_cup", "0.18 0.34 0.035", "cylinder", "0.024 0.035", "0.06", "0.95 0.80 0.12 1"),
    ):
        obj = ET.SubElement(world, "body", name=bname, pos=bpos)
        ET.SubElement(obj, "freejoint", name=f"{bname}_joint")
        ET.SubElement(
            obj,
            "geom",
            name=f"{bname}_geom",
            type=btype,
            size=bsize,
            mass=bmass,
            rgba=brgba,
            condim="4",
            friction="2.0 0.01 0.001",
        )

    return ET.tostring(root, encoding="unicode")


class MuJoCoVX300SBackend(MuJoCoBaseBackend):
    """Simulated Trossen ViperX 300S 6-DOF arm aligned with Somi Relay."""

    def __init__(
        self,
        vendor_xml: Path | None = None,
        *,
        gui: bool = False,
        realtime: bool = False,
    ) -> None:
        self._vendor_xml = VX300S_VENDOR_XML if vendor_xml is None else vendor_xml
        xml_str = _build_vx300s_tabletop_xml(self._vendor_xml)
        from somi.core.identity import IdentityScope

        self.identity = IdentityScope()
        self._model = mujoco.MjModel.from_xml_string(xml_str)
        self._data = mujoco.MjData(self._model)
        self._realtime = realtime or gui
        self._estopped = False
        self._viewer: Any = None
        self._site_id = mujoco.mj_name2id(self._model, mujoco.mjtObj.mjOBJ_SITE, "pinch")
        self._ik_data = mujoco.MjData(self._model)
        self._qpos_adrs = [self._joint_qpos_adr(j) for j in _ARM_JOINTS]
        self._dof_adrs = [self._joint_dof_adr(j) for j in _ARM_JOINTS]
        self._left_finger_bid = mujoco.mj_name2id(
            self._model, mujoco.mjtObj.mjOBJ_BODY, "left_finger_link"
        )
        self._right_finger_bid = mujoco.mj_name2id(
            self._model, mujoco.mjtObj.mjOBJ_BODY, "right_finger_link"
        )
        self._swept_body_ids = [
            mujoco.mj_name2id(self._model, mujoco.mjtObj.mjOBJ_BODY, b) for b in _ARM_SWEPT_BODIES
        ]
        self._q_lo = np.array([self._model.actuator_ctrlrange[i, 0] for i in range(6)])
        self._q_hi = np.array([self._model.actuator_ctrlrange[i, 1] for i in range(6)])
        self._arm_kp = np.array([self._model.actuator_gainprm[i, 0] for i in range(6)])

        for adr, val in zip(self._qpos_adrs, _HOME_QPOS, strict=True):
            self._data.qpos[adr] = val
        self._data.qpos[self._joint_qpos_adr("left_finger")] = _GRIPPER_OPEN
        self._data.qpos[self._joint_qpos_adr("right_finger")] = -_GRIPPER_OPEN
        self._data.ctrl[6] = _GRIPPER_OPEN
        self._apply_gravity_ff(np.array(_HOME_QPOS, dtype=np.float64))
        mujoco.mj_forward(self._model, self._data)

        self._launch_viewer_if_requested(gui)
        if self._viewer is not None:
            with self._viewer.lock():
                mujoco.mjv_defaultFreeCamera(self._model, self._viewer.cam)

    @property
    def embodiment_id(self) -> str:
        return "sim_vx300s_v1"

    def _apply_gravity_ff(self, q_des: np.ndarray[Any, np.dtype[np.float64]]) -> None:
        """Apply position command with static gravity bias compensation."""
        self._ik_data.qpos[:] = self._data.qpos[:]
        for adr, val in zip(self._qpos_adrs, q_des, strict=True):
            self._ik_data.qpos[adr] = float(val)
        self._ik_data.qvel[:] = 0.0
        mujoco.mj_forward(self._model, self._ik_data)
        bias = self._ik_data.qfrc_bias[self._dof_adrs]
        q_cmd = np.clip(q_des + bias / self._arm_kp, self._q_lo, self._q_hi)
        self._data.ctrl[:6] = q_cmd

    def _gripper_yaw_rad(self) -> float:
        """Return horizontal orientation (rad) of the gripper finger-opening axis."""
        y_axis = self._data.site_xmat[self._site_id].reshape(3, 3)[:, 1]
        return float(math.atan2(y_axis[1], y_axis[0]))

    def _detect_held_object(self) -> str | None:
        """Detect movable object held across all 9 collision pads on each ViperX finger."""
        if self._left_finger_bid < 0 or self._right_finger_bid < 0:
            return None
        robot_root_id = int(self._model.body_rootid[self._left_finger_bid])
        left_hits: set[str] = set()
        right_hits: set[str] = set()
        for i in range(int(self._data.ncon)):
            con = self._data.contact[i]
            b1 = int(self._model.geom_bodyid[int(con.geom1)])
            b2 = int(self._model.geom_bodyid[int(con.geom2)])
            if b1 == self._left_finger_bid or b2 == self._left_finger_bid:
                other = b2 if b1 == self._left_finger_bid else b1
                if self._is_graspable_body(other, robot_root_id):
                    name = mujoco.mj_id2name(self._model, mujoco.mjtObj.mjOBJ_BODY, other)
                    if name:
                        left_hits.add(name)
            if b1 == self._right_finger_bid or b2 == self._right_finger_bid:
                other = b2 if b1 == self._right_finger_bid else b1
                if self._is_graspable_body(other, robot_root_id):
                    name = mujoco.mj_id2name(self._model, mujoco.mjtObj.mjOBJ_BODY, other)
                    if name:
                        right_hits.add(name)
        held = left_hits & right_hits
        return sorted(held)[0] if held else None

    def _solve_ik_from_seed(
        self,
        target_pos: np.ndarray[Any, np.dtype[np.float64]],
        seed: np.ndarray[Any, np.dtype[np.float64]],
        yaw_rad: float | None = None,
        max_iter: int = 120,
    ) -> tuple[bool, np.ndarray[Any, np.dtype[np.float64]]]:
        """Damped least-squares IK keeping pinch +X downward and optional finger yaw."""
        self._ik_data.qpos[:] = self._data.qpos[:]
        for adr, val in zip(self._qpos_adrs, seed, strict=True):
            self._ik_data.qpos[adr] = float(val)
        desired_x = np.array([0.0, 0.0, -1.0], dtype=np.float64)
        desired_y = (
            np.array([math.cos(yaw_rad), math.sin(yaw_rad), 0.0], dtype=np.float64)
            if yaw_rad is not None
            else None
        )
        jacp = np.zeros((3, self._model.nv), dtype=np.float64)
        jacr = np.zeros((3, self._model.nv), dtype=np.float64)
        damping = 0.05

        for _ in range(max_iter):
            self.check_cancelled()
            mujoco.mj_forward(self._model, self._ik_data)
            cur_pos = self._ik_data.site_xpos[self._site_id]
            pos_err = target_pos - cur_pos
            cur_mat = self._ik_data.site_xmat[self._site_id].reshape(3, 3)
            ori_err = np.cross(cur_mat[:, 0], desired_x)
            if desired_y is not None:
                cur_y = cur_mat[:, 1]
                cross_y = np.cross(cur_y, desired_y)
                # Break 180-degree cross-product deadzone around vertical axis.
                if float(np.dot(cur_y, desired_y)) < -0.95 and float(np.linalg.norm(cross_y)) < 0.2:
                    cross_y = cross_y + 0.5 * desired_x
                ori_err = ori_err + cross_y

            if float(np.linalg.norm(pos_err)) < 1e-3 and float(np.linalg.norm(ori_err)) < 2e-2:
                return True, np.array(
                    [self._ik_data.qpos[a] for a in self._qpos_adrs], dtype=np.float64
                )

            mujoco.mj_jacSite(self._model, self._ik_data, jacp, jacr, self._site_id)
            j_full = np.vstack([jacp[:, self._dof_adrs], 0.35 * jacr[:, self._dof_adrs]])
            err_full = np.concatenate([pos_err, 0.35 * ori_err])
            jjt = j_full @ j_full.T + (damping**2) * np.eye(6)
            dq = np.clip(j_full.T @ np.linalg.solve(jjt, err_full), -0.25, 0.25)
            q = np.clip(
                np.array([self._ik_data.qpos[a] for a in self._qpos_adrs]) + dq,
                self._q_lo,
                self._q_hi,
            )
            for adr, val in zip(self._qpos_adrs, q, strict=True):
                self._ik_data.qpos[adr] = float(val)

        return False, np.array([self._ik_data.qpos[a] for a in self._qpos_adrs], dtype=np.float64)

    def _solve_ik(
        self,
        target_pos: np.ndarray[Any, np.dtype[np.float64]],
        yaw_rad: float | None = None,
    ) -> np.ndarray[Any, np.dtype[np.float64]]:
        dx = float(target_pos[0]) - _BASE_POS[0]
        dy = float(target_pos[1]) - _BASE_POS[1]
        init_waist = float(
            np.clip(math.atan2(dy, dx) - math.pi / 2.0, self._q_lo[0], self._q_hi[0])
        )
        aimed_seed = np.array([init_waist, -0.5, 0.7, 0.0, 1.37, 0.0], dtype=np.float64)
        cur_seed = np.array([self._data.qpos[a] for a in self._qpos_adrs], dtype=np.float64)

        for seed in (aimed_seed, cur_seed):
            ok, q = self._solve_ik_from_seed(target_pos, seed, yaw_rad=yaw_rad)
            if ok:
                return q
        raise PluginError("Inverse kinematics did not converge")

    def _check_ik_links_against_zones(self) -> None:
        if self.check_point is None and self.check_segment is None:
            return
        pts = [self._ik_data.xpos[bid].tolist() for bid in self._swept_body_ids if bid >= 0]
        if self.check_point is not None:
            for pt in pts:
                self.check_point(pt)
        if self.check_segment is not None:
            for a, b in itertools.pairwise(pts):
                self.check_segment(a, b)

    def get_scene_objects(self) -> dict[str, Any]:
        objects = {
            name: {"pos_m": self._body_pos(name), "frame": "base_link"} for name in _SCENE_OBJECTS
        }
        return {"objects": objects}

    def move_to_pose(
        self,
        x: float,
        y: float,
        z: float,
        speed_scale: float = 0.3,
        yaw_rad: float | None = None,
    ) -> dict[str, Any]:
        self._estopped = False
        q_start = np.array([self._data.qpos[a] for a in self._qpos_adrs], dtype=np.float64)
        target = np.array([x, y, z], dtype=np.float64)
        q_target = self._solve_ik(target, yaw_rad=yaw_rad)
        dist = float(np.linalg.norm(q_target - q_start))
        speed_rps = max(0.2, 1.8 * float(speed_scale))
        duration = max(0.3, dist / speed_rps)
        steps = max(40, int(duration / float(self._model.opt.timestep)))

        if self.check_segment is not None or self.check_point is not None:
            self._ik_data.qpos[:] = self._data.qpos[:]
            previous = self._ee_pos().tolist()
            for i in range(1, steps + 1):
                self.check_cancelled()
                for adr, val in zip(
                    self._qpos_adrs,
                    q_start + (i / steps) * (q_target - q_start),
                    strict=True,
                ):
                    self._ik_data.qpos[adr] = float(val)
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
            self._apply_gravity_ff(q_start + alpha * (q_target - q_start))
            self._step(1)

        if not self._estopped:
            self._apply_gravity_ff(q_target)
            self._step(80)

        pos = [round(float(v), 4) for v in self._ee_pos()]
        error = float(np.linalg.norm(self._ee_pos() - target))
        if self._estopped or not error < 0.03:
            raise PluginError("Motion incomplete", error_m=error, reached_pos_m=pos)
        return {
            "reached_pos_m": pos,
            "gripper_yaw_rad": round(self._gripper_yaw_rad(), 4),
            "frame": "base_link",
            "estopped": self._estopped,
        }

    def set_gripper(self, state: str, force_limit: float = 20.0) -> dict[str, Any]:
        if state not in ("open", "close"):
            raise PluginError(f"invalid gripper state: {state!r}", state=state)
        self.check_cancelled()
        self._estopped = False
        f = float(force_limit)
        self._model.actuator_forcerange[6] = [-f, f]
        self._data.ctrl[6] = _GRIPPER_OPEN if state == "open" else _GRIPPER_CLOSE
        self._step(150)
        return {"state": state, "force_limit_n": f}

    def estop(self) -> None:
        self._estopped = True
        self._data.ctrl[6] = float(self._data.qpos[self._joint_qpos_adr("left_finger")])
        for i, adr in enumerate(self._qpos_adrs):
            self._data.ctrl[i] = float(self._data.qpos[adr])

    def get_body_state(self) -> dict[str, Any]:
        ee = [round(float(v), 4) for v in self._ee_pos()]
        qpos = [round(float(self._data.qpos[a]), 4) for a in self._qpos_adrs]
        qvel = [round(float(self._data.qvel[a]), 4) for a in self._dof_adrs]
        lf = float(self._data.qpos[self._joint_qpos_adr("left_finger")])
        opening_m = round(max(0.0, 2.0 * (lf - 0.0125)), 4)
        return {
            "embodiment_id": self.embodiment_id,
            **self.identity.current.model_dump(),
            "mount_pose": self.identity.robot.mount_pose.model_dump(mode="json"),
            "end_effector": {
                "position_m": ee,
                "gripper_yaw_rad": round(self._gripper_yaw_rad(), 4),
                "frame": "base_link",
            },
            "joints": {
                "names": list(_ARM_JOINTS),
                "position_rad": qpos,
                "velocity_rad_s": qvel,
            },
            "gripper": {"opening_m": opening_m, "holding_object": self._detect_held_object()},
            "cameras": ["wrist_cam", "top_cam", "side_cam"],
            "motion": {"estopped": self._estopped},
        }

    def _orientation_error_rad(self, yaw_rad: float | None) -> float:
        """Compute worst-case angular error (rad) of current ``_ik_data`` pinch pose."""

        def _angle(a: Any, b: Any) -> float:
            na, nb = float(np.linalg.norm(a)), float(np.linalg.norm(b))
            if na < 1e-9 or nb < 1e-9:
                return 0.0
            return float(math.acos(float(np.clip(np.dot(a / na, b / nb), -1.0, 1.0))))

        cur_mat = self._ik_data.site_xmat[self._site_id].reshape(3, 3)
        tilt_err = _angle(cur_mat[:, 0], np.array([0.0, 0.0, -1.0], dtype=np.float64))
        yaw_err = (
            _angle(
                cur_mat[:, 1],
                np.array([math.cos(yaw_rad), math.sin(yaw_rad), 0.0], dtype=np.float64),
            )
            if yaw_rad is not None
            else 0.0
        )
        return round(max(tilt_err, yaw_err), 4)

    def check_reachability(
        self, x: float, y: float, z: float, yaw_rad: float | None = None
    ) -> dict[str, Any]:
        target = np.array([x, y, z], dtype=np.float64)
        try:
            self._solve_ik(target, yaw_rad=yaw_rad)
            mujoco.mj_forward(self._model, self._ik_data)
            reached = self._ik_data.site_xpos[self._site_id]
            err = round(float(np.linalg.norm(reached - target)), 4)
            ori_err = self._orientation_error_rad(yaw_rad)
            return {
                "reachable": True,
                "target_pos_m": [round(x, 4), round(y, 4), round(z, 4)],
                "yaw_rad": round(yaw_rad, 4) if yaw_rad is not None else None,
                "estimated_error_m": err,
                "orientation_error_rad": ori_err,
                "failure_kind": None,
                "reason": "IK converged within tolerance",
            }
        except PluginError:
            mujoco.mj_forward(self._model, self._ik_data)
            reached = self._ik_data.site_xpos[self._site_id]
            err = round(float(np.linalg.norm(reached - target)), 4)
            ori_err = self._orientation_error_rad(yaw_rad)
            if err >= 0.015:
                kind = "position_unreachable"
                reason = (
                    f"Target position unreachable (pos_err={err:.4f}m, ori_err={ori_err:.4f}rad)"
                )
            elif ori_err >= 0.02:
                kind = "orientation_unreachable"
                reason = (
                    "Target position reachable but requested orientation/yaw cannot be satisfied "
                    f"within joint limits (ori_err={ori_err:.4f}rad; try adjusting yaw_rad)"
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
                "yaw_rad": round(yaw_rad, 4) if yaw_rad is not None else None,
                "estimated_error_m": err,
                "orientation_error_rad": ori_err,
                "failure_kind": kind,
                "reason": reason,
            }

    def execute(self, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool_name == "get_body_state":
            return self.get_body_state()
        if tool_name == "check_reachability":
            yaw_raw = args.get("yaw_rad")
            return self.check_reachability(
                x=float(args["x"]),
                y=float(args["y"]),
                z=float(args["z"]),
                yaw_rad=float(yaw_raw) if yaw_raw is not None else None,
            )
        if tool_name == "get_scene_objects":
            return self.get_scene_objects()
        if tool_name == "detect_objects_vision":
            cam = str(args.get("camera", "top_cam"))
            return detect_tabletop_objects_from_rgbd(self.render_rgbd(camera=cam))
        if tool_name == "move_to_pose":
            yaw_raw = args.get("yaw_rad")
            return self.move_to_pose(
                x=float(args["x"]),
                y=float(args["y"]),
                z=float(args["z"]),
                speed_scale=float(args.get("speed_scale", 0.3)),
                yaw_rad=float(yaw_raw) if yaw_raw is not None else None,
            )
        if tool_name == "set_gripper":
            return self.set_gripper(
                state=str(args["state"]),
                force_limit=float(args.get("force_limit", 20.0)),
            )
        if tool_name == "stop_motion":
            return self.stop_motion()
        raise PluginError(f"unsupported tool: {tool_name!r}", tool=tool_name)
