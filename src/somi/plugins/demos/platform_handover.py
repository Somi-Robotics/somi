"""Sequential transfer using only local measurements and reservation handles."""

from __future__ import annotations

import math
from time import monotonic_ns
from typing import Any
from uuid import uuid4

from somi.common.spatial import Platform
from somi.contracts.observation import Observation
from somi.contracts.spatial import Displacement
from somi.core.bus import BusToolRouter
from somi.core.errors import GuardRejectionError, PluginError
from somi.core.identity import RunIds
from somi.safety.guard.shared_zone import SharedZoneCoordinator

Row = dict[str, Any]
PLATE = "transfer_plate"
LEFT = "arm_left"
RIGHT = "arm_right"


class Transfer:
    def __init__(self, router: BusToolRouter, zones: SharedZoneCoordinator, ids: RunIds):
        self.router = router
        self.zones = zones
        self.ids = ids
        self.events: list[Row] = []
        self.baseline: dict[str, Platform] = {}
        self.next_arm: str | None = None

    def call(self, arm: str, tool: str, **kwargs: Any) -> Row:
        key = uuid4().hex
        response = self.router.dispatch(
            arm + "__" + tool,
            kwargs,
            task_id=self.ids.task_id,
            bound_run_id=self.ids.run_id,
            action_id=key,
            path_margin_m=0.003 if tool in ("move_to_pose", "check_reachability") else 0.0,
        )
        self.events.append(dict(arm=arm, tool=tool, action_id=key))
        return response

    def scan(self, arm: str) -> tuple[Platform, Row]:
        snapshot = self.call(arm, "get_body_state")
        frame = self.call(arm, "detect_objects_vision", camera="top_cam")
        if "platform" not in frame:
            raise PluginError(frame.get("platform_error", "plate.missing"))
        data = frame["platform"]
        if data.get("subject") != PLATE or data.get("calibration") != "top-rig/v1":
            raise PluginError("plate.identity")
        if snapshot["tick"] != data["tick"]:
            raise PluginError("plate.snapshot")
        obs = Observation(
            world=self.ids.world_id,
            run_id=self.ids.run_id,
            task_id=self.ids.task_id,
            observer=arm,
            sensor="top_cam",
            frame=arm + "/base_link",
            observation_id=self.events[-1]["action_id"],
            body_seq=snapshot["body_seq"],
            sequence=len(self.events),
            ttl_ns=2_000_000_000,
            error_m=0.003,
            **data,
        )
        plate = Platform(obs, "fiducial/v1", math.radians(1.5))
        self.events[-1]["pose"] = obs.model_dump()
        original = self.baseline.get(arm)
        if original:
            verify_stationary(original, plate)
        return plate, frame["objects"]

    def align(self) -> None:
        a, _ = self.scan(LEFT)
        b, _ = self.scan(RIGHT)
        transform = a.align(b, monotonic_ns())
        self.events.append(dict(alignment=transform.translation, rotation=transform.rotation))
        self.baseline = {LEFT: a, RIGHT: b}
        self.next_arm = LEFT

    def move(self, arm: str, x: float, y: float, z: float, yaw: float) -> None:
        args = dict(x=x, y=y, z=z, yaw_rad=yaw)
        result = self.call(arm, "check_reachability", **args)
        if not result["reachable"]:
            raise PluginError("plate.unreachable", reason=result["reason"], target=args)
        self.call(arm, "move_to_pose", speed_scale=0.25 if z < 0.10 else 0.35, **args)

    def grasp(self, arm: str, holding: bool) -> None:
        self.call(arm, "set_gripper", state="close" if holding else "open", force_limit=28.0)
        body = self.call(arm, "get_body_state")
        actual = body["gripper"]["holding_object"]
        self.events[-1]["held"] = actual
        if actual != ("red_cube" if holding else None):
            raise PluginError("plate.grip")

    def transfer(self, arm: str) -> None:
        if arm != self.next_arm:
            raise GuardRejectionError("Sequence requires reassessment", rule="plate.order")
        self.next_arm = None
        self.zones.acquire(PLATE, arm)
        self.events.append({"reserved_by": arm})
        # On failure leave the reservation in place until the region has been inspected.
        plate, objects = self.scan(arm)
        cube = objects.get("red_cube")
        if cube is None:
            raise PluginError("plate.unknown_object")
        if arm == RIGHT and math.dist(cube["pos_m"][:2], plate.reading.point[:2]) > 0.025:
            raise PluginError("plate.object_moved")
        x, y = cube["pos_m"][:2]
        yaw = cube["grasp_yaw_rad"] % math.pi
        self.grasp(arm, False)
        self.move(arm, x, y, 0.19, yaw)
        if arm == RIGHT:
            self.scan(LEFT)
        self.move(arm, x, y, cube["top_z_m"] - 0.024, yaw)
        self.grasp(arm, True)
        self.move(arm, x, y, 0.19, yaw)
        if arm == LEFT:
            plate, _ = self.scan(arm)
            target, error = plate.target(
                Displacement(axes=PLATE, delta=(0.0, 0.0, 0.034)),
                now=monotonic_ns(),
                clearance_m=0.01,
                confidence="observed_now",
                intent="contact",
            )
            self.events[-1]["error_m"] = error
            tx, ty, tz = target.xyz
            if plate.reading.yaw_rad is None:
                raise PluginError("plate.no_heading")
            angle = plate.reading.yaw_rad + math.pi / 2
        else:
            # Once lifted, the gripper can occlude the plate. Only the destination
            # and current grasp are required to leave the reserved volume.
            observation = self.call(arm, "detect_objects_vision", camera="top_cam")
            tray = observation["objects"].get("tray")
            if tray is None:
                raise PluginError("plate.unknown_tray")
            tx, ty = tray["pos_m"][:2]
            tz = tray["top_z_m"] + 0.034
            angle = tray["yaw_rad"] + math.pi / 2
        self.move(arm, tx, ty, 0.19, angle)
        if arm == LEFT:
            self.scan(LEFT)
        self.move(arm, tx, ty, tz, angle)
        self.grasp(arm, False)
        self.move(arm, tx, ty, 0.19, angle)
        if arm == LEFT:
            self.move(arm, -0.10, 0.12, 0.24, math.pi / 2)
        if not self.zones.release(PLATE, arm) or self.zones.owner(PLATE) is not None:
            raise GuardRejectionError("Plate still occupied", rule="plate.not_clear")
        self.events.append({"released_by": arm})
        if arm == LEFT:
            self.next_arm = RIGHT

    def execute(self) -> None:
        self.align()
        self.transfer(LEFT)
        self.transfer(RIGHT)


def verify_stationary(previous: Platform, current: Platform) -> None:
    a, b = previous.reading, current.reading
    if (
        a.subject != b.subject
        or previous.revision != current.revision
        or a.run_id != b.run_id
        or a.task_id != b.task_id
        or a.frame != b.frame
        or a.world != b.world
        or a.calibration != b.calibration
        or a.domain != b.domain
        or a.tick is None
        or b.tick is None
        or b.tick < a.tick
        or a.sampled_ns >= b.sampled_ns
        or a.yaw_rad is None
        or b.yaw_rad is None
        or math.dist(a.point, b.point) > 0.006
        or abs(math.remainder(a.yaw_rad - b.yaw_rad, 2 * math.pi)) > math.radians(3)
    ):
        raise PluginError("plate.changed")
    current.target(
        Displacement(axes=PLATE, delta=(0.0, 0.0, 0.0)),
        now=monotonic_ns(),
        clearance_m=0.01,
        confidence="observed_now",
        intent="contact",
    )
