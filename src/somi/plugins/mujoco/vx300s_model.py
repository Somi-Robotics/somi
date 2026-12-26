"""ViperX model geometry and standalone MJCF assembly."""

import math
import xml.etree.ElementTree as ET
from pathlib import Path

from somi.core.errors import ConfigError
from somi.core.resources import VENDOR_DIR

VX300S_VENDOR_XML = VENDOR_DIR / "trossen_vx300s" / "vx300s.xml"
BASE_POS = (0.0, -0.18, 0.0)


def _build_vx300s_tabletop_xml(vendor_xml: Path) -> str:
    """Build a tabletop pick-and-place MJCF from the unmodified Menagerie vx300s model."""
    if not vendor_xml.exists():
        raise ConfigError(
            "Missing VX300S XML. Run: somi asset fetch vx300s",
            path=str(vendor_xml),
        )

    root = ET.parse(vendor_xml).getroot()
    kf = root.find("keyframe")
    if kf is not None:
        root.remove(kf)

    compiler = root.find("compiler")
    if compiler is not None:
        compiler.attrib.pop("meshdir", None)
        compiler.attrib.pop("texturedir", None)

    assets = root.find("asset")
    if assets is None:
        assets = ET.SubElement(root, "asset")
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
        texrepeat="6 6",
        reflectance="0.08",
    )

    option = root.find("option")
    if option is None:
        option = ET.SubElement(root, "option")
    option.set("timestep", "0.002")
    option.set("gravity", "0 0 -9.81")
    option.set("integrator", "implicitfast")

    ET.SubElement(root, "statistic", center="0.0 0.14 0.16", extent="0.95")
    visual = root.find("visual")
    if visual is None:
        visual = ET.SubElement(root, "visual")
    ET.SubElement(
        visual,
        "global",
        offwidth="960",
        offheight="720",
        azimuth="90",
        elevation="-35",
        fovy="45",
    )
    ET.SubElement(visual, "quality", shadowsize="512", offsamples="0")
    ET.SubElement(visual, "headlight", diffuse="0.7 0.7 0.7", ambient="0.32 0.32 0.32")

    world = root.find("worldbody")
    if world is None:
        raise ConfigError("Invalid vx300s MJCF: missing <worldbody>", path=str(vendor_xml))

    base = world.find("body")
    if base is None:
        raise ConfigError("Invalid vx300s MJCF: missing arm base <body>", path=str(vendor_xml))
    base.set("pos", f"{BASE_POS[0]} {BASE_POS[1]} {BASE_POS[2]}")
    base.set("euler", f"0 0 {math.pi / 2:.11f}")

    # First-person wrist camera looking along gripper local +X (toward pinch site).
    gripper_body = base.find(".//body[@name='gripper_link']")
    if gripper_body is not None:
        ET.SubElement(
            gripper_body,
            "camera",
            name="wrist_cam",
            pos="0.02 0 0.045",
            xyaxes="0 -1 0 0 0 1",
            fovy="62",
        )

    ET.SubElement(
        world,
        "light",
        pos="0 0 2.2",
        dir="0 0 -1",
        directional="true",
        castshadow="false",
    )
    ET.SubElement(
        world, "camera", name="overview", pos="0.0 -1.05 0.78", xyaxes="1 0 0 0 0.62 0.78"
    )
    ET.SubElement(
        world, "camera", name="top_cam", pos="0.0 0.0 1.25", xyaxes="1 0 0 0 1 0", fovy="52"
    )
    ET.SubElement(
        world,
        "camera",
        name="side_cam",
        pos="0.0 -0.85 0.45",
        xyaxes="1 0 0 0 0.45 0.89",
        fovy="52",
    )

    ET.SubElement(
        world,
        "geom",
        name="table",
        type="plane",
        pos="0 0 0",
        size="1.2 1.2 0.05",
        material="table_mat",
        condim="4",
        friction="1.5 0.01 0.001",
    )

    tray = ET.SubElement(world, "body", name="tray", pos="-0.25 0.22 0.005")
    ET.SubElement(
        tray, "geom", name="tray_base", type="box", size="0.10 0.10 0.005", rgba="0.18 0.65 0.35 1"
    )

    divider = ET.SubElement(world, "body", name="divider", pos="0.0 0.25 0.03")
    ET.SubElement(
        divider,
        "geom",
        name="divider_geom",
        type="box",
        size="0.015 0.10 0.03",
        rgba="0.45 0.45 0.48 1",
    )

    for bname, bpos, btype, bsize, bmass, brgba in (
        ("red_cube", "0.25 0.20 0.025", "box", "0.025 0.025 0.025", "0.05", "0.88 0.22 0.22 1"),
        ("blue_cube", "0.28 0.02 0.025", "box", "0.025 0.025 0.025", "0.05", "0.12 0.30 0.92 1"),
        ("yellow_cup", "0.18 0.34 0.035", "cylinder", "0.024 0.035", "0.06", "0.95 0.80 0.12 1"),
    ):
        obj = ET.SubElement(world, "body", name=bname, pos=bpos)
        ET.SubElement(obj, "freejoint", name=f"{bname}_joint")
        ET.SubElement(
            obj,
            "geom",
            name=f"{bname}_geom",
            type=btype,
            size=bsize,
            mass=bmass,
            rgba=brgba,
            condim="4",
            friction="2.0 0.01 0.001",
        )

    return ET.tostring(root, encoding="unicode")
