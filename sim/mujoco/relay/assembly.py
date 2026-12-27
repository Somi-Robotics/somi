"""Calibrated fixture assembly and transport. No reset between stages."""

import math
from contextlib import ExitStack
from pathlib import Path
from tempfile import TemporaryDirectory

import mujoco
import numpy as np
from assemble import load
from delivery import deliver
from guidance import guided_trip

from somi.core.identity import MountPose
from somi.core.runtime import SomiRuntime
from somi.core.station import StationPose
from somi.plugins.mujoco.vx300s import MuJoCoVX300SBackend
from somi.plugins.mujoco.world import SharedMuJoCoWorld


def rim(world):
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


def attach(world, space, stack, sign):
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


def transfer(world, arm, peg, target):
    rt, station = arm

    def move(x, y, z):
        xx, yy, zz = station.world_to_local_pos([x, y, z + 0.68])
        args = dict(
            x=float(xx),
            y=float(yy),
            z=round(float(zz), 6),
            yaw_rad=station.world_to_local_yaw(0 if peg else math.pi),
            speed_scale=0.5,
        )
        rt.arbiter.dispatch("move_to_pose", args)
        world.step(400)

    def grip(state):
        res = rt.arbiter.dispatch("set_gripper", dict(state=state, force_limit=25))
        if state == "close" and (
            not res["sustained_contact"]
            or res["grasp_state"]["object_id"] != ("peg" if peg else "cup")
        ):
            raise RuntimeError("failed bilateral grip")
        world.step(200)

    y = -0.38 if peg else 0.38
    move(0.18, y, 0.185)
    move(0.18, y, 0.097 if peg else 0.05)
    grip("close")
    move(0.18, y, 0.21)
    move(0, 0, 0.21)
    if peg:
        move(*target, 0.188)
        move(*target, 0.17)
    else:
        move(0, 0, 0.058)
    grip("open")
    move(0, 0, 0.21)
    move(0.18, y, 0.24)


def check(data):
    cup, peg = data.body("cup"), data.body("peg")
    error = np.linalg.norm(cup.xpos[:2] - peg.xpos[:2])
    gap = peg.xpos[2] - cup.xpos[2] - 0.065
    print("Offset and bottom gap (mm)", error * 1000, gap * 1000, flush=True)
    if error > 0.002 or abs(gap) > 0.001 or min(cup.xmat[8], peg.xmat[8]) < 0.995:
        raise RuntimeError("assembly not seated")


def run(gui=False, *, space=None, hold_seconds=None):
    with ExitStack() as stack:
        space = space or Path(stack.enter_context(TemporaryDirectory()))
        model, data = load()
        world = SharedMuJoCoWorld(model, world_id="relay", gui=gui)
        stack.callback(world.close)
        world.data.qpos[:] = data.qpos
        world.data.ctrl[:] = data.ctrl
        world.forward()
        left, right = [attach(world, space, stack, sign) for sign in (1, -1)]
        task = left[0].identity.new_run().task_id
        for rt, _ in (left, right):
            ids = stack.enter_context(rt.identity.run(task_id=task))
            stack.enter_context(rt.arbiter.task_context(task, ids.run_id))
        transfer(world, left, False, None)
        target = rim(world)
        transfer(world, right, True, target)
        check(world.data)
        guided_trip(world=world)
        check(world.data)
        deliver(world)
        check(world.data)
        if gui:
            world.hold_viewer(hold_seconds)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--gui", action="store_true")
    from somi.plugins.mujoco.viewer_support import maybe_reexec_under_mjpython

    gui = parser.parse_args().gui
    maybe_reexec_under_mjpython(gui=gui, script_path=Path(__file__))
    run(gui)
