"""Simulated bilateral G1 transfer. Use IK scratch data and physical finger contacts."""

from __future__ import annotations

import math
from collections.abc import Iterator
from typing import Any

import mujoco as mj
import numpy as np

from somi.plugins.scenes.relay.road import BASE, END


def solve(m: Any, d: Any, x: float, z: float, gap: float, waist: float = 0.42) -> None:
    d.qpos[2] = waist
    for side, sign, offset in [("left", 1, 3), ("right", -1, 17)]:
        d.qpos[offset + 8] = sign * (-0.7)
        inds = slice(offset, offset + 7)
        a = -sign * 0.42
        rot = np.array(
            [[-math.cos(a), math.sin(a), 0], [-math.sin(a), -math.cos(a), 0], [0, 0, 1.0]]
        )
        q = 0.45
        rot = rot @ np.array(
            [[math.cos(q), 0, math.sin(q)], [0, 1, 0], [-math.sin(q), 0, math.cos(q)]]
        )
        roll = math.atan(math.tan(a) * math.sin(q))
        rot = rot @ np.array(
            [[1, 0, 0], [0, math.cos(roll), -math.sin(roll)], [0, math.sin(roll), math.cos(roll)]]
        )
        goal = np.array([BASE - x, END[1] - sign * gap, z])
        link = m.body(side + "_hand_middle_1_link").id
        for _ in range(100):
            mj.mj_kinematics(m, d)
            mj.mj_comPos(m, d)
            orientation = d.xmat[link].reshape(3, 3)
            p = d.xpos[link] + orientation[:, 0] * 0.035 + orientation[:, 2] * 0.0285
            v = goal - p
            omega = np.cross(orientation.T, rot.T).sum(0) / 2
            if np.linalg.norm(v) < 0.0001 and np.linalg.norm(omega) < 0.001:
                break
            jacobian = np.zeros((6, m.nv))
            mj.mj_jac(m, d, jacobian[:3], jacobian[3:], p, link)
            arm_jac = jacobian[:, inds].copy()
            arm_jac[3:] *= 0.15
            delta = arm_jac.T @ np.linalg.solve(
                arm_jac @ arm_jac.T + 0.0001 * np.eye(6), np.r_[v, 0.15 * omega]
            )
            d.qpos[inds] = np.clip(d.qpos[inds] + np.clip(delta, -0.22, 0.22), *m.jnt_range[inds].T)
        if np.linalg.norm(v) > 0.001:
            raise RuntimeError(v)


def motions(world: Any) -> Iterator[str]:
    """Yield control at physically stable boundaries between operator requests."""
    m, d = world.model, world.data
    if abs(m.opt.timestep - 0.0005) > 1e-9:
        raise ValueError("Unexpected Relay clock")
    ids = np.array([m.actuator(m.joint(i).name).id for i in range(31)])
    for i in range(31):
        if m.actuator(ids[i]).trnid[0] != i or m.jnt_qposadr[i] != i or m.jnt_dofadr[i] != i:
            raise ValueError("Unexpected G1 actuator layout")
    scratch = mj.MjData(m)
    scratch.qpos[0] = math.pi / 2
    world.step(1000)
    dest = d.ctrl[ids].copy()

    def go(goal: Any, n: int = 40) -> None:
        nonlocal dest
        start = dest
        for i in range(1, n + 1):
            q = start + (goal - start) * (i / n)
            d.ctrl[ids] = q + d.qfrc_bias[:31] / m.actuator_gainprm[ids, 0]
            world.step()
        dest = goal

    def verify_grip() -> None:
        names: set[str] = set()
        for contact in d.contact:
            ids = [m.body(m.geom_bodyid[g]).name for g in contact.geom]
            if "cup" in ids:
                names.update(name.split("_")[0] for name in ids if "_hand_" in name)
        if names != {"left", "right"}:
            raise RuntimeError("Bilateral grasp not confirmed")

    solve(m, scratch, 0.53, 0.81, 0.105)
    go(scratch.qpos[:31].copy(), 2200)

    start = np.array([0.53, 0.81, 0.105, math.pi / 2])

    def move(goal: Any, duration: float) -> None:
        nonlocal start
        steps = round(duration / 0.02)
        for i in range(1, steps + 1):
            t = i / steps
            x, z, g, a = start + (np.array(goal) - start) * t * t * (3 - 2 * t)
            solve(m, scratch, x, z, g)
            q = scratch.qpos[:31].copy()
            q[0] = a
            go(q)
        start = np.array(goal)
        go(dest, 350)

    move([0.53, 0.723, 0.08, math.pi / 2], 0.6)
    move([0.53, 0.723, 0.023, math.pi / 2], 0.6)
    verify_grip()
    move([0.53, 0.9, 0.023, math.pi / 2], 1.2)
    verify_grip()
    yield "lifted"
    move([0.5, 0.9, 0.023, -math.pi / 2], 4.0)
    verify_grip()
    yield "turned"
    move([0.477, 0.9, 0.023, -math.pi / 2], 0.8)
    move([0.477, 0.839, 0.023, -math.pi / 2], 0.8)
    move([0.477, 0.839, 0.085, -math.pi / 2], 0.6)

    # Withdraw both hands, then require continuous support through the final half second.
    move([0.477, 0.91, 0.105, -math.pi / 2], 0.8)
    for _ in range(50):
        world.step(20)
        if any("_hand_" in m.body(m.geom_bodyid[g]).name for c in d.contact for g in c.geom):
            raise RuntimeError("Hands not clear")
        if not any(
            set(c.geom) == {m.geom("final_tray").id, m.body("cup").geomadr[0]} for c in d.contact
        ):
            raise RuntimeError("Unstable support on rear tray")

    yield "released"


def confirm_tray(m: Any, d: Any) -> None:
    with mj.Renderer(m, 360, 640) as renderer:
        renderer.update_scene(d, camera="head_rgbd")
        r, g, b = renderer.render().astype(np.int16).transpose(2, 0, 1)
    v, u = np.where((g > r + 45) & (b > r + 35) & (g > b + 5))
    print("Rear tray pixels", len(u), flush=True)
    if len(u) < 800:
        raise RuntimeError("Rear tray not visible")
    cam = d.camera("head_rgbd")
    f = 180 / math.tan(math.radians(float(m.camera("head_rgbd").fovy[0])) / 2)
    rays = (
        np.column_stack((u + 0.5 - 320, 180 - v - 0.5, np.full(len(u), -f)))
        @ cam.xmat.reshape(3, 3).T
    )
    xy = cam.xpos[:2] + rays[:, :2] * ((0.78 - cam.xpos[2]) / rays[:, 2, None])
    p = xy - [BASE + 0.477, END[1]]
    for dx, dy in ((0.05, 0.05), (-0.05, 0.05), (0.05, -0.05), (-0.05, -0.05)):
        if not np.any(np.linalg.norm(p - [dx, dy], axis=1) < 0.025):
            raise RuntimeError("Rear tray placement area unconfirmed")
