"""Operator-independent tray localization from onboard RGB and a calibrated tray plane."""

from __future__ import annotations

from typing import Any

import numpy as np


def observe(renderer: Any, model: Any, data: Any, camera: str) -> Any:
    renderer.update_scene(data, camera=camera)
    image = renderer.render().astype(np.int16)
    r, g, b = image.transpose(2, 0, 1)
    green = (g > r + 65) & (g > b + 65)
    v, u = np.where(((r > g + 50) & (b > g + 50)) | green)
    if len(u) < 16:
        return None
    # Pixels on the two painted tray edges, projected onto their shared plane.
    h, w = image.shape[:2]
    focal = h / 2 / np.tan(np.deg2rad(model.camera(camera).fovy[0] / 2))
    origin = data.camera(camera).xpos
    rotation = data.camera(camera).xmat.reshape(3, 3)
    rays = np.column_stack((u + 0.5 - w / 2, h / 2 - v - 0.5, np.full(len(u), -focal))) @ rotation.T
    labels = green[v, u][rays[:, 2] < -1]
    rays = rays[rays[:, 2] < -1]
    if len(rays) < 16:
        return None
    xy = origin[:2] + rays[:, :2] * ((0.682 - origin[2]) / rays[:, 2, None])
    # Two symmetric rails. Reject truncated or occluded views.
    centers = []
    for mask in (labels, ~labels):
        rail = xy[mask]
        if len(rail) < 8:
            return None
        lo, hi = np.percentile(rail, [1, 99], axis=0)
        if abs(np.linalg.norm(hi - lo) - 0.31) > 0.045:
            return None
        centers.append((lo + hi) / 2)
    if abs(np.linalg.norm(centers[0] - centers[1]) - 0.42) > 0.035:
        return None
    return (centers[0] + centers[1]) / 2


def guided_trip(
    *, blackout: bool = False, world: Any = None, observe_peer: Any = None
) -> list[str]:
    """Advance the nominal lane clock only while peers confirm tracking."""
    import mujoco

    from somi.plugins.scenes.relay.assemble import load
    from somi.plugins.scenes.relay.road import DURATION, END, command, pose

    model, data = load(travel=True) if world is None else (world.model, world.data)
    dt = model.opt.timestep
    clock = 0.0
    rate = 0.0
    consent = False
    halted = False
    observers = set()
    slip = 0.0
    stopped = 0
    outage = 7.0
    last_seen = -1.0
    with mujoco.Renderer(model, 360, 640) as renderer:
        for i in range(round((DURATION + 4) / dt)):
            elapsed = i * dt
            if i % round(0.2 / dt) == 0:
                consent = False
                if not (blackout and elapsed >= outage):
                    for camera in (
                        "head_rgbd",
                        "arm_left__dock",
                        "arm_right__load",
                        "arm_left__load",
                    ):
                        estimate = (
                            observe_peer(renderer, camera)
                            if observe_peer
                            else observe(renderer, model, data, camera)
                        )
                        if estimate is None:
                            continue
                        error = np.linalg.norm(estimate - pose(clock)[:2])
                        if error < 0.045:
                            observers.add(camera)
                            last_seen = elapsed
                            consent = True
                            break
                if not consent and elapsed - last_seen > 0.42 and elapsed > 0.4:
                    halted = True
                if not consent and not halted:
                    print("miss", round(elapsed, 2))
            # Bound braking acceleration by slewing the path speed over 0.6 s.
            permitted = consent and not halted and elapsed - last_seen < 0.25
            rate = max(0, min(1, rate + (1 if permitted else -1) * dt / 0.6))
            clock += rate * dt
            command(data, clock)
            if world is None:
                mujoco.mj_step(model, data)
            else:
                world.lane_time = clock
                world.step()
            # Evaluation only. Neither controller nor cameras receive these measurements.
            if i % 20 == 0:
                slip = max(
                    slip,
                    float(
                        np.linalg.norm(data.body("cup").xpos[:2] - data.body("cart_01").xpos[:2])
                    ),
                )
                if min(data.body(k).xmat[8] for k in ("peg", "cup")) < 0.995 or slip > 0.015:
                    raise RuntimeError("unstable cargo")
                if all(
                    abs(data.joint(j).qvel[0]) < 0.001 for j in ("cart_x", "cart_y", "cart_yaw")
                ):
                    stopped += 1
                else:
                    stopped = 0
    print(
        "views",
        sorted(observers),
        "halt",
        halted,
        "path time",
        round(clock, 3),
        "slip",
        slip,
        "stationary samples",
        stopped,
    )
    if stopped < 95 or halted != blackout or (blackout and not outage - 0.5 < clock < outage + 0.9):
        raise RuntimeError("unexpected motion or premature loss of guidance")
    if not blackout and np.linalg.norm(data.body("cart_01").xpos[:2] - END) > 0.005:
        raise RuntimeError("missed dock")
    return sorted(observers)


if __name__ == "__main__":
    guided_trip()
    guided_trip(blackout=True)
