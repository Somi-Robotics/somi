"""MuJoCo Trossen ViperX 300S 6-DOF backend aligned with Somi Relay."""

from __future__ import annotations

import itertools
import math
from pathlib import Path
from typing import Any

import mujoco
import numpy as np

from somi.common.station import StationPose
from somi.contracts.feedback import make_feedback
from somi.core.errors import ConfigError, GuardRejectionError, PluginError
from somi.plugins.drivers.mujoco_vx300s.model import BASE_POS as _BASE_POS
from somi.plugins.drivers.mujoco_vx300s.model import (
    VX300S_VENDOR_XML,
    _build_vx300s_tabletop_xml,
)
from somi.plugins.simulators.mujoco.tabletop import TabletopBackend
from somi.plugins.simulators.mujoco.world import SharedMuJoCoWorld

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
_LOGICAL_CAMERAS = ("wrist_cam", "top_cam", "side_cam")
_SCENE_OBJECTS = ("red_cube", "blue_cube", "yellow_cup", "tray", "divider")
_HOME_QPOS = (0.0, -0.5, 0.7, 0.0, 1.37, 0.0)
_GRIPPER_OPEN = 0.057
_GRIPPER_CLOSE = 0.021


class MuJoCoVX300SBackend(TabletopBackend):
    """Simulated Trossen ViperX 300S 6-DOF arm aligned with Somi Relay.

    Supports both standalone single-robot operation (default) and attaching
    multiple prefixed arms to one :class:`SharedMuJoCoWorld`.
    """

    def __init__(
        self,
        vendor_xml: Path | None = None,
        *,
        gui: bool = False,
        realtime: bool = False,
        shared_world: SharedMuJoCoWorld | None = None,
        prefix: str = "",
        station_pose: StationPose | None = None,
    ) -> None:
        from somi.core.identity import IdentityScope

        self.identity = IdentityScope()
        self._prefix = prefix
        self._station = StationPose() if station_pose is None else station_pose
        self._vendor_xml = VX300S_VENDOR_XML if vendor_xml is None else vendor_xml
        if shared_world is None:
            xml_str = _build_vx300s_tabletop_xml(self._vendor_xml)
            self._world = SharedMuJoCoWorld.from_xml_string(
                xml_str, world_id="standalone_vx300s", gui=gui, realtime=realtime
            )
            self._owns_world = True
        else:
            self._world = shared_world
            self._owns_world = False

        self._model = self._world.model
        self._data = self._world.data
        self._realtime = realtime or gui
        self._estopped = False
        self._viewer: Any = None
        self._ik_data = mujoco.MjData(self._model)

        self._site_id = self._require_id(mujoco.mjtObj.mjOBJ_SITE, "pinch")
        self._qpos_adrs = [self._joint_qpos_adr(self._mj_name(j)) for j in _ARM_JOINTS]
        self._dof_adrs = [self._joint_dof_adr(self._mj_name(j)) for j in _ARM_JOINTS]
        self._left_finger_qadr = self._joint_qpos_adr(self._mj_name("left_finger"))
        self._right_finger_qadr = self._joint_qpos_adr(self._mj_name("right_finger"))

        self._arm_act_ids = [self._require_id(mujoco.mjtObj.mjOBJ_ACTUATOR, j) for j in _ARM_JOINTS]
        self._gripper_act_id = self._require_id(mujoco.mjtObj.mjOBJ_ACTUATOR, "gripper")

        self._left_finger_bid = self._require_id(mujoco.mjtObj.mjOBJ_BODY, "left_finger_link")
        self._right_finger_bid = self._require_id(mujoco.mjtObj.mjOBJ_BODY, "right_finger_link")
        self._robot_root_id = int(self._model.body_rootid[self._left_finger_bid])
        self._loss_at_start = self._world.last_loss
        self._initial_contact: dict[str, float] = {}
        self._expected: str | None = None
        self._miss_since: float | None = None
        self._world.register_robot_root(self._robot_root_id, self._prefix.rstrip("_") or "vx300s")
        self._swept_body_ids = [
            self._require_id(mujoco.mjtObj.mjOBJ_BODY, b) for b in _ARM_SWEPT_BODIES
        ]

        self._authorized_cameras: dict[str, str] = {}
        for cam in _LOGICAL_CAMERAS:
            mj_cam = self._mj_name(cam)
            if mujoco.mj_name2id(self._model, mujoco.mjtObj.mjOBJ_CAMERA, mj_cam) >= 0:
                self._authorized_cameras[cam] = mj_cam

        self._q_lo = np.array([self._model.actuator_ctrlrange[i, 0] for i in self._arm_act_ids])
        self._q_hi = np.array([self._model.actuator_ctrlrange[i, 1] for i in self._arm_act_ids])
        self._arm_kp = np.array([self._model.actuator_gainprm[i, 0] for i in self._arm_act_ids])

        with self._world.lock:
            for adr, val in zip(self._qpos_adrs, _HOME_QPOS, strict=True):
                self._data.qpos[adr] = val
            self._data.qpos[self._left_finger_qadr] = _GRIPPER_OPEN
            self._data.qpos[self._right_finger_qadr] = -_GRIPPER_OPEN
            self._world.write_ctrl([self._gripper_act_id], [_GRIPPER_OPEN])
            self._apply_gravity_ff(np.array(_HOME_QPOS, dtype=np.float64))
            mujoco.mj_forward(self._model, self._data)

            self._tip_x = float(self._gripper_bounds()["left_finger_link"]["max_m"][0])
        self._world.register_grasp_monitor(self._robot_root_id, self._check_grasp_loss)

    def _mj_name(self, raw: str) -> str:
        return f"{self._prefix}{raw}"

    def _require_id(self, obj_type: mujoco.mjtObj, raw_name: str) -> int:
        full_name = self._mj_name(raw_name)
        idx = int(mujoco.mj_name2id(self._model, obj_type, full_name))
        if idx < 0:
            raise ConfigError(
                f"Missing MuJoCo object {full_name!r} for prefix {self._prefix!r}",
                name=full_name,
            )
        return idx

    @property
    def embodiment_id(self) -> str:
        return "sim_vx300s_v1"

    def _duration_steps(self, seconds: float) -> int:
        return max(4, round(seconds / float(self._model.opt.timestep)))

    def _step(self, n: int = 1) -> None:
        def check() -> None:
            self.check_cancelled()
            loss = self._world.last_loss
            if loss is not None and loss != self._loss_at_start:
                self._estopped = True
                with self._world.lock:
                    self._apply_gravity_ff(self._data.qpos[self._qpos_adrs].copy())
                raise PluginError(
                    f"{loss[1]} lost bilateral contact with {loss[2]}; reobserve before moving",
                    failure_kind="grasp_lost",
                    robot_id=loss[1],
                    object_id=loss[2],
                    tick=loss[0],
                    execution_feedback=make_feedback(
                        code="grasp.lost",
                        severity="error",
                        requires_reassessment=True,
                        message=(
                            f"{loss[1]} lost bilateral contact with {loss[2]}; "
                            "reobserve before moving"
                        ),
                    ),
                )

        self._world.step(n, cancel_check=check)
        check()

    def _ee_pos(self) -> np.ndarray[Any, np.dtype[np.float64]]:
        with self._world.lock:
            pos_world = np.array(self._data.site_xpos[self._site_id], dtype=np.float64)
        return self._station.world_to_local_pos(pos_world)

    def _current_swept_world_pts(self) -> list[list[float]]:
        with self._world.lock:
            pts = [self._data.xpos[bid].tolist() for bid in self._swept_body_ids if bid >= 0]
            pts.append(self._data.site_xpos[self._site_id].tolist())
        return pts

    def _update_zone_occupancy(self) -> None:
        if self._world.zones.has_zones():
            self._world.zones.auto_update_from_points(
                self.identity.robot.robot_id, self._current_swept_world_pts()
            )

    def render_rgbd(
        self, camera: str = "top_cam", width: int = 320, height: int = 240
    ) -> dict[str, Any]:
        mj_cam = self._authorized_cameras.get(camera)
        if mj_cam is None:
            raise PluginError(f"unknown or unauthorized camera: {camera!r}", camera=camera)
        if self.camera_access is not None:
            self.camera_access.require(camera)
        return self._world.render_rgbd(
            mj_cam,
            logical_name=camera,
            station=self._station,
            width=width,
            height=height,
        )

    def _apply_gravity_ff(self, q_des: np.ndarray[Any, np.dtype[np.float64]]) -> None:
        """Apply position command with static gravity bias compensation."""
        self._world.copy_qpos_into(self._ik_data.qpos)
        for adr, val in zip(self._qpos_adrs, q_des, strict=True):
            self._ik_data.qpos[adr] = float(val)
        self._ik_data.qvel[:] = 0.0
        mujoco.mj_forward(self._model, self._ik_data)
        bias = self._ik_data.qfrc_bias[self._dof_adrs]
        q_cmd = np.clip(q_des + bias / self._arm_kp, self._q_lo, self._q_hi)
        self._world.write_ctrl(self._arm_act_ids, [float(v) for v in q_cmd])

    def _gripper_yaw_rad(self) -> float:
        """Return horizontal orientation (rad) of the gripper axis in local ``base_link``."""
        with self._world.lock:
            y_axis = self._data.site_xmat[self._site_id].reshape(3, 3)[:, 1]
            world_yaw = math.atan2(float(y_axis[1]), float(y_axis[0]))
        return self._station.world_to_local_yaw(world_yaw)

    def _grasp_state(self) -> dict[str, Any]:
        """Tactile proxy only. Never read the object's pose or velocity."""
        with self._world.lock:
            origin = self._data.site_xpos[self._site_id]
            axis = self._data.site_xmat[self._site_id].reshape(3, 3)[:, 0]
            hits: dict[str, dict[str, list[float]]] = {}
            for con in self._data.contact:
                if con.dist > 0:
                    continue
                a, b = (int(self._model.geom_bodyid[g]) for g in con.geom)
                for finger, other in ((a, b), (b, a)):
                    if finger not in (self._left_finger_bid, self._right_finger_bid):
                        continue
                    if not self._is_graspable_body(other, self._robot_root_id):
                        continue
                    name = self._model.body(other).name
                    if name:
                        side = "left" if finger == self._left_finger_bid else "right"
                        hits.setdefault(name, {}).setdefault(side, []).append(
                            float((con.pos - origin) @ axis)
                        )
            held = sorted(name for name, sides in hits.items() if len(sides) == 2)
            if not held:
                return {
                    "object_id": None,
                    "contact": "unilateral" if hits else "none",
                    "stability": "unknown",
                }
            obj = held[0]
            # Distal 5 mm of the VX300S pad is a warning band, not a force estimate.
            ranges = {
                side: [round(min(xs), 5), round(max(xs), 5)] for side, xs in hits[obj].items()
            }
            tip_only = all(min(xs) >= self._tip_x - 0.005 for xs in hits[obj].values())
            return {
                "object_id": obj,
                "contact": "bilateral",
                "pad_x_range_m": ranges,
                "contact_shift_m": {
                    side: round(sum(limits) / 2 - self._initial_contact[side], 5)
                    for side, limits in ranges.items()
                }
                if obj == self._expected and self._initial_contact
                else None,
                "stability": "tip_only" if tip_only else "unknown",
            }

    def _detect_held_object(self) -> str | None:
        obj: str | None = self._grasp_state()["object_id"]
        return obj

    def _check_grasp_loss(self) -> str | None:
        """Called under the world lock. Debounce transient solver contact gaps."""
        if self._expected is None:
            return None
        if self._detect_held_object() == self._expected:
            self._miss_since = None
        elif self._miss_since is None:
            self._miss_since = float(self._data.time)
        elif self._data.time - self._miss_since >= 0.04:
            lost = self._expected
            self._expected = None
            self._miss_since = None
            return lost
        return None

    def _gripper_bounds(self) -> dict[str, Any]:
        """Bounds of collision shapes in pinch coordinates at current finger opening."""
        origin = self._data.site_xpos[self._site_id]
        axes = self._data.site_xmat[self._site_id].reshape(3, 3)
        bounds = {}
        for link in ("gripper_link", "gripper_prop_link", "left_finger_link", "right_finger_link"):
            body = self._model.body(self._mj_name(link))
            clouds = []
            for g in range(int(body.geomadr[0]), int(body.geomadr[0] + body.geomnum[0])):
                if not (self._model.geom_contype[g] or self._model.geom_conaffinity[g]):
                    continue
                if self._model.geom_type[g] == mujoco.mjtGeom.mjGEOM_BOX:
                    verts = (
                        np.array(list(itertools.product((-1, 1), repeat=3)))
                        * self._model.geom_size[g]
                    )
                elif self._model.geom_type[g] == mujoco.mjtGeom.mjGEOM_MESH:
                    mesh = self._model.geom_dataid[g]
                    start = self._model.mesh_vertadr[mesh]
                    verts = self._model.mesh_vert[start : start + self._model.mesh_vertnum[mesh]]
                else:
                    raise ConfigError("Unsupported gripper collision shape", link=link)
                rot = self._data.geom_xmat[g].reshape(3, 3)
                clouds.append((verts @ rot.T + self._data.geom_xpos[g] - origin) @ axes)
            cloud = np.concatenate(clouds)
            bounds[link] = {
                "min_m": cloud.min(axis=0).round(6).tolist(),
                "max_m": cloud.max(axis=0).round(6).tolist(),
            }
        return bounds

    def _solve_ik_from_seed(
        self,
        target_world: np.ndarray[Any, np.dtype[np.float64]],
        seed: np.ndarray[Any, np.dtype[np.float64]],
        yaw_world: float | None = None,
        max_iter: int = 120,
    ) -> tuple[bool, np.ndarray[Any, np.dtype[np.float64]]]:
        """Damped least-squares IK keeping pinch +X downward and optional world finger yaw."""
        self._world.copy_qpos_into(self._ik_data.qpos)
        for adr, val in zip(self._qpos_adrs, seed, strict=True):
            self._ik_data.qpos[adr] = float(val)
        desired_x = np.array([0.0, 0.0, -1.0], dtype=np.float64)
        desired_y = (
            np.array([math.cos(yaw_world), math.sin(yaw_world), 0.0], dtype=np.float64)
            if yaw_world is not None
            else None
        )
        jacp = np.zeros((3, self._model.nv), dtype=np.float64)
        jacr = np.zeros((3, self._model.nv), dtype=np.float64)
        damping = 0.05

        for _ in range(max_iter):
            self.check_cancelled()
            mujoco.mj_forward(self._model, self._ik_data)
            cur_pos = self._ik_data.site_xpos[self._site_id]
            pos_err = target_world - cur_pos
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
        target_local: np.ndarray[Any, np.dtype[np.float64]],
        yaw_rad: float | None = None,
    ) -> np.ndarray[Any, np.dtype[np.float64]]:
        dx = float(target_local[0]) - _BASE_POS[0]
        dy = float(target_local[1]) - _BASE_POS[1]
        init_waist = float(
            np.clip(math.atan2(dy, dx) - math.pi / 2.0, self._q_lo[0], self._q_hi[0])
        )
        aimed_seed = np.array([init_waist, -0.5, 0.7, 0.0, 1.37, 0.0], dtype=np.float64)
        with self._world.lock:
            cur_seed = np.array([self._data.qpos[a] for a in self._qpos_adrs], dtype=np.float64)
        target_world = self._station.local_to_world_pos(target_local)
        yaw_world = self._station.local_to_world_yaw(yaw_rad) if yaw_rad is not None else None

        for seed in (aimed_seed, cur_seed):
            ok, q = self._solve_ik_from_seed(target_world, seed, yaw_world=yaw_world)
            if ok:
                return q
        raise PluginError("Inverse kinematics did not converge")

    def _check_ik_links_against_zones(self) -> None:
        check_local = self.check_point is not None or self.check_segment is not None
        check_shared = self._world.zones.has_zones()
        check_peer = self._world.has_peer_robots(self._robot_root_id)
        if not check_local and not check_shared and not check_peer:
            return
        if check_peer:
            for i in range(int(self._ik_data.ncon)):
                con = self._ik_data.contact[i]
                r1 = int(self._model.body_rootid[int(self._model.geom_bodyid[int(con.geom1)])])
                r2 = int(self._model.body_rootid[int(self._model.geom_bodyid[int(con.geom2)])])
                if r1 == self._robot_root_id:
                    peer = self._world.peer_robot_for_root(r2, self._robot_root_id)
                elif r2 == self._robot_root_id:
                    peer = self._world.peer_robot_for_root(r1, self._robot_root_id)
                else:
                    peer = None
                if peer is not None:
                    first, second = (
                        (con.geom1, con.geom2)
                        if r1 == self._robot_root_id
                        else (con.geom2, con.geom1)
                    )
                    own, other = (
                        self._model.body(int(self._model.geom_bodyid[g])).name
                        for g in (first, second)
                    )
                    raise GuardRejectionError(
                        f"Trajectory collides with peer robot {peer!r}: {own} / {other}",
                        own_link=own,
                        peer_link=other,
                        frame="base_link",
                        contact_m=[
                            round(float(v), 5) for v in self._station.world_to_local_pos(con.pos)
                        ],
                        rule="coordination.peer_collision_risk",
                        peer_robot_id=peer,
                        execution_feedback=make_feedback(
                            code="coordination.peer_collision_risk",
                            severity="error",
                            requires_reassessment=True,
                            message=(
                                f"Trajectory collides with peer robot {peer!r}: {own} / {other}"
                            ),
                        ),
                    )
        if not check_local and not check_shared:
            return
        robot_id = self.identity.robot.robot_id
        pts_world = [self._ik_data.xpos[bid].tolist() for bid in self._swept_body_ids if bid >= 0]
        if check_shared:
            for pt_w in pts_world:
                self._world.zones.check_world_point(robot_id, pt_w)
            for a_w, b_w in itertools.pairwise(pts_world):
                self._world.zones.check_world_segment(robot_id, a_w, b_w)
        if check_local:
            pts_local: list[list[float]] = [
                [float(v) for v in self._station.world_to_local_pos(pt_w)] for pt_w in pts_world
            ]
            if self.check_point is not None:
                for pt in pts_local:
                    self.check_point(pt)
            if self.check_segment is not None:
                for a, b in itertools.pairwise(pts_local):
                    self.check_segment(a, b)

    def get_scene_objects(self) -> dict[str, Any]:
        if not self._owns_world:
            raise PluginError(
                "Ground-truth get_scene_objects is disabled in shared worlds; use onboard cameras"
            )
        objects = {
            name: {"pos_m": self._body_pos(name), "frame": "base_link"} for name in _SCENE_OBJECTS
        }
        return {"objects": objects}

    def _preflight(
        self, q_start: np.ndarray[Any, Any], q_target: np.ndarray[Any, Any], steps: int
    ) -> None:
        need_local = self.check_segment is not None or self.check_point is not None
        need_shared = self._world.zones.has_zones()
        need_peer = self._world.has_peer_robots(self._robot_root_id)
        if need_local or need_shared or need_peer:
            robot_id = self.identity.robot.robot_id
            self._world.copy_qpos_into(self._ik_data.qpos)
            prev_local_arr = self._ee_pos()
            prev_world: list[float] = [
                float(v) for v in self._station.local_to_world_pos(prev_local_arr)
            ]
            prev_local: list[float] = [float(v) for v in prev_local_arr]
            for i in range(1, steps + 1):
                self.check_cancelled()
                for adr, val in zip(
                    self._qpos_adrs,
                    q_start + (i / steps) * (q_target - q_start),
                    strict=True,
                ):
                    self._ik_data.qpos[adr] = float(val)
                mujoco.mj_forward(self._model, self._ik_data)
                pt_world: list[float] = [float(v) for v in self._ik_data.site_xpos[self._site_id]]
                if need_shared:
                    self._world.zones.check_world_segment(robot_id, prev_world, pt_world)
                if self.check_segment is not None:
                    pt_local: list[float] = [
                        float(v) for v in self._station.world_to_local_pos(pt_world)
                    ]
                    self.check_segment(prev_local, pt_local)
                    prev_local = pt_local
                self._check_ik_links_against_zones()
                prev_world = pt_world

    def move_to_pose(
        self,
        x: float,
        y: float,
        z: float,
        speed_scale: float = 0.3,
        yaw_rad: float | None = None,
    ) -> dict[str, Any]:
        self._loss_at_start = self._world.last_loss
        self._estopped = False
        with self._world.lock:
            q_start = np.array([self._data.qpos[a] for a in self._qpos_adrs], dtype=np.float64)
        target = np.array([x, y, z], dtype=np.float64)
        q_target = self._solve_ik(target, yaw_rad=yaw_rad)
        dist = float(np.linalg.norm(q_target - q_start))
        steps = self._joint_steps(dist, speed_scale, minimum=0.3, steps=40)

        self._preflight(q_start, q_target, steps)

        for i in range(1, steps + 1):
            self.check_cancelled()
            if self._estopped:
                break
            alpha = i / steps
            self._apply_gravity_ff(q_start + alpha * (q_target - q_start))
            self._step(1)
            self._update_zone_occupancy()

        if not self._estopped:
            self._apply_gravity_ff(q_target)
            self._step(self._duration_steps(0.16))
            self._update_zone_occupancy()

        ee_local = self._ee_pos()
        pos = [round(float(v), 4) for v in ee_local]
        error = float(np.linalg.norm(ee_local - target))
        if self._estopped or not error < 0.03:
            raise PluginError("Motion incomplete", error_m=error, reached_pos_m=pos)
        grasp = self._grasp_state()
        out: dict[str, Any] = {
            "grasp_state": grasp,
            "reached_pos_m": pos,
            "gripper_yaw_rad": round(self._gripper_yaw_rad(), 4),
            "frame": "base_link",
            "estopped": self._estopped,
        }
        if grasp.get("stability") == "tip_only":
            out["execution_feedback"] = make_feedback(
                code="grasp.tip_only",
                severity="warning",
                requires_reassessment=True,
                message="Only fingertip contact detected; grasp may slip during transport.",
            )
        return out

    def set_gripper(self, state: str, force_limit: float = 20.0) -> dict[str, Any]:
        if state not in ("open", "close"):
            raise PluginError(f"invalid gripper state: {state!r}", state=state)
        self.check_cancelled()
        self._loss_at_start = self._world.last_loss
        self._estopped = False
        f = float(force_limit)
        with self._world.lock:
            if state == "open":
                self._expected = None
                self._miss_since = None
        self._world.write_forcerange(self._gripper_act_id, -f, f)
        self._world.write_ctrl(
            [self._gripper_act_id],
            [_GRIPPER_OPEN if state == "open" else _GRIPPER_CLOSE],
        )
        contacts = []
        self._step(self._duration_steps(0.30) - (3 if state == "close" else 0))
        if state == "close":
            for _ in range(3):
                self._step()
                with self._world.lock:
                    contacts.append(self._detect_held_object())
        with self._world.lock:
            grasp = self._grasp_state()
            if state == "close":
                self._expected = grasp["object_id"]
                self._initial_contact = {
                    side: sum(limits) / 2 for side, limits in grasp.get("pad_x_range_m", {}).items()
                }
                grasp = self._grasp_state()
                self._miss_since = None
        out: dict[str, Any] = {"state": state, "force_limit_n": f, "grasp_state": grasp}
        if state == "close":
            out["sustained_contact"] = bool(
                grasp["object_id"] and contacts == [grasp["object_id"]] * 3
            )
        if grasp.get("stability") == "tip_only":
            out["execution_feedback"] = make_feedback(
                code="grasp.tip_only",
                severity="warning",
                requires_reassessment=True,
                message="Only fingertip contact detected; grasp may slip during transport.",
            )
        return out

    def estop(self) -> None:
        self._estopped = True
        with self._world.lock:
            ctrl_ids = [*self._arm_act_ids, self._gripper_act_id]
            ctrl_vals = [float(self._data.qpos[adr]) for adr in self._qpos_adrs]
            ctrl_vals.append(float(self._data.qpos[self._left_finger_qadr]))
            self._world.write_ctrl(ctrl_ids, ctrl_vals)
        self._update_zone_occupancy()

    def idle_for_review(self) -> bool:
        """Only a dedicated simulator with stationary joints and empty fingers."""
        if not self._owns_world or not self._world.lock.acquire(blocking=False):
            return False
        try:
            return (
                not self._estopped
                and not self._world._closed
                and bool(np.all(np.abs(self._data.qvel) < 0.001))
                and self._grasp_state()["contact"] == "none"
            )
        finally:
            self._world.lock.release()

    def get_body_state(self) -> dict[str, Any]:
        with self._world.lock:
            tick = self._world.tick
            tool_rotation = self._station.world_to_local_mat(
                self._data.site_xmat[self._site_id].reshape(3, 3)
            ).tolist()
            ee = [round(float(v), 4) for v in self._ee_pos()]
            grasp = self._grasp_state()
            bounds = self._gripper_bounds()
            yaw = round(self._gripper_yaw_rad(), 4)
            qpos = [round(float(self._data.qpos[a]), 4) for a in self._qpos_adrs]
            qvel = [round(float(self._data.qvel[a]), 4) for a in self._dof_adrs]
            lf = float(self._data.qpos[self._left_finger_qadr])
        opening_m = round(max(0.0, 2.0 * (lf - 0.0125)), 4)
        return {
            "embodiment_id": self.embodiment_id,
            **self.identity.current.model_dump(),
            "mount_pose": self.identity.robot.mount_pose.model_dump(mode="json"),
            "tick": tick,
            "end_effector": {
                "position_m": ee,
                "gripper_yaw_rad": yaw,
                "rotation_base_tool": tool_rotation,
                "frame": "base_link",
            },
            "joints": {
                "names": list(_ARM_JOINTS),
                "position_rad": qpos,
                "velocity_rad_s": qvel,
            },
            "gripper": {
                "opening_m": opening_m,
                "holding_object": grasp["object_id"],
                "grasp_state": grasp,
                "collision_bounds_pinch": bounds,
            },
            "cameras": list(
                self.camera_access.allowed if self.camera_access else self._authorized_cameras
            ),
            "motion": {"estopped": self._estopped},
        }

    def _orientation_error_rad(self, yaw_world: float | None) -> float:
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
                np.array([math.cos(yaw_world), math.sin(yaw_world), 0.0], dtype=np.float64),
            )
            if yaw_world is not None
            else 0.0
        )
        return round(max(tilt_err, yaw_err), 4)

    def check_reachability(
        self,
        x: float,
        y: float,
        z: float,
        yaw_rad: float | None = None,
        *,
        speed_scale: float = 0.3,
    ) -> dict[str, Any]:
        target_local = np.array([x, y, z], dtype=np.float64)
        yaw_world = self._station.local_to_world_yaw(yaw_rad) if yaw_rad is not None else None
        try:
            with self._world.lock:
                start = np.array([self._data.qpos[a] for a in self._qpos_adrs])
            goal = self._solve_ik(target_local, yaw_rad=yaw_rad)
            steps = self._joint_steps(
                float(np.linalg.norm(goal - start)), speed_scale, minimum=0.3, steps=40
            )
            self._preflight(start, goal, steps)
            mujoco.mj_forward(self._model, self._ik_data)
            reached = self._station.world_to_local_pos(self._ik_data.site_xpos[self._site_id])
            err = round(float(np.linalg.norm(reached - target_local)), 4)
            ori_err = self._orientation_error_rad(yaw_world)
            return {
                "reachable": True,
                "nominal_duration_s": (steps + self._duration_steps(0.16))
                * float(self._model.opt.timestep),
                "target_pos_m": [round(x, 4), round(y, 4), round(z, 4)],
                "yaw_rad": round(yaw_rad, 4) if yaw_rad is not None else None,
                "estimated_error_m": err,
                "orientation_error_rad": ori_err,
                "failure_kind": None,
                "reason": "IK converged within tolerance",
            }
        except PluginError:
            self.check_cancelled()
            mujoco.mj_forward(self._model, self._ik_data)
            reached = self._station.world_to_local_pos(self._ik_data.site_xpos[self._site_id])
            err = round(float(np.linalg.norm(reached - target_local)), 4)
            ori_err = self._orientation_error_rad(yaw_world)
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

    def _pose_arguments(self, args: dict[str, Any]) -> dict[str, float]:
        pose = super()._pose_arguments(args)
        if args.get("yaw_rad") is not None:
            pose["yaw_rad"] = float(args["yaw_rad"])
        return pose

    def close(self) -> None:
        self._world.unregister_grasp_monitor(self._robot_root_id)
        if self._owns_world:
            self._world.close()
