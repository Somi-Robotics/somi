"""Scene-local cooperative skills. All four members are addressed via the session bus."""

from __future__ import annotations

import math
from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path
from threading import Lock
from typing import Any

from somi.contracts.body import BodySensor
from somi.contracts.brain import BrainConfig
from somi.contracts.capability import InterfaceSpec, PluginMeta, ToolSafety, ToolSpec
from somi.contracts.driver import RobotBackend
from somi.contracts.view import Signal
from somi.core.access.sensor_access import CameraAccess
from somi.core.bus import BusToolRouter, InMemoryBus
from somi.core.errors import GuardRejectionError, PluginError
from somi.core.extensions.loader import load_entrypoint
from somi.core.identity import MountPose
from somi.core.runtime.assembly import SomiRuntime
from somi.core.runtime.session import SomiSession
from somi.plugins.scenes.relay.delivery import confirm_tray, motions
from somi.plugins.scenes.relay.guidance import guided_trip, observe
from somi.plugins.scenes.relay.road import BASE, END
from somi.plugins.simulators.mujoco.world import SharedMuJoCoWorld


def require(condition: Any, message: str) -> None:
    if not condition:
        raise GuardRejectionError(message, rule="relay.interlock")


class RelayBackend(RobotBackend):
    """Scene-bound cart or G1. No raw actuator write tools are exposed."""

    def __init__(self, role: str, world: SharedMuJoCoWorld) -> None:
        self.cell: Cell
        self.role = role
        self.world = world
        self.model = world.model
        self.data = world.data
        self.stopped = False

    @property
    def embodiment_id(self) -> str:
        return f"sim_relay_{self.role}_v1"

    def estop(self) -> None:
        # The simulation clock is demand driven. Interruption prevents further ticks.
        self.stopped = True

    def step(self, n: int = 1) -> None:
        def check() -> None:
            self.check_cancelled()
            require(not self.stopped, "Station stopped")

        self.world.step(n, cancel_check=check)

    def view_source(self) -> SharedMuJoCoWorld:
        return self.world

    def display_signals(self) -> tuple[Signal, ...]:
        from somi.contracts.view import Signal

        if self.role == "cart":
            return (Signal(field="lane_time", group="lane_time", label="路径进度", unit="s"),)
        return (
            Signal(field="articulation", group="articulation", label="腰臂与手关节", unit="rad"),
        )

    def display_state(self) -> dict[str, Any]:
        state = self.state()
        if self.role == "cart":
            state["lane_time"] = getattr(self, "lane_time", 0.0)
        else:
            state["articulation"] = [
                float(self.data.qpos[self.model.jnt_qposadr[j]])
                for j in range(self.model.njnt)
                if self.model.joint(j).name.startswith(("waist_", "left_", "right_"))
            ]
        return state

    def state(self) -> dict[str, Any]:
        return {
            "motion": {"estopped": self.stopped},
            "tick": self.world.tick,
            "station": self.cell.status[self.role],
        }

    def execute(self, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool_name == "get_body_state":
            return self.state()
        return self.cell.perform(self.role, tool_name)


class RelayRouter(BusToolRouter):
    def dispatch(self, *args: Any, **kwargs: Any) -> dict[str, Any]:
        kwargs.setdefault("timeout_s", 180.0)
        return super().dispatch(*args, **kwargs)


class Cell:
    def __init__(
        self,
        world: SharedMuJoCoWorld,
        space: Path,
        arms: Any,
        stack: ExitStack,
        rim: Callable[[SharedMuJoCoWorld], Any],
        check: Callable[[Any], None],
    ) -> None:
        self.world = world
        self.rim = rim
        self.check = check
        self.resources: ExitStack
        self.bus = InMemoryBus()
        stack.callback(self.bus.close)
        self.lock = Lock()
        self.fault = False
        self.target: tuple[float, float] | None = None
        self.status = {
            "arm_left": "empty",
            "arm_right": "empty",
            "cart": "loading_bay",
            "g1": "at_dock",
        }
        self.members = {}
        self.station = {}
        self.specs: dict[str, dict[str, ToolSpec]] = {}
        for rt, station in arms:
            name = rt.identity.robot.robot_id
            self.members[name] = rt
            self.station[name] = station
            self.arm_tools(rt, name)
        for role, robot in (("cart", "cart_01"), ("g1", "torso_hand_01")):
            body = "relay_" + role
            reg = arms[0][0].catalog.get_robot(body)
            factory = load_entrypoint(reg.plugin.plugin_dir, reg.plugin.id, reg.spec.entrypoint)
            backend = factory(world=world)
            backend.cell = self
            mount = (
                MountPose(xyz_m=(BASE, END[1], 0.79), rpy_rad=(0.0, 0.0, math.pi / 2))
                if role == "g1"
                else None
            )
            rt = SomiRuntime.build(
                space_dir=space / robot,
                body=body,
                backend_override=backend,
                robot_id=robot,
                world_id="relay",
                brain_mode="disabled",
                vision=False,
                experience=False,
                memory_enabled=False,
                mount_pose=mount,
            )
            stack.callback(rt.close)
            self.members[role] = rt
        for rt in self.members.values():
            rt.connect_bus(self.bus)

    def session(
        self, config: BrainConfig | None, client: Any, close: Callable[[], None]
    ) -> SomiSession:
        return SomiSession.shared(
            "relay",
            list(self.members.values()),
            RelayRouter(self.bus, world_id="relay"),
            close,
            config,
            client=client,
            facts="Calibrated simulation. The cup and peg are loose at separate fixtures. "
            "The mobile tray is at the workbench. The rear tray is beyond the fixed arms' reach. "
            "Each station has its own bounded skills. Camera data is shared.",
        )

    def arm_tools(self, rt: SomiRuntime, name: str) -> None:
        left = name == "arm_left"
        tools = (
            {
                "pick_cup": "Grasp the cup at the calibrated cup fixture and lift it.",
                "place_cup": "Set the held cup upright on the stationary mobile tray and withdraw.",
                "inspect_rim": "Measure and share the mobile tray cup rim via camera.",
            }
            if left
            else {
                "pick_peg": "Grasp the peg at its calibrated fixture and lift it.",
                "insert_peg": "Insert using shared rim data, release and withdraw.",
            }
        )
        self.specs[name] = {s.name: s for s in rt.registry.list_tools()}
        for spec in rt.registry.list_specs():
            if spec.plugin.kind == "driver":
                rt.registry.unregister(spec.plugin.id)
        rt.registry.register(
            InterfaceSpec(
                schema_id="somi.interface/v1",
                plugin=PluginMeta(id=name + "_station", kind="driver", version="0.1.0"),
                tools=[
                    self.specs[name]["get_body_state"],
                    *(
                        ToolSpec(name=k, summary=v, safety=ToolSafety(read_only=k == "inspect_rim"))
                        for k, v in tools.items()
                    ),
                ],
            )
        )

        def handler(op: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
            return lambda args: self.perform(name, op)

        rt.arbiter.register_handlers({k: handler(k) for k in tools})
        rt.backend.camera_access = CameraAccess(("load", "dock"), rt.audit)
        rt.body_profile = rt.body_profile.model_copy(
            update={
                "sensors": [BodySensor(id=s, type="rgbd") for s in rt.cameras.installed],
                "notes": ["Fixed calibrated loading and dock cameras."],
                "capabilities": list(tools),
            }
        )

    def check_rim(self) -> None:
        self.members["arm_left"].cameras.require("load", self.rim_version)
        require(0 <= self.world.data.time - self.rim_time <= 30, "Expired rim observation")

    def arm_command(self, name: str, op: str) -> str:
        rt = self.members[name]
        b = rt.backend
        station = self.station[name]
        peg = name == "arm_right"

        def invoke(tool: str, args: dict[str, Any]) -> dict[str, Any]:
            b.check_cancelled()
            validated = rt.guard.check(tool, args, tool_spec=self.specs[name][tool], actor="relay")
            if tool == "move_to_pose" and rt.charter.forbidden_zones:
                rt.guard.check_path(b.state()["ee_pos_m"], validated, "relay")
                b.check_point = lambda p: rt.guard.check_point(p, "relay")
                b.check_segment = lambda start, end: rt.guard.check_path(
                    start, dict(zip("xyz", end, strict=True)), "relay", workspace=False
                )
            from somi.core.audit.logger import AuditEvent

            outcome = "error"
            try:
                result: dict[str, Any] = b.execute(tool, validated)
                outcome = "ok"
            finally:
                rt.audit.record(
                    AuditEvent(
                        event_type="tool_call",
                        actor="relay",
                        tool=tool,
                        args=validated,
                        outcome=outcome,
                        action_id=rt.arbiter.active_action_id,
                    )
                )
            self.world.step(400 if tool == "move_to_pose" else 200, cancel_check=b.check_cancelled)
            return result

        def move(x: float, y: float, z: float) -> None:
            xx, yy, zz = station.world_to_local_pos([x, y, z + 0.68])
            invoke(
                "move_to_pose",
                dict(
                    x=float(xx),
                    y=float(yy),
                    z=round(float(zz), 6),
                    yaw_rad=station.world_to_local_yaw(0 if peg else math.pi),
                    speed_scale=0.5,
                ),
            )

        y = -0.38 if peg else 0.38
        if op.startswith("pick_"):
            move(0.18, y, 0.185)
            move(0.18, y, 0.097 if peg else 0.05)
            res = invoke("set_gripper", dict(state="close", force_limit=25))
            if not res["sustained_contact"] or res["grasp_state"]["object_id"] != (
                "peg" if peg else "cup"
            ):
                raise PluginError("Failed bilateral grip")
            move(0.18, y, 0.21)
            return "holding"
        move(0, 0, 0.21)
        if peg:
            if self.target is None:
                raise PluginError("No shared rim observation")
            self.check_rim()
            move(self.target[0], self.target[1], 0.188)
            self.check_rim()
            move(self.target[0], self.target[1], 0.17)
        else:
            move(0, 0, 0.058)
        invoke("set_gripper", dict(state="open", force_limit=25))
        move(0, 0, 0.21)
        move(0.18, y, 0.24)
        if peg:
            self.check(self.world.data)
        return "clear"

    def observe_cart(self, renderer: Any, camera: str) -> Any:
        name, _, sensor = camera.partition("__")
        access = self.members[name if sensor else "g1"].cameras
        sensor = sensor or camera
        if sensor not in access.allowed:
            return None
        version = access.require(sensor)
        result = observe(renderer, self.world.model, self.world.data, camera)
        access.require(sensor, version)
        return result

    def perform(self, role: str, op: str) -> dict[str, Any]:
        require(self.lock.acquire(blocking=False), "Another station is moving")
        try:
            return self._perform(role, op)
        finally:
            self.lock.release()

    def _perform(self, role: str, op: str) -> dict[str, Any]:
        rt = self.members[role]
        b = rt.backend
        s = self.status
        require(not self.fault, "Interrupted transfer. Inspect and restart the simulation.")
        b.check_cancelled()
        if op == "inspect_rim":
            require(
                s["arm_left"] == "clear"
                and s["arm_right"] != "clear"
                and s["cart"] == "loading_bay",
                "No open cup at loading bay",
            )
            version = rt.cameras.require("load")
            self.target = None
            try:
                point = self.rim(self.world)
            except RuntimeError as exc:
                raise PluginError("Rim not observed") from exc
            rt.cameras.require("load", version)
            self.target = (float(point[0]), float(point[1]))
            self.rim_version = version
            self.rim_time = self.world.data.time
            return {"shared": True, "frame": "loading_bay", "rim_xy_m": point.tolist()}
        if op == "inspect_tray":
            require(
                s["g1"] in ("turned", "tray_visible"),
                "Check the empty placement area after turning and before release",
            )
            version = rt.cameras.require("head_rgbd")
            try:
                confirm_tray(b.model, b.data)
            except RuntimeError as exc:
                raise PluginError("Tray not confirmed") from exc
            rt.cameras.require("head_rgbd", version)
            self.tray_version = version
            self.tray_time = self.world.data.time
            s["g1"] = "tray_visible"
            return {"tray_visible": True}
        if role.startswith("arm_"):
            require(s["cart"] == "loading_bay", "Cart unavailable")
            require(
                s[role] == ("empty" if op.startswith("pick_") else "holding"),
                "Incompatible gripper state",
            )
            if op == "insert_peg":
                require(self.target is not None, "No shared rim observation")
                self.check_rim()
        elif role == "cart":
            require(
                s["cart"] == "loading_bay" and s["arm_left"] == s["arm_right"] == "clear",
                "Load incomplete or arms not clear",
            )
            require(
                any(
                    camera in self.members[source].cameras.allowed
                    for source, camera in (
                        ("arm_left", "load"),
                        ("arm_right", "load"),
                        ("arm_left", "dock"),
                        ("g1", "head_rgbd"),
                    )
                ),
                "No peer guidance cameras enabled",
            )
        else:
            require(s["cart"] == "parked", "Cart not parked")
            require(
                s["g1"]
                == {
                    "grasp_shell": "at_dock",
                    "turn_around": "lifted",
                    "place_on_tray": "tray_visible",
                }[op],
                "Incompatible hand or view state",
            )
            if op == "place_on_tray":
                rt.cameras.require("head_rgbd", self.tray_version)
                require(
                    0 <= self.world.data.time - self.tray_time <= 30, "Expired tray observation"
                )
        if role in ("cart", "g1"):
            require(
                not rt.charter.forbidden_zones,
                "Calibrated routine unavailable with custom forbidden zones",
            )
            b.stopped = False
        result = {}
        try:
            if role.startswith("arm_"):
                s[role] = self.arm_command(role, op)
            elif role == "cart":
                result["observers"] = guided_trip(world=b, observe_peer=self.observe_cart)
                self.check(b.data)
                s[role] = "parked"
            else:
                if op == "grasp_shell":
                    self.delivery = motions(b)
                s[role] = next(self.delivery)
                if s[role] == "released":
                    self.check(b.data)
            b.check_cancelled()
        except BaseException:
            self.fault = True
            raise
        return dict(result, station=s[role], tick=self.world.tick)


def run_task(session: SomiSession, cell: Cell, task: str | None = None) -> None:
    ids = session.identity.new_run()
    token = session.token
    with session.task(ids, token):
        if session.brain:

            def log(kind: str, data: Any) -> None:
                if kind == "tool":
                    print(data["turn"], data["tool"], data["payload"]["ok"], flush=True)

            result = session.brain.run(
                task or "把圆柱装入圆筒，并将组装体直立放到远端半身机器人背后的托盘。",
                token=token,
                on_event=log,
            )
            print("Turns", result.turns, "completed", result.completed)
        else:
            for tool in (
                "arm_left__pick_cup",
                "arm_left__place_cup",
                "arm_left__inspect_rim",
                "arm_right__pick_peg",
                "arm_right__insert_peg",
                "cart_01__drive_to_dock",
                "torso_hand_01__grasp_shell",
                "torso_hand_01__turn_around",
                "torso_hand_01__inspect_tray",
                "torso_hand_01__place_on_tray",
            ):
                print(tool, session.dispatch(tool, {}, actor="script", token=token), flush=True)
        if cell.fault or cell.status["g1"] != "released":
            raise PluginError("Incomplete physical relay")
        cell.check(cell.world.data)
        print("Relay physical pass", ids.task_id)
