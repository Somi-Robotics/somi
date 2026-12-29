"""A single GL owner renders the latest requested snapshots outside the physics lock."""

from __future__ import annotations

import math
import struct
import threading
import time
import zlib
from collections.abc import Callable
from typing import Any

import mujoco
import numpy as np
from numpy.typing import NDArray

from somi.plugins.simulators.mujoco.timeline import Timeline
from somi.plugins.simulators.mujoco.world import SharedMuJoCoWorld


def png(rgb: NDArray[np.uint8]) -> bytes:
    def chunk(key: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + key + data + struct.pack(">I", zlib.crc32(key + data))

    h, w = rgb.shape[:2]
    lines = np.zeros((h, 1 + 3 * w), dtype=np.uint8)
    lines[:, 1:] = rgb.reshape(h, -1)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">2I5B", w, h, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(lines.tobytes(), 1))
        + chunk(b"IEND", b"")
    )


View = tuple[float, ...]


def orbit(values: object) -> View:
    if not isinstance(values, list) or len(values) != 6:
        raise ValueError
    for x, (lo, hi) in zip(
        values, [(-360, 360), (-89, 89), (0.1, 8), (-3, 3), (-3, 3), (-3, 3)], strict=True
    ):
        if type(x) not in (int, float) or not lo <= x <= hi or not math.isfinite(x):
            raise ValueError
    return tuple(values)


class Frames:
    def __init__(self, world: SharedMuJoCoWorld, sample: Callable[[], dict[str, Any]]):
        self.world = world
        self.sample = sample
        self.cameras = {world.model.camera(i).name for i in range(world.model.ncam)} | {"overview"}
        self.cameras.discard("")
        self.dt = float(world.model.opt.timestep)
        with world.lock:
            if world.timeline is not None:
                raise ValueError("World already has a recorder")
            self.history = Timeline(max(1, round(0.05 / self.dt)), sample)
            self.history.capture(world.tick, world.data)
            world.timeline = self.history
        self.lock = threading.Lock()
        self.requested: dict[tuple[str, View, int | None], float] = {}
        self.images: dict[tuple[str, View, int | None], tuple[int, bytes]] = {}
        self.stop = threading.Event()
        self.failed = False
        self.worker = threading.Thread(target=self.render, daemon=True)

    def start(self) -> None:
        self.worker.start()

    def close(self) -> None:
        self.stop.set()
        if self.worker.is_alive():
            self.worker.join()
        with self.world.lock:
            if self.world.timeline is self.history:
                self.world.timeline = None

    def seek(self, tick: object) -> Any:
        with self.world.lock:
            return self.history.get(tick)

    def snapshot(self) -> dict[str, Any]:
        with self.world.lock:
            frames = self.history.frames
            return dict(
                timeline=dict(
                    first=next(iter(frames)),
                    last=next(reversed(frames)),
                    stride=self.history.stride,
                    dt=self.dt,
                ),
                tick=self.world.tick,
                sim_time=float(self.world.data.time),
                robots=self.sample(),
            )

    def get(
        self, name: str, view: object = None, at: int | None = None
    ) -> tuple[int, bytes] | None:
        if name not in self.cameras:
            raise ValueError("Unknown camera")
        if at is not None:
            with self.world.lock:
                if not self.world.timeline:
                    raise ValueError
                self.world.timeline.get(at)
        key = (name, orbit(view) if name == "overview" and view is not None else (), at)
        with self.lock:
            if key not in self.requested and len(self.requested) >= 24:
                oldest = min(self.requested, key=self.requested.__getitem__)
                del self.requested[oldest]
                self.images.pop(oldest, None)
            self.requested[key] = time.monotonic()
            return self.images.get(key)

    def render(self) -> None:
        w = self.world
        try:
            data = mujoco.MjData(w.model)
            limits = w.model.vis.global_
            width = min(768, limits.offwidth, limits.offheight * 16 // 9)
            with mujoco.Renderer(w.model, height=width * 9 // 16, width=width) as renderer:
                while not self.stop.wait(0.035):
                    with self.lock:
                        # A request consumes one snapshot. Old orbit positions do
                        # not keep rendering once the pointer has moved on.
                        names = {
                            n: self.images[n][0] if n in self.images else -1
                            for n, t in self.requested.items()
                            if t > 0
                        }
                        for n in names:
                            self.requested[n] = 0
                    if not names:
                        continue
                    for key in names:
                        name, view, at = key
                        with w.lock:
                            tick = w.tick if at is None else at
                            if names[key] == tick:
                                continue
                            if at is None:
                                data.qpos[:] = w.data.qpos
                                data.qvel[:] = w.data.qvel
                                data.time = w.data.time
                            elif w.timeline and at in w.timeline.frames:
                                w.timeline.frames[at].project(data)
                            else:
                                continue
                        mujoco.mj_forward(w.model, data)
                        if self.stop.is_set():
                            return
                        if name == "overview" and not view:
                            cam = mujoco.MjvCamera()
                            mujoco.mjv_defaultFreeCamera(w.model, cam)
                            renderer.update_scene(data, camera=cam)
                        elif view:
                            cam = mujoco.MjvCamera()
                            mujoco.mjv_defaultCamera(cam)
                            cam.azimuth, cam.elevation, cam.distance = view[:3]
                            cam.lookat[:] = view[3:]
                            renderer.update_scene(data, camera=cam)
                        else:
                            renderer.update_scene(data, camera=name)
                        frame = png(renderer.render())
                        with self.lock:
                            if key in self.requested:
                                self.images[key] = (tick, frame)
        except Exception:
            self.failed = True
