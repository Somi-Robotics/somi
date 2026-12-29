"""Read-only MuJoCo evidence, kept out of robot tools and prompts."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from somi.contracts.evaluation import Evaluator, evaluate, require_all
from somi.plugins.simulators.mujoco.world import SharedMuJoCoWorld


class HandoverJudge:
    """Require ordered, sustained bilateral grips, then a stable unsupported release."""

    def __init__(self, world: SharedMuJoCoWorld):
        self.world = world
        model = world.model
        self.block = model.geom("red_cube_geom").id
        self.tray = model.geom("tray_base").id
        self.fingers = {
            model.body(f"arm_{arm}__{side}_finger_link").id: 1 << i
            for i, (arm, side) in enumerate(
                (("left", "left"), ("left", "right"), ("right", "left"), ("right", "right"))
            )
        }
        self.phase = 0
        self.consecutive = 0
        self.events: dict[str, int] = {}
        self.min_z = math.inf

    def contacts(self) -> tuple[int, bool]:
        mask = 0
        supported = False
        for con in self.world.data.contact:
            if con.dist > 0 or self.block not in con.geom:
                continue
            other = int(con.geom[0] if con.geom[1] == self.block else con.geom[1])
            supported |= other == self.tray
            mask |= self.fingers.get(int(self.world.model.geom_bodyid[other]), 0)
        return mask, supported

    def observe(self, tick: int) -> None:
        if tick % 5 or self.phase == 3:
            return
        mask, _ = self.contacts()
        z = float(self.world.data.geom_xpos[self.block, 2])
        # A catch after a free fall is not a direct, continuously supported transfer.
        if self.phase and (z <= 0.13 or mask == 0):
            self.phase = 0
            self.events.clear()
            self.min_z = math.inf
            self.consecutive = 0
        if self.phase == 2:
            self.min_z = min(self.min_z, z)
        expected = (3, 15, 12)[self.phase]
        self.consecutive = self.consecutive + 1 if z > 0.13 and mask == expected else 0
        if self.consecutive >= 3:
            self.events[("left", "both", "right")[self.phase]] = tick
            if self.phase == 1:
                self.min_z = z
            self.phase += 1
            self.consecutive = 0

    def transfer_checks(self) -> dict[str, bool]:
        return {"midair": self.phase == 3}

    def score(self, evaluator: Evaluator | None = require_all) -> dict[str, Any]:
        world = self.world
        m, d = world.model, world.data
        # Let go-and-fall failures become visible without advancing the recorded handover.
        world.tick_observer = None
        world.step(max(1, round(0.2 / m.opt.timestep)))
        stable = True
        for _ in range(max(1, round(0.1 / m.opt.timestep))):
            world.step()
            velocity = d.joint("red_cube_joint").qvel
            stable = bool(
                stable
                and np.linalg.norm(velocity[:3]) < 0.005
                and np.linalg.norm(velocity[3:]) < 0.05
            )
        mask, supported = self.contacts()
        tray_rot = d.geom_xmat[self.tray].reshape(3, 3)
        relative = tray_rot.T @ d.geom_xmat[self.block].reshape(3, 3)
        center = tray_rot.T @ (d.geom_xpos[self.block] - d.geom_xpos[self.tray])
        half = m.geom_size[self.tray]
        extent = np.abs(relative) @ m.geom_size[self.block]
        margin = float(np.min(half[:2] - np.abs(center[:2]) - extent[:2]))
        xy = float(np.linalg.norm(center[:2]))
        yaw = abs(math.remainder(math.degrees(math.atan2(relative[1, 0], relative[0, 0])), 90))
        checks = {
            **self.transfer_checks(),
            "released": mask == 0,
            "on_tray": supported and abs(center[2] - extent[2] - half[2]) < 0.002,
            "inside": margin >= 0,
            "centered": xy < 0.025,
            "aligned": yaw < 5,
            "flat": abs(relative[2, 2]) > math.cos(math.radians(3)),
            "stable": stable,
        }
        evidence = {key: bool(value) for key, value in checks.items()}
        result = evaluate(evidence, evaluator)
        return dict(
            checks=evidence,
            evaluation=result.status,
            physical_pass=result.status == "passed" if result.status != "unverified" else None,
            failed=list(result.reasons),
            grip_ticks=self.events,
            min_handover_z_m=self.min_z if math.isfinite(self.min_z) else None,
            xy_mm=xy * 1000,
            yaw_deg=yaw,
            margin_mm=margin * 1000,
            final_xyz=d.geom_xpos[self.block].tolist(),
        )
