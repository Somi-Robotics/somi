"""Dual Trossen ViperX 300S shared tabletop handover scene and session builder."""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from somi.common.station import StationPose
from somi.core.bus import BusToolRouter, InMemoryBus
from somi.core.errors import ConfigError
from somi.core.identity import MountPose
from somi.core.runtime.lifecycle import startup
from somi.plugins.drivers.mujoco_vx300s.driver import MuJoCoVX300SBackend
from somi.plugins.drivers.mujoco_vx300s.model import BASE_POS, VX300S_VENDOR_XML
from somi.plugins.simulators.mujoco.world import SharedMuJoCoWorld

if TYPE_CHECKING:
    from somi.contracts.brain import BrainConfig, BrainFactory
    from somi.core.runtime.assembly import SomiRuntime
    from somi.core.runtime.session import SomiSession

LEFT_STATION = StationPose(origin_xyz=(-0.30, 0.0, 0.0), yaw_rad=0.0)
RIGHT_STATION = StationPose(origin_xyz=(0.30, 0.0, 0.0), yaw_rad=0.0)
RED_CUBE_INIT_WORLD = (-0.56, 0.20, 0.026)
RED_CUBE_HALF_SIZE = (0.080, 0.026, 0.026)
MIDAIR_HANDOVER_WORLD = (0.0, 0.20, 0.18)
TRAY_CENTER_WORLD = (0.56, 0.20, 0.005)

_PREFIX_ATTRS = (
    "name",
    "class",
    "childclass",
    "material",
    "mesh",
    "texture",
    "joint",
    "joint1",
    "joint2",
    "body1",
    "body2",
)


def _load_prefixed_vx300s(vendor_xml: Path, prefix: str, station: StationPose) -> ET.Element:
    """Parse unmodified Menagerie vx300s MJCF and prefix all entity names."""
    if not vendor_xml.exists():
        raise ConfigError(
            "Missing VX300S XML. Run: somi asset fetch vx300s",
            path=str(vendor_xml),
        )
    arm = ET.parse(vendor_xml).getroot()
    kf = arm.find("keyframe")
    if kf is not None:
        arm.remove(kf)

    assets = arm.find("asset")
    if assets is None:
        assets = ET.SubElement(arm, "asset")
    asset_dir = vendor_xml.parent / "assets"
    for item in assets:
        if "file" in item.attrib:
            mesh_file = Path(item.attrib["file"])
            if not (asset_dir / mesh_file).is_file():
                raise ConfigError(
                    "Missing VX300S asset. Run: somi asset fetch vx300s",
                    path=str(asset_dir / mesh_file),
                )
            item.set("name", item.attrib.get("name", mesh_file.stem))
            item.set("file", str(asset_dir / mesh_file))

    for node in arm.iter():
        for attr in _PREFIX_ATTRS:
            if attr in node.attrib:
                node.set(attr, prefix + node.attrib[attr])

    world = arm.find("worldbody")
    if world is None:
        raise ConfigError("Invalid vx300s MJCF: missing <worldbody>", path=str(vendor_xml))
    base = world.find("body")
    if base is None:
        raise ConfigError("Invalid vx300s MJCF: missing arm base <body>", path=str(vendor_xml))

    pedestal_world = station.local_to_world_pos(BASE_POS)
    base_yaw = station.local_to_world_yaw(math.pi / 2.0)
    base.set("pos", f"{pedestal_world[0]:.6f} {pedestal_world[1]:.6f} {pedestal_world[2]:.6f}")
    base.set("euler", f"0 0 {base_yaw:.11f}")

    # First-person wrist camera looking along gripper local +X (toward pinch site).
    gripper_body = base.find(f".//body[@name='{prefix}gripper_link']")
    if gripper_body is not None:
        ET.SubElement(
            gripper_body,
            "camera",
            name=f"{prefix}wrist_cam",
            pos="0.02 0 0.045",
            xyaxes="0 -1 0 0 0 1",
            fovy="62",
        )
    return arm


@dataclass(frozen=True)
class HandoverLayout:
    cube: tuple[float, float, float] = RED_CUBE_INIT_WORLD
    tray: tuple[float, float, float] = TRAY_CENTER_WORLD
    cube_yaw: float = 0.0
    tray_yaw: float = 0.0
    peer_markers: bool = False
    platform_yaw: float | None = None
    right_yaw: float = 0.0
    wrist_only: bool = False

    @property
    def right_station(self) -> StationPose:
        return StationPose(RIGHT_STATION.origin_xyz, self.right_yaw)


def build_dual_vx300s_xml(
    vendor_xml: Path | None = None, *, layout: HandoverLayout = HandoverLayout()
) -> str:
    """Build a single shared-tabletop MJCF containing two ViperX 300S arms."""
    xml_path = VX300S_VENDOR_XML if vendor_xml is None else vendor_xml
    root = ET.Element("mujoco", model="somi_dual_vx300s_handover")
    ET.SubElement(root, "compiler", angle="radian")
    ET.SubElement(
        root,
        "option",
        timestep="0.002",
        gravity="0 0 -9.81",
        integrator="implicitfast",
    )
    ET.SubElement(root, "statistic", center="0.0 0.14 0.18", extent="1.35")

    visual = ET.SubElement(root, "visual")
    ET.SubElement(
        visual,
        "global",
        offwidth="1280",
        offheight="720",
        azimuth="90",
        elevation="-32",
        fovy="45",
    )
    ET.SubElement(visual, "quality", shadowsize="512", offsamples="0")
    ET.SubElement(visual, "headlight", diffuse="0.7 0.7 0.7", ambient="0.34 0.34 0.34")

    assets = ET.SubElement(root, "asset")
    ET.SubElement(
        assets,
        "texture",
        name="table_grid",
        type="2d",
        builtin="checker",
        rgb1="0.90 0.91 0.93",
        rgb2="0.82 0.84 0.87",
        width="512",
        height="512",
    )
    ET.SubElement(
        assets,
        "material",
        name="table_mat",
        texture="table_grid",
        texrepeat="8 6",
        reflectance="0.08",
    )

    world = ET.SubElement(root, "worldbody")
    ET.SubElement(
        world,
        "light",
        pos="0 0 2.6",
        dir="0 0 -1",
        directional="true",
        castshadow="false",
    )
    # Viewer-only overview camera (never exposed to any robot backend).
    ET.SubElement(
        world,
        "camera",
        name="overview",
        pos="0.0 -1.35 0.95",
        xyaxes="1 0 0 0 0.58 0.81",
        fovy="46",
    )
    ET.SubElement(
        world,
        "geom",
        name="table",
        type="plane",
        pos="0 0 0",
        size="1.6 1.2 0.05",
        material="table_mat",
        condim="4",
        friction="1.5 0.01 0.001",
    )

    # Target green tray on right arm's far side (unreachable by arm_left).
    tray = ET.SubElement(
        world,
        "body",
        name="tray",
        pos=" ".join(map(str, layout.tray)),
        quat=f"{math.cos(layout.tray_yaw / 2)} 0 0 {math.sin(layout.tray_yaw / 2)}",
    )
    ET.SubElement(
        tray,
        "geom",
        name="tray_base",
        type="box",
        size="0.12 0.12 0.005",
        rgba="0.18 0.65 0.35 1",
        condim="4",
        friction="1.8 0.01 0.001",
    )

    # Larger rectangular red block (160 x 52 x 52 mm) so both grippers can co-hold opposite ends.
    cube = ET.SubElement(
        world,
        "body",
        name="red_cube",
        pos=" ".join(map(str, layout.cube)),
        quat=f"{math.cos(layout.cube_yaw / 2)} 0 0 {math.sin(layout.cube_yaw / 2)}",
    )
    ET.SubElement(cube, "freejoint", name="red_cube_joint")
    ET.SubElement(
        cube,
        "geom",
        name="red_cube_geom",
        type="box",
        size=f"{RED_CUBE_HALF_SIZE[0]} {RED_CUBE_HALF_SIZE[1]} {RED_CUBE_HALF_SIZE[2]}",
        mass="0.06",
        rgba="0.88 0.22 0.22 1",
        condim="4",
        friction="2.0 0.01 0.001",
    )

    if layout.platform_yaw is not None:
        if layout.peer_markers:
            raise ConfigError("Select a single calibration fixture")
        from somi.plugins.perception.platform_vision import MARKERS as BOARD_MARKERS

        plate = ET.SubElement(
            world,
            "body",
            name="transfer_plate",
            pos="0 0.20 0.005",
            euler=f"0 0 {layout.platform_yaw}",
        )
        ET.SubElement(
            plate,
            "geom",
            name="plate_surface",
            type="box",
            size=".135 .135 .005",
            friction="1.8 .01 .001",
            rgba=".27 .27 .29 1",
        )
        for name, x, y, color in BOARD_MARKERS:
            ET.SubElement(
                plate,
                "geom",
                name=name,
                type="cylinder",
                pos=f"{x} {y} .0055",
                size=".014 .0005",
                contype="0",
                conaffinity="0",
                rgba=color,
            )
    for prefix, station in (("arm_left__", LEFT_STATION), ("arm_right__", layout.right_station)):
        arm = _load_prefixed_vx300s(xml_path, prefix, station)
        if layout.peer_markers and prefix == "arm_right__":
            gripper = arm.find(".//body[@name='arm_right__gripper_link']")
            if gripper is None:
                raise ConfigError("Missing gripper for peer test")
            from somi.plugins.perception.peer_vision import MARKERS, RADIUS

            for label, point, color in MARKERS:
                position = " ".join(map(str, point))
                ET.SubElement(
                    gripper,
                    "geom",
                    name="peer_" + label,
                    type="sphere",
                    pos=position,
                    size=str(RADIUS),
                    mass="0",
                    contype="0",
                    conaffinity="0",
                    rgba=color,
                )
                ET.SubElement(
                    gripper,
                    "geom",
                    name="post_" + label,
                    type="capsule",
                    fromto="0 0 0 " + position,
                    size="0.0015",
                    mass="0",
                    contype="0",
                    conaffinity="0",
                    rgba="0.25 0.25 0.25 1",
                )
        for section in ("asset", "default", "worldbody", "actuator", "contact", "equality"):
            src = arm.find(section)
            if src is None:
                continue
            dst = root.find(section)
            if dst is None:
                dst = ET.SubElement(root, section)
            dst.extend(list(src))

        if layout.wrist_only:
            wrist = world.find(f".//camera[@name='{prefix}wrist_cam']")
            if wrist is None:
                raise ConfigError("Missing wrist camera")
            wrist.set("fovy", "100")
            wrist.set("pos", "0.035 0 0.085")
        # Per-station cameras scoped strictly to each robot's own local workspace.
        sx, sy, _ = station.origin_xyz
        ET.SubElement(
            world,
            "camera",
            name=f"{prefix}top_cam",
            pos=f"{sx:.4f} {sy + 0.14:.4f} 1.05",
            xyaxes="1 0 0 0 1 0",
            fovy="54",
        )
        ET.SubElement(
            world,
            "camera",
            name=f"{prefix}side_cam",
            pos=f"{sx:.4f} {sy - 0.82:.4f} 0.45",
            xyaxes="1 0 0 0 0.45 0.89",
            fovy="52",
        )

    ET.indent(root)
    return ET.tostring(root, encoding="unicode")


@dataclass
class DualVX300SSession:
    """Two isolated SomiRuntimes sharing one MuJoCo physics world over InMemoryBus."""

    world: SharedMuJoCoWorld
    bus: InMemoryBus
    router: BusToolRouter
    arm_left: SomiRuntime
    arm_right: SomiRuntime
    wrist_only: bool = False

    def close(self) -> None:
        with ExitStack() as cleanup:
            cleanup.callback(self.world.close)
            cleanup.callback(self.bus.close)
            cleanup.callback(self.arm_left.close)
            cleanup.callback(self.arm_right.close)


def build_dual_vx300s_runtimes(
    base_space_dir: Path,
    *,
    world_id: str = "dual_vx300s_lab",
    layout: HandoverLayout = HandoverLayout(),
    vendor_xml: Path | None = None,
    gui: bool = False,
    realtime: bool = False,
    vision: bool = True,
    max_turns: int = 40,
    include_task_hints: bool = False,
    require_brain: bool = False,
    dotenv_path: Path | None = None,
) -> DualVX300SSession:
    """Create a shared dual-ViperX 300S world with two bus-connected SomiRuntimes."""
    from somi.core.runtime.assembly import SomiRuntime

    xml_str = build_dual_vx300s_xml(vendor_xml, layout=layout)
    world = SharedMuJoCoWorld.from_xml_string(
        xml_str, world_id=world_id, gui=gui, realtime=realtime
    )

    def build_arm(name: str, station: StationPose) -> SomiRuntime:
        with startup() as pending:
            backend = MuJoCoVX300SBackend(
                vendor_xml=vendor_xml, shared_world=world, prefix=f"{name}__", station_pose=station
            )
            pending.callback(backend.close)
            detector = None
            if layout.platform_yaw is not None:
                from somi.plugins.perception.platform_vision import detect_platform

                detector = detect_platform
            elif layout.peer_markers and name == "arm_left":
                from somi.plugins.perception.peer_vision import inspect_frame

                detector = inspect_frame
            return SomiRuntime.build(
                space_dir=base_space_dir / name,
                body="vx300s",
                vision=vision and (not layout.peer_markers or name == "arm_left"),
                vision_detector=detector,
                max_turns=max_turns,
                include_task_hints=include_task_hints,
                brain_mode="required" if require_brain else "disabled",
                dotenv_path=dotenv_path,
                robot_id=name,
                world_id=world_id,
                backend_override=backend,
                mount_pose=MountPose(xyz_m=station.origin_xyz, rpy_rad=(0.0, 0.0, station.yaw_rad)),
            )

    with startup() as rollback:
        rollback.callback(world.close)
        arm_left = build_arm("arm_left", LEFT_STATION)
        rollback.callback(arm_left.close)
        arm_right = build_arm("arm_right", layout.right_station)
        if layout.platform_yaw is not None:
            world.zones.register("transfer_plate", (-0.14, 0.06, 0.0), (0.14, 0.34, 0.31))
        rollback.callback(arm_right.close)
        if layout.wrist_only:
            for rt in (arm_left, arm_right):
                rt.cameras.select(["wrist_cam"], actor="scene")
                for spec in rt.registry.list_specs():
                    if spec.plugin.id != "vision_tabletop_capability":
                        continue
                    tool = rt.registry.get_tool("detect_objects_vision")
                    camera = tool.params["camera"].model_copy(
                        update={
                            "default": "wrist_cam",
                            "description": "Check get_body_state.cameras.",
                        }
                    )
                    scoped = tool.model_copy(
                        update={
                            "params": {"camera": camera},
                            "examples": [],
                            "summary": (
                                "Observe with a permitted camera in local base_link (m). "
                                "Partial views can bias estimates. Recheck after moving."
                            ),
                        }
                    )
                    rt.registry.unregister(spec.plugin.id)
                    rt.registry.register(spec.model_copy(update={"tools": [scoped]}))
        bus = InMemoryBus()
        arm_left.arbiter.leases = arm_right.arbiter.leases = bus.leases
        arm_left.connect_bus(bus)
        arm_right.connect_bus(bus)
        router = BusToolRouter(bus, world_id=world_id, caller_id="coordinator")
        return DualVX300SSession(
            world=world,
            bus=bus,
            router=router,
            arm_left=arm_left,
            arm_right=arm_right,
            wrist_only=layout.wrist_only,
        )


def handover_session(
    pair: DualVX300SSession,
    config: BrainConfig | None,
    *,
    client: Any = None,
    brain_factory: BrainFactory | None = None,
) -> SomiSession:
    """Expose scene facts without prescribing a grasp, sequence or assignment."""
    from somi.core.runtime.session import SomiSession

    wrist_only = pair.wrist_only
    session = SomiSession.shared(
        "wrist_survey" if wrist_only else "dual_handover",
        [pair.arm_left, pair.arm_right],
        pair.router,
        pair.close,
        config,
        client=client,
        brain_factory=brain_factory,
        facts=(
            "Wrist access by default. Inspect before describing the environment. "
            "Report visible evidence by camera and unknowns. Local frames are distinct."
            if wrist_only
            else "Shared worktable with a red rectangular block (160 x 52 x 52 mm) "
            "and a green tray. The station mounts are calibrated in the same simulation frame."
        ),
    )
    if wrist_only:
        from somi.plugins.demos.survey import observe

        session.operator_commands.update(
            {
                "/look": lambda s, t, p: observe(s, t, p, move=False),
                "/survey": lambda s, t, p: observe(s, t, p, move=True),
            }
        )
    return session
