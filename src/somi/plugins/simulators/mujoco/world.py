"""Thread-safe shared MuJoCo physics world and synchronized rendering."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from threading import Condition, RLock
from typing import Any

import mujoco
import numpy as np

from somi.common.station import FloatArray, StationPose
from somi.core.errors import PluginError
from somi.core.events.timeline import CLOCK_DOMAIN
from somi.plugins.simulators.mujoco.timeline import Timeline
from somi.safety.guard.shared_zone import SharedZoneCoordinator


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
        self.timeline: Timeline | None = None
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

    def open_view(self, sample: Callable[[], dict[str, Any]]) -> Any:
        from somi.plugins.simulators.mujoco.render import Frames

        return Frames(self, sample)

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
            from somi.plugins.simulators.mujoco.viewer_support import launch_passive_viewer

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
                        if self.timeline is not None:
                            self.timeline.capture(self._tick, self.data)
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
            tick = self._tick
            sampled_ns = time.monotonic_ns()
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
            "tick": tick,
            "sampled_ns": sampled_ns,
            "domain": CLOCK_DOMAIN,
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
