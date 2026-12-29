"""Shared MuJoCo backend base class (rendering, stepping, contact & viewer lifecycle)."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import mujoco
import numpy as np

from somi.contracts.driver import RobotBackend
from somi.core.errors import PluginError
from somi.core.identity import IdentityScope
from somi.plugins.simulators.mujoco.world import SharedMuJoCoWorld


class MuJoCoBaseBackend(RobotBackend):
    """Common MuJoCo simulation primitives shared across robot embodiments."""

    def __init__(
        self,
        scene_path: Path,
        *,
        gui: bool = False,
        realtime: bool = False,
    ) -> None:
        self.identity = IdentityScope()
        self._model = mujoco.MjModel.from_xml_path(str(scene_path))
        self._world = SharedMuJoCoWorld(self._model, world_id="standalone")
        self._data = self._world.data
        self._realtime = realtime or gui
        self._estopped = False
        self._viewer: Any = None
        self._site_id = mujoco.mj_name2id(self._model, mujoco.mjtObj.mjOBJ_SITE, "ee_site")

    def view_source(self) -> SharedMuJoCoWorld:
        return self._world

    def _launch_viewer_if_requested(self, gui: bool) -> None:
        if gui:
            from somi.plugins.simulators.mujoco.viewer_support import launch_passive_viewer

            self._viewer = launch_passive_viewer(self._model, self._data)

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

    def _step(self, n: int = 1) -> None:
        dt = float(self._model.opt.timestep)
        for _ in range(n):
            self.check_cancelled()
            self._world.step()
            if self._viewer is not None and self._viewer.is_running():
                self._viewer.sync()
            if self._realtime:
                time.sleep(dt)

    def render_rgbd(
        self, camera: str = "top_cam", width: int = 320, height: int = 240
    ) -> dict[str, Any]:
        """Render an RGB image, depth map (m) and camera intrinsics/extrinsics."""
        if self.camera_access is not None:
            self.camera_access.require(camera)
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
            "camera": camera,
            "rgb": rgb,
            "depth": depth,
            "width": width,
            "height": height,
            "fovy_deg": float(self._model.cam_fovy[cam_id]),
            "cam_pos": np.array(self._data.cam_xpos[cam_id], dtype=np.float64),
            "cam_mat": np.array(self._data.cam_xmat[cam_id], dtype=np.float64).reshape(3, 3),
        }

    def _is_graspable_body(self, body_id: int, robot_root_id: int) -> bool:
        """Return True only for movable objects outside the robot's own kinematic tree."""
        if body_id <= 0:
            return False
        root_id = int(self._model.body_rootid[body_id])
        if root_id == robot_root_id:
            return False
        return int(self._model.body_dofnum[root_id]) > 0

    def _detect_held_object(self) -> str | None:
        """Return movable object body name if both parallel fingers are in contact with it."""
        left_gid = mujoco.mj_name2id(self._model, mujoco.mjtObj.mjOBJ_GEOM, "left_finger_geom")
        right_gid = mujoco.mj_name2id(self._model, mujoco.mjtObj.mjOBJ_GEOM, "right_finger_geom")
        if left_gid < 0 or right_gid < 0:
            return None
        robot_root_id = int(self._model.body_rootid[int(self._model.geom_bodyid[left_gid])])
        left_hits: set[str] = set()
        right_hits: set[str] = set()
        for i in range(int(self._data.ncon)):
            con = self._data.contact[i]
            g1, g2 = int(con.geom1), int(con.geom2)
            if g1 == left_gid or g2 == left_gid:
                other = g2 if g1 == left_gid else g1
                other_bid = int(self._model.geom_bodyid[other])
                if self._is_graspable_body(other_bid, robot_root_id):
                    bname = mujoco.mj_id2name(self._model, mujoco.mjtObj.mjOBJ_BODY, other_bid)
                    if bname:
                        left_hits.add(bname)
            if g1 == right_gid or g2 == right_gid:
                other = g2 if g1 == right_gid else g1
                other_bid = int(self._model.geom_bodyid[other])
                if self._is_graspable_body(other_bid, robot_root_id):
                    bname = mujoco.mj_id2name(self._model, mujoco.mjtObj.mjOBJ_BODY, other_bid)
                    if bname:
                        right_hits.add(bname)
        held = left_hits & right_hits
        return sorted(held)[0] if held else None

    def stop_motion(self) -> dict[str, Any]:
        self.estop()
        return {"estopped": True, "pos_m": [round(float(v), 4) for v in self._ee_pos()]}

    def state(self) -> dict[str, Any]:
        return {
            "embodiment_id": self.embodiment_id,
            **self.identity.current.model_dump(),
            "mount_pose": self.identity.robot.mount_pose.model_dump(mode="json"),
            "ee_pos_m": [round(float(v), 4) for v in self._ee_pos()],
            "frame": "base_link",
            "estopped": self._estopped,
        }

    def close(self) -> None:
        self._world.close()
        if self._viewer is not None:
            if self._viewer.is_running():
                self._viewer.close()
                time.sleep(0.1)
            self._viewer = None
