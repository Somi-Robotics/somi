"""Thread-safe shared MuJoCo physics world, station transforms, and zone mutex."""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from threading import Condition, RLock
from typing import Any

import mujoco
import numpy as np

from somi.core.errors import GuardRejectionError, PluginError

FloatArray = np.ndarray[Any, np.dtype[np.float64]]


def _wrap_angle(rad: float) -> float:
    return math.atan2(math.sin(rad), math.cos(rad))


def _rot_z(yaw_rad: float) -> FloatArray:
    c = math.cos(yaw_rad)
    s = math.sin(yaw_rad)
    return np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]], dtype=np.float64)


@dataclass(frozen=True)
class StationPose:
    """Rigid transform T_{world <- local} for a robot's local ``base_link`` station frame."""

    origin_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0)
    yaw_rad: float = 0.0

    def local_to_world_pos(self, pos_local: Sequence[float] | FloatArray) -> FloatArray:
        p = np.asarray(pos_local, dtype=np.float64)
        t = np.asarray(self.origin_xyz, dtype=np.float64)
        return np.asarray(_rot_z(self.yaw_rad) @ p + t, dtype=np.float64)

    def world_to_local_pos(self, pos_world: Sequence[float] | FloatArray) -> FloatArray:
        p = np.asarray(pos_world, dtype=np.float64)
        t = np.asarray(self.origin_xyz, dtype=np.float64)
        return np.asarray(_rot_z(-self.yaw_rad) @ (p - t), dtype=np.float64)

    def local_to_world_yaw(self, yaw_local: float) -> float:
        return _wrap_angle(yaw_local + self.yaw_rad)

    def world_to_local_yaw(self, yaw_world: float) -> float:
        return _wrap_angle(yaw_world - self.yaw_rad)

    def world_to_local_mat(self, mat_world_3x3: FloatArray) -> FloatArray:
        return np.asarray(_rot_z(-self.yaw_rad) @ np.asarray(mat_world_3x3, dtype=np.float64))


@dataclass(frozen=True)
class SharedZone:
    """Axis-aligned shared workspace region in MuJoCo world coordinates."""

    zone_id: str
    min_xyz: tuple[float, float, float]
    max_xyz: tuple[float, float, float]

    def contains(self, pt_world: Sequence[float]) -> bool:
        return (
            self.min_xyz[0] <= pt_world[0] <= self.max_xyz[0]
            and self.min_xyz[1] <= pt_world[1] <= self.max_xyz[1]
            and self.min_xyz[2] <= pt_world[2] <= self.max_xyz[2]
        )


class SharedZoneCoordinator:
    """Thread-safe mutual exclusion for shared handover regions."""

    def __init__(self) -> None:
        self._lock = RLock()
        self._zones: dict[str, SharedZone] = {}
        self._explicit_owners: dict[str, str | None] = {}
        self._auto_owners: dict[str, str | None] = {}

    def register(
        self,
        zone_id: str,
        min_xyz: tuple[float, float, float],
        max_xyz: tuple[float, float, float],
    ) -> SharedZone:
        zone = SharedZone(zone_id=zone_id, min_xyz=min_xyz, max_xyz=max_xyz)
        with self._lock:
            self._zones[zone_id] = zone
            self._explicit_owners.setdefault(zone_id, None)
            self._auto_owners.setdefault(zone_id, None)
        return zone

    def has_zones(self) -> bool:
        with self._lock:
            return bool(self._zones)

    def _effective_owner_locked(self, zone_id: str) -> str | None:
        return self._explicit_owners.get(zone_id) or self._auto_owners.get(zone_id)

    def owner(self, zone_id: str) -> str | None:
        with self._lock:
            return self._effective_owner_locked(zone_id)

    def acquire(self, zone_id: str, robot_id: str) -> None:
        """Explicitly reserve ``zone_id`` for ``robot_id`` until :meth:`release`."""
        with self._lock:
            if zone_id not in self._zones:
                raise PluginError(f"unknown shared zone: {zone_id!r}", zone_id=zone_id)
            cur = self._effective_owner_locked(zone_id)
            if cur is not None and cur != robot_id:
                raise GuardRejectionError(
                    f"Shared zone {zone_id!r} is occupied/reserved by {cur!r}",
                    rule="coordination.shared_zone_conflict",
                    zone_id=zone_id,
                    held_by=cur,
                )
            self._explicit_owners[zone_id] = robot_id

    def release(self, zone_id: str, robot_id: str) -> bool:
        """Release an explicit reservation held by ``robot_id``."""
        with self._lock:
            if self._explicit_owners.get(zone_id) == robot_id:
                self._explicit_owners[zone_id] = None
                return True
            return False

    def check_world_point(self, robot_id: str, pt_world: Sequence[float]) -> None:
        """Raise ``GuardRejectionError`` if ``pt_world`` enters a peer-owned zone."""
        with self._lock:
            for zone_id, zone in self._zones.items():
                cur = self._effective_owner_locked(zone_id)
                if cur is not None and cur != robot_id and zone.contains(pt_world):
                    raise GuardRejectionError(
                        f"Shared zone {zone_id!r} is occupied/reserved by {cur!r}",
                        rule="coordination.shared_zone_conflict",
                        zone_id=zone_id,
                        held_by=cur,
                    )

    def check_world_segment(
        self,
        robot_id: str,
        a_world: Sequence[float],
        b_world: Sequence[float],
        samples: int = 16,
    ) -> None:
        """Check sampled points along ``[a_world, b_world]`` against peer-owned zones."""
        with self._lock:
            if not self._zones:
                return
            for i in range(samples + 1):
                alpha = i / samples
                pt = (
                    a_world[0] + alpha * (b_world[0] - a_world[0]),
                    a_world[1] + alpha * (b_world[1] - a_world[1]),
                    a_world[2] + alpha * (b_world[2] - a_world[2]),
                )
                self.check_world_point(robot_id, pt)

    def auto_update_from_points(self, robot_id: str, pts_world: Sequence[Sequence[float]]) -> None:
        """Auto-claim unowned zones while occupied by ``robot_id``, release once exited."""
        with self._lock:
            for zone_id, zone in self._zones.items():
                inside = any(zone.contains(pt) for pt in pts_world)
                auto_owner = self._auto_owners.get(zone_id)
                exp_owner = self._explicit_owners.get(zone_id)
                if inside:
                    if auto_owner is None and (exp_owner is None or exp_owner == robot_id):
                        self._auto_owners[zone_id] = robot_id
                elif auto_owner == robot_id:
                    self._auto_owners[zone_id] = None


class SharedMuJoCoWorld:
    """Single-clock MuJoCo physics world shared by one or more robot backends."""

    def __init__(
        self,
        model: mujoco.MjModel,
        *,
        world_id: str = "shared_tabletop",
        gui: bool = False,
        realtime: bool = False,
    ) -> None:
        self.world_id = world_id
        self.model = model
        self.data = mujoco.MjData(model)
        self.lock = RLock()
        self._cond = Condition(self.lock)
        self._tick = 0
        self.tick_observer: Callable[[int], None] | None = None
        self._grasp_monitors: dict[int, Callable[[], str | None]] = {}
        self.last_loss: tuple[int, str, str] | None = None
        self._stepping = False
        self._closed = False
        self._realtime = realtime or gui
        self._viewer: Any = None
        self._last_sync = 0.0
        self._robot_roots: dict[int, str] = {}
        self.zones = SharedZoneCoordinator()
        self._launch_viewer_if_requested(gui)

    @classmethod
    def from_xml_string(
        cls,
        xml_str: str,
        *,
        world_id: str = "shared_tabletop",
        gui: bool = False,
        realtime: bool = False,
    ) -> SharedMuJoCoWorld:
        return cls(
            mujoco.MjModel.from_xml_string(xml_str),
            world_id=world_id,
            gui=gui,
            realtime=realtime,
        )

    @property
    def tick(self) -> int:
        with self.lock:
            return self._tick

    def _launch_viewer_if_requested(self, gui: bool) -> None:
        if gui:
            from somi.hal.viewer_support import launch_passive_viewer

            self._viewer = launch_passive_viewer(self.model, self.data)
            with self._viewer.lock():
                mujoco.mjv_defaultFreeCamera(self.model, self._viewer.cam)

    def forward(self) -> None:
        with self.lock:
            mujoco.mj_forward(self.model, self.data)

    def write_ctrl(self, act_ids: Sequence[int], values: Sequence[float]) -> None:
        with self.lock:
            for act_id, val in zip(act_ids, values, strict=True):
                self.data.ctrl[act_id] = float(val)

    def write_forcerange(self, act_id: int, low: float, high: float) -> None:
        with self.lock:
            self.model.actuator_forcerange[act_id] = [float(low), float(high)]

    def register_grasp_monitor(self, root: int, check: Callable[[], str | None]) -> None:
        with self.lock:
            self._grasp_monitors[root] = check

    def unregister_grasp_monitor(self, root: int) -> None:
        with self.lock:
            self._grasp_monitors.pop(root, None)

    def register_robot_root(self, root_body_id: int, label: str) -> None:
        with self.lock:
            self._robot_roots[int(root_body_id)] = label

    def has_peer_robots(self, self_root_id: int) -> bool:
        with self.lock:
            return any(rid != self_root_id for rid in self._robot_roots)

    def peer_robot_for_root(self, root_body_id: int, self_root_id: int) -> str | None:
        with self.lock:
            if root_body_id == self_root_id:
                return None
            return self._robot_roots.get(int(root_body_id))

    def hold_viewer(self, seconds: float | None = None) -> None:
        """Keep the passive GUI viewer alive until closed, Ctrl+C, or ``seconds`` elapses."""
        if seconds is not None and seconds <= 0:
            return
        with self.lock:
            viewer = self._viewer
        if viewer is None:
            return
        deadline = None if seconds is None else time.monotonic() + float(seconds)
        try:
            while viewer.is_running() and (deadline is None or time.monotonic() < deadline):
                with self.lock:
                    viewer.sync()
                time.sleep(0.03)
        except KeyboardInterrupt:
            return

    def copy_qpos_into(self, out_qpos: FloatArray) -> None:
        with self.lock:
            out_qpos[:] = self.data.qpos[:]

    def body_world_pos(self, name: str) -> list[float]:
        with self.lock:
            bid = mujoco.mj_name2id(self.model, mujoco.mjtObj.mjOBJ_BODY, name)
            if bid < 0:
                raise PluginError(f"unknown body: {name!r}", body=name)
            return [round(float(v), 4) for v in self.data.xpos[bid]]

    def step(self, n: int = 1, cancel_check: Callable[[], None] | None = None) -> None:
        """Advance ``n`` ticks on the single unified world clock.

        If multiple robot threads call :meth:`step` concurrently, strictly one leader
        executes ``mujoco.mj_step`` per tick while peer callers wait for the tick to
        complete (or abort immediately when ``cancel_check`` raises).
        """
        dt = float(self.model.opt.timestep)
        for _ in range(n):
            if cancel_check is not None:
                cancel_check()
            slept_leader = False
            with self._cond:
                if self._closed:
                    return
                target_tick = self._tick + 1
                if not self._stepping:
                    self._stepping = True
                    try:
                        mujoco.mj_step(self.model, self.data)
                        if self._viewer is not None and self._viewer.is_running():
                            now = time.monotonic()
                            if now - self._last_sync >= (1.0 / 60.0):
                                self._viewer.sync()
                                self._last_sync = now
                        self._tick += 1
                        if self.tick_observer is not None:
                            self.tick_observer(self._tick)
                        # The passive receiver can lose contact while the sender moves.
                        if self._tick % 5 == 0:
                            for root, check in self._grasp_monitors.items():
                                lost = check()
                                if lost is not None:
                                    self.last_loss = (self._tick, self._robot_roots[root], lost)
                    finally:
                        self._stepping = False
                        self._cond.notify_all()
                    slept_leader = self._realtime
                else:
                    while self._tick < target_tick and not self._closed:
                        self._cond.wait(timeout=0.05)
                        if cancel_check is not None:
                            cancel_check()
            if slept_leader:
                time.sleep(dt)

    def render_rgbd(
        self,
        camera_mj_name: str,
        *,
        logical_name: str,
        station: StationPose,
        width: int = 320,
        height: int = 240,
    ) -> dict[str, Any]:
        """Render RGB-D from ``camera_mj_name`` with extrinsics in ``station`` local frame."""
        with self.lock:
            cam_id = mujoco.mj_name2id(self.model, mujoco.mjtObj.mjOBJ_CAMERA, camera_mj_name)
            if cam_id < 0:
                raise PluginError(f"unknown camera: {camera_mj_name!r}", camera=logical_name)
            renderer = mujoco.Renderer(self.model, height=height, width=width)
            try:
                renderer.update_scene(self.data, camera=camera_mj_name)
                rgb = renderer.render().copy()
                renderer.enable_depth_rendering()
                renderer.update_scene(self.data, camera=camera_mj_name)
                depth = renderer.render().copy()
            finally:
                renderer.close()
            fovy_deg = float(self.model.cam_fovy[cam_id])
            cam_pos_w = np.array(self.data.cam_xpos[cam_id], dtype=np.float64)
            cam_mat_w = np.array(self.data.cam_xmat[cam_id], dtype=np.float64).reshape(3, 3)

        return {
            "camera": logical_name,
            "rgb": rgb,
            "depth": depth,
            "width": width,
            "height": height,
            "fovy_deg": fovy_deg,
            "cam_pos": station.world_to_local_pos(cam_pos_w),
            "cam_mat": station.world_to_local_mat(cam_mat_w),
        }

    def close(self) -> None:
        viewer: Any = None
        with self._cond:
            if self._closed:
                return
            self._closed = True
            self._grasp_monitors.clear()
            viewer = self._viewer
            self._viewer = None
            self._cond.notify_all()
        if viewer is not None and viewer.is_running():
            viewer.close()
            time.sleep(0.1)
