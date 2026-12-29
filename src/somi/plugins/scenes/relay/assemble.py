"""Build the Somi Relay layout from the pinned, unmodified upstream models."""

from __future__ import annotations

import argparse
import xml.etree.ElementTree as ET
from math import pi
from pathlib import Path
from typing import Any

from somi.core.resources import VENDOR_DIR
from somi.plugins.scenes.relay.fixture import bench
from somi.plugins.scenes.relay.road import BASE, DURATION, END, command, drive, paint

BLUE = ".06 .43 .68 1"
TEAL = ".04 .61 .51 1"
DARK = ".12 .17 .24 1"
WHITE = ".81 .86 .9 1"


def numbers(values: Any) -> str:
    return " ".join(map(str, values))


def part(body: Any, pos: Any, size: Any, color: str, kind: str = "box", **attrs: Any) -> Any:
    return ET.SubElement(
        body, "geom", type=kind, pos=numbers(pos), size=numbers(size), rgba=color, **attrs
    )


def source(file: str) -> Any:
    path = VENDOR_DIR / file
    root = ET.parse(path).getroot()
    keyframe = root.find("keyframe")
    assets = root.find("asset")
    if keyframe is None or assets is None:
        raise ValueError("Missing model keyframe or asset")
    root.remove(keyframe)
    for asset in assets:
        if "file" in asset.attrib:
            mesh = Path(asset.attrib["file"])
            asset.set("name", asset.get("name", mesh.stem))
            asset.set("file", str(path.parent / "assets" / mesh))
    return root


def torso() -> Any:
    root = source("unitree_g1/g1_with_hands.xml")
    root.set("model", "Somi Relay")
    # Match the overview framing even when the viewer starts in free-camera mode.
    ET.SubElement(root, "statistic", center="1.38 .38 .5", extent="3.58")
    ET.SubElement(
        ET.SubElement(root, "visual"),
        "global",
        offwidth="1280",
        offheight="720",
        azimuth="90",
        elevation="-39.8",
        fovy="34",
    )
    ET.SubElement(
        root.find("asset"),
        "texture",
        type="skybox",
        builtin="gradient",
        rgb1=".12 .23 .35",
        rgb2=".62 .75 .85",
        width="512",
        height="3072",
    )
    root.find("compiler").attrib.pop("meshdir")
    root.find("option").set("timestep", "0.0005")
    pelvis = root.find("worldbody/body")
    pelvis.set("pos", numbers((BASE, END[1], 0.79)))
    pelvis.set("euler", numbers((0, 0, pi / 2)))
    pelvis.remove(pelvis.find("freejoint"))
    for leg in pelvis.findall("body"):
        if "hip" in leg.get("name"):
            pelvis.remove(leg)
    joints = {j.get("name") for j in pelvis.iter("joint")}
    actions = root.find("actuator")
    for motor in list(actions):
        if motor.get("joint") not in joints:
            actions.remove(motor)
    chest = pelvis.find(".//body[@name='torso_link']")
    ET.SubElement(
        chest, "camera", name="head_rgbd", pos=".105 0 .4", xyaxes="0 -1 0 .625 0 .781", fovy="86"
    )
    for side, sign in (("left", -1), ("right", 1)):
        for digit in ("thumb_2", "middle_1", "index_1"):
            name = f"{side}_hand_{digit}"
            finger = pelvis.find(f".//body[@name='{name}_link']")
            tip = (0, sign * 0.041, 0) if digit == "thumb_2" else (0.041, 0, 0)
            ET.SubElement(
                finger, "site", name=name + "_tip", pos=numbers(tip), size=".019", rgba="0 0 0 0"
            )
            ET.SubElement(root.find("sensor"), "touch", site=name + "_tip", name=name + "_touch")
    return root


def add_arm(root: Any, prefix: str, sign: int) -> None:
    arm = source("trossen_vx300s/vx300s.xml")
    for node in arm.iter():
        for key in (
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
        ):
            if key in node.attrib:
                node.set(key, prefix + node.get(key))
    base = arm.find("worldbody/body")
    base.set("pos", numbers((0, sign * 0.53, 0.68)))
    base.set("euler", numbers((0, 0, -sign * 0.85)))
    # Fixed to the arm base, above its work surface.
    part(base, (-0.13, 0, 0.28), (0.013, 0.28), DARK, "cylinder")
    part(base, (-0.13, 0, 0.57), (0.038, 0.026, 0.025), DARK)
    import math

    # Onboard loading-bay view, rigidly mounted on the same support.
    part(base, (-0.13, 0, 0.745), (0.009, 0.16), DARK, "cylinder")
    part(base, (-0.13, 0, 0.92), (0.02, 0.02, 0.015), DARK)
    if sign > 0:
        part(base, (-0.13, 0.06, 0.92), (0.012, 0.06, 0.012), DARK)
        part(base, (-0.13, 0.12, 0.92), (0.02, 0.02, 0.015), DARK)
    yaw = -sign * 0.85
    c, b = math.cos(yaw), math.sin(yaw)
    ET.SubElement(
        base,
        "camera",
        name=prefix + "load",
        pos=numbers((-0.1, 0.12 if sign > 0 else 0, 0.909)),
        xyaxes=numbers((-sign * c, sign * b, 0, -sign * 0.85 * b, -sign * 0.85 * c, 0.52678)),
        fovy="90",
    )
    angle = math.atan2(END[1] - sign * 0.53, END[0]) + sign * 0.85
    c, b = math.cos(angle), math.sin(angle)
    ET.SubElement(
        base,
        "camera",
        name=prefix + "dock",
        pos=numbers((-0.13 + 0.06 * c, 0.06 * b, 0.58)),
        xyaxes=numbers((b, -c, 0, 0.32 * c, 0.32 * b, 0.948)),
        fovy="65",
    )
    for key in ("asset", "default", "worldbody", "actuator", "contact", "equality"):
        target = root.find(key)
        if target is None:
            target = ET.SubElement(root, key)
        target.extend(arm.find(key))


# Shadow atlas resolution, offscreen MSAA. Zero disables light shadows.
QUALITY = {"fast": (0, 0), "balanced": (1024, 2), "high": (4096, 4)}


def build(parked: bool = False, travel: bool = False, quality: str = "fast") -> str:
    root = torso()
    shadows, samples = QUALITY[quality]
    ET.SubElement(
        root.find("visual"), "quality", shadowsize=str(shadows or 512), offsamples=str(samples)
    )
    world = root.find("worldbody")
    ET.SubElement(
        world,
        "light",
        pos="1 -1 3",
        dir="0 .3 -1",
        directional="true",
        castshadow="true" if shadows else "false",
    )
    ET.SubElement(
        world,
        "camera",
        name="overview",
        pos="1.38 -3.75 3.94",
        xyaxes="1 0 0 0 .64 .768",
        fovy="34",
    )
    part(world, (1.35, 0.38, -0.04), (2.22, 1.46, 0.04), ".35 .41 .47 1")
    for side, sign, color in (("left", 1, BLUE), ("right", -1, TEAL)):
        add_arm(root, "arm_" + side + "__", sign)
        y = sign * 0.53
        part(world, (-0.11, y, 0.65), (0.33, 0.215, 0.03), WHITE)
        part(world, (0, y, 0.31), (0.13, 0.14, 0.31), DARK)
        part(world, (0, y, 0.58), (0.14, 0.15, 0.026), color)
    part(world, (BASE, END[1], 0.035), (0.21, 0.035), DARK, "cylinder", name="pedestal")
    part(world, (BASE, END[1], 0.37), (0.093, 0.30), WHITE, "cylinder")
    part(world, (BASE, END[1], 0.665), (0.123, 0.035), BLUE, "cylinder")
    part(world, (BASE + 0.4, END[1], 0.37), (0.085, 0.37), DARK, "cylinder")
    part(world, (BASE + 0.4, END[1], 0.76), (0.17, 0.205, 0.02), TEAL, name="final_tray")
    paint(root)
    cart = ET.SubElement(world, "body", name="cart_01")
    drive(root, cart)
    for x, color in ((-0.21, "1 .01 1 1"), (0.21, ".01 1 .01 1")):
        part(
            cart,
            (x, 0, 0.681),
            (0.013, 0.155, 0.001),
            color,
            contype="0",
            conaffinity="0",
            mass="0",
        )
    part(cart, (0, 0, 0.15), (0.22, 0.115, 0.075), DARK, mass="6", name="chassis")
    part(cart, (0, 0, 0.234), (0.22, 0.17, 0.009), BLUE, mass="1")
    for x in (-0.14, 0.14):
        for y in (-0.15, 0.15):
            part(
                cart,
                (x, y, 0.085),
                (0.085, 0.029),
                DARK,
                "cylinder",
                euler="1.57079632679 0 0",
                contype="0",
                conaffinity="0",
                mass=".2",
            )
            part(cart, (x, y, 0.4505), (0.016, 0.2075), WHITE, "cylinder", mass=".15")
    part(cart, (0, 0, 0.666), (0.23, 0.18, 0.014), BLUE, name="cart_tray", mass="1")
    props = ET.fromstring(bench(aligned=parked or travel))
    for body in props.findall("worldbody/body"):
        cup = body.get("name") == "cup"
        if cup:
            for wall in list(body.findall("geom"))[1:]:
                wx, wy, _ = wall.attrib["pos"].split()
                dx, dy, _ = wall.attrib["size"].split()
                ET.SubElement(
                    body,
                    "geom",
                    type="box",
                    pos=f"{wx} {wy} .085",
                    euler=wall.attrib["euler"],
                    size=f"{dx} {dy} .0001",
                    rgba="1 0 0 1",
                    contype="0",
                    conaffinity="0",
                    mass="0",
                )
        if parked or travel:
            body.set("pos", numbers((*(END if parked else (0, 0)), 0.6801 if cup else 0.7453)))
        else:
            body.set("pos", f".18 {0.38 if cup else -0.38} {0.6801 if cup else 0.741}")
        world.append(body)
    ET.indent(root)
    return ET.tostring(root, encoding="unicode")


def load(parked: bool = False, travel: bool = False, quality: str = "fast") -> tuple[Any, Any]:
    import mujoco

    model = mujoco.MjModel.from_xml_string(build(parked, travel, quality))
    data = mujoco.MjData(model)
    if parked:
        for name, pos in zip(("cart_x", "cart_y"), END, strict=True):
            data.joint(name).qpos[0] = data.actuator(name).ctrl[0] = pos
    for prefix in ("arm_left__", "arm_right__"):
        data.joint(prefix + "left_finger").qpos[0] = 0.024
        data.joint(prefix + "right_finger").qpos[0] = -0.024
        data.actuator(prefix + "gripper").ctrl[0] = 0.024
    data.joint("waist_yaw_joint").qpos[0] = pi / 2
    data.actuator("waist_yaw_joint").ctrl[0] = pi / 2
    mujoco.mj_forward(model, data)
    return model, data


def trip(quality: str = "fast") -> None:
    import mujoco
    import numpy as np

    m, d = load(travel=True, quality=quality)
    closest = 1
    slip = 0.0
    tray = m.geom("cart_tray").size[:2]
    stand = m.geom("pedestal")
    cart = d.body("cart_01")
    stopped = 0
    for i in range(int((DURATION + 3) / m.opt.timestep)):
        command(d, d.time)
        mujoco.mj_step(m, d)
        if i % 20 == 0:
            delta = cart.xmat.reshape(3, 3).T @ (stand.pos - cart.xpos)
            gap = np.linalg.norm(np.maximum(abs(delta[:2]) - tray, 0)) - stand.size[0]
            closest = min(closest, gap)
            if min(d.body(k).xmat[8] for k in ("peg", "cup")) < 0.995:
                raise RuntimeError("load tilted")
            if d.time > DURATION + 2:
                if any(abs(d.joint(j).qvel[0]) > 0.001 for j in ("cart_x", "cart_y", "cart_yaw")):
                    raise RuntimeError("not settled")
                stopped += 1
            slip = max(
                slip, float(np.linalg.norm(d.body("cup").xpos[:2] - d.body("cart_01").xpos[:2]))
            )
    print("clearance, slip, pose", closest, slip, d.body("cart_01").xpos, d.body("peg").xpos)
    if (
        stopped < 95
        or abs(d.joint("cart_yaw").qpos[0]) > 0.01
        or closest < 0.08
        or slip > 0.015
        or np.linalg.norm(d.body("cart_01").xpos[:2] - END) > 0.005
        or d.body("peg").xpos[2] < 0.74
    ):
        raise RuntimeError("drive check failed")


def check_layouts(quality: str = "fast") -> None:
    import mujoco

    for parked in (False, True):
        model, data = load(parked, quality=quality)
        allowed = (
            {frozenset(("cup", "cart_01")), frozenset(("cup", "peg"))}
            if parked
            else {frozenset(("cup", "world")), frozenset(("peg", "world"))}
        )
        for _ in range(2000):
            mujoco.mj_step(model, data)
            contacts = {
                frozenset(model.body(model.geom_bodyid[g]).name for g in c.geom)
                for c in data.contact
            }
            if contacts - allowed:
                raise RuntimeError(f"Unexpected contact at {data.time}: {contacts - allowed}")
        if contacts != allowed:
            raise RuntimeError(f"Missing support: {allowed - contacts}")
        print(f"parked={parked}: 1 s contact check passed")
    trip(quality)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--parked", action="store_true", help="Start with the assembly on the parked cart"
    )
    parser.add_argument(
        "--xml", action="store_true", help="Print geometry XML (neutral joint pose)"
    )
    parser.add_argument("--check", action="store_true", help="Check both layouts headlessly")
    parser.add_argument(
        "--drive", action="store_true", help="Run a preloaded cart from start to dock"
    )
    parser.add_argument(
        "--quality", choices=QUALITY, default="fast", help="Rendering preset (default: fast)"
    )
    args = parser.parse_args()
    if args.drive and (args.xml or args.parked or args.check):
        parser.error("--drive is a standalone simulation")
    if args.xml:
        xml = ET.fromstring(build(args.parked, quality=args.quality))
        if args.parked:
            cart_body = xml.find(".//body[@name='cart_01']")
            assert cart_body is not None
            cart_body.set("pos", numbers((*END, 0)))
        print(ET.tostring(xml, encoding="unicode"))
    elif args.check:
        check_layouts(args.quality)
    elif args.drive:
        import time

        import mujoco

        from somi.plugins.simulators.mujoco.viewer_support import (
            launch_passive_viewer,
            maybe_reexec_under_mjpython,
        )

        maybe_reexec_under_mjpython(gui=True, script_path=Path(__file__).resolve())
        model, data = load(travel=True, quality=args.quality)
        with launch_passive_viewer(model, data) as viewer:
            with viewer.lock():
                mujoco.mjv_defaultFreeCamera(model, viewer.cam)
            last = time.monotonic()
            pending = 0.0
            while viewer.is_running():
                start = time.monotonic()
                # Preserve every physics step. Bound catch-up after a window stall.
                pending += min(start - last, 0.25)
                last = start
                steps = int(pending / model.opt.timestep)
                pending -= steps * model.opt.timestep
                for _ in range(steps):
                    command(data, data.time)
                    mujoco.mj_step(model, data)
                viewer.sync()
                time.sleep(max(0, 0.016 - time.monotonic() + start))
    else:
        import mujoco.viewer

        model, data = load(args.parked, quality=args.quality)
        mujoco.viewer.launch(model, data)
