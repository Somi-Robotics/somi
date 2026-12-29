"""Read-only checks for an ordered transfer via physical support."""

from __future__ import annotations

import math
from typing import Any

from somi.plugins.demos.handover_score import HandoverJudge
from somi.plugins.scenes.dual_handover.world import LEFT_STATION, HandoverLayout
from somi.plugins.simulators.mujoco.world import SharedMuJoCoWorld


class PlatformJudge(HandoverJudge):
    def __init__(self, world: SharedMuJoCoWorld):
        super().__init__(world)
        self.plate = world.model.geom("plate_surface").id
        self.simultaneous = False
        self.stages = ("left", "plate", "right")

    def observe(self, tick: int) -> None:
        mask, _ = self.contacts()
        self.simultaneous |= mask == 15
        if tick % 5 or self.phase == 3:
            return
        on_plate = any(
            c.dist <= 0 and self.block in c.geom and self.plate in c.geom
            for c in self.world.data.contact
        )
        lifted = self.world.data.geom_xpos[self.block, 2] > 0.10
        expected = (mask == 3 and lifted, mask == 0 and on_plate, mask == 12 and lifted)[self.phase]
        self.consecutive = self.consecutive + 1 if expected else 0
        if self.consecutive >= 3:
            self.events[self.stages[self.phase]] = tick
            self.phase += 1
            self.consecutive = 0

    def transfer_checks(self) -> dict[str, bool]:
        return {"ordered_support": self.phase == 3, "no_dual_grasp": not self.simultaneous}

    def registration(self, events: list[dict[str, Any]], layout: HandoverLayout) -> dict[str, Any]:
        body = self.world.data.body("transfer_plate")
        p = body.xpos.copy()
        p[2] += self.world.model.geom_size[self.plate, 2]
        axis = body.xmat.reshape(3, 3)[:, 0]
        heading = math.atan2(axis[1], axis[0])
        measured = []
        for event in events:
            if "pose" not in event:
                continue
            pose = event["pose"]
            station = LEFT_STATION if pose["observer"] == "arm_left" else layout.right_station
            pos_error = math.dist(station.local_to_world_pos(pose["point"]), p)
            delta = math.remainder(station.local_to_world_yaw(pose["yaw_rad"]) - heading, math.tau)
            measured.append(
                dict(arm=pose["observer"], mm=pos_error * 1000, deg=abs(math.degrees(delta)))
            )
        return dict(
            samples=measured,
            passed=(
                {r["arm"] for r in measured} == {"arm_left", "arm_right"}
                and all(r["mm"] < 10 and r["deg"] < 3 for r in measured)
            ),
        )
