"""Calibrated fixture assembly and transport. No reset between stages."""

from __future__ import annotations

import math
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any

from somi.contracts.brain import BrainConfig
from somi.core.runtime.session import SomiSession

if TYPE_CHECKING:
    from somi.plugins.scenes.relay.relay_control import Cell

import mujoco
import numpy as np

from somi.common.station import StationPose
from somi.core.identity import MountPose
from somi.core.runtime.assembly import SomiRuntime
from somi.plugins.drivers.mujoco_vx300s.driver import MuJoCoVX300SBackend
from somi.plugins.scenes.relay.assemble import load
from somi.plugins.simulators.mujoco.world import SharedMuJoCoWorld


def rim(world: SharedMuJoCoWorld) -> Any:
    """Loading station camera, assuming an upright rim on the known support plane."""
    camera = "arm_left__load"
    with mujoco.Renderer(world.model, 720, 1280) as renderer:
        renderer.update_scene(world.data, camera=camera)
        r, g, b = renderer.render().astype(np.int16).transpose(2, 0, 1)
    v, u = np.where((r > g + 90) & (r > b + 90) & (g < 90))
    if len(u) < 12:
        raise RuntimeError("insufficient rim evidence")
    cam = world.data.camera(camera)
    rays = (
        np.column_stack((u + 0.5 - 640, 360 - v - 0.5, np.full(len(u), -360)))
        @ cam.xmat.reshape(3, 3).T
    )
    xy = cam.xpos[:2] + rays[:, :2] * ((0.765 - cam.xpos[2]) / rays[:, 2, None])
    xy = xy[np.linalg.norm(xy, axis=1) < 0.1]
    if len(xy) < 12 or min(np.ptp(xy, axis=0)) < 0.032:
        raise RuntimeError("rim partially occluded")
    center = (xy.min(axis=0) + xy.max(axis=0)) / 2
    if np.max(abs(np.linalg.norm(xy - center, axis=1) - 0.019)) > 0.004:
        raise RuntimeError("unreliable rim fit")
    print("Observed rim mm", center * 1000, flush=True)
    return np.round(center, 3)


def attach(
    world: SharedMuJoCoWorld, space: Path, stack: ExitStack, sign: int
) -> tuple[SomiRuntime, StationPose]:
    name = "arm_left" if sign == 1 else "arm_right"
    yaw = -sign * 0.85 - math.pi / 2
    station = StationPose((-0.18 * math.sin(yaw), sign * 0.53 + 0.18 * math.cos(yaw), 0.68), yaw)
    backend = MuJoCoVX300SBackend(shared_world=world, prefix=name + "__", station_pose=station)
    rt = SomiRuntime.build(
        space_dir=space / name,
        body="vx300s",
        vision=False,
        brain_mode="disabled",
        robot_id=name,
        world_id="relay",
        backend_override=backend,
        mount_pose=MountPose(xyz_m=station.origin_xyz, rpy_rad=(0.0, 0.0, yaw)),
    )
    stack.callback(rt.close)
    return rt, station


def check(data: Any) -> None:
    cup, peg = data.body("cup"), data.body("peg")
    error = np.linalg.norm(cup.xpos[:2] - peg.xpos[:2])
    gap = peg.xpos[2] - cup.xpos[2] - 0.065
    print("Offset and bottom gap (mm)", error * 1000, gap * 1000, flush=True)
    if error > 0.002 or abs(gap) > 0.001 or min(cup.xmat[8], peg.xmat[8]) < 0.995:
        raise RuntimeError("assembly not seated")


def build(
    space: Path,
    gui: bool = False,
    config: BrainConfig | None = None,
    client: Any = None,
    *,
    realtime: bool = False,
) -> tuple[SomiSession, Cell]:
    from somi.plugins.scenes.relay.relay_control import Cell

    with ExitStack() as stack:
        model, data = load()
        world = SharedMuJoCoWorld(model, world_id="relay", gui=gui, realtime=realtime)
        stack.callback(world.close)
        world.data.qpos[:] = data.qpos
        world.data.ctrl[:] = data.ctrl
        world.forward()
        arms = [attach(world, space, stack, sign) for sign in (1, -1)]
        cell = Cell(world, space, arms, stack, rim, check)
        session = cell.session(config, client, lambda: cell.resources.close())
        # Transfer lifetime to the session, including every bus node.
        cell.resources = stack.pop_all()
        return session, cell


def run(
    gui: bool = False,
    *,
    space: Path | None = None,
    hold_seconds: float | None = None,
    config: BrainConfig | None = None,
    task: str | None = None,
    client: Any = None,
) -> None:
    from somi.plugins.scenes.relay.relay_control import run_task

    with ExitStack() as stack:
        space = space or Path(stack.enter_context(TemporaryDirectory()))
        session, cell = build(space, gui, config, client)
        stack.callback(session.close)
        try:
            return run_task(session, cell, task)
        finally:
            if gui:
                cell.world.hold_viewer(hold_seconds)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gui", action="store_true")
    from somi.plugins.simulators.mujoco.viewer_support import maybe_reexec_under_mjpython

    gui = parser.parse_args().gui
    maybe_reexec_under_mjpython(gui=gui, script_path=Path(__file__))
    run(gui)
