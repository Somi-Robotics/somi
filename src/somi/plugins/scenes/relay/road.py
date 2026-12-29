"""Relay lane and a time-based planar drive. All distances in metres."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from math import atan2, cos, sin
from typing import Any

END = (2.1, 0.84)
BASE = END[0] + 0.53
DURATION = 14.0


def ease(t: float) -> float:
    t = min(1.0, max(0.0, t))
    return t**3 * (10 - 15 * t + 6 * t * t)


def lane(x: float) -> tuple[float, float]:
    u = min(1.0, max(0.0, (x - 0.32) / (END[0] - 0.64)))
    return END[1] * ease(u), atan2(END[1] * 30 * u * u * (1 - u) ** 2, END[0] - 0.64)


def pose(t: float) -> tuple[float, float, float]:
    x = END[0] * ease((t - 1) / DURATION)
    return x, *lane(x)


def stripe(
    groups: dict[str, tuple[list[float], list[int]]],
    a: Any,
    b: Any,
    width: float = 0.018,
    color: str = ".99 .74 .09 1",
) -> None:
    # Batch the non-contact markings by colour. Each stripe is a closed prism.
    vertices, faces = groups.setdefault(color, ([], []))
    dx, dy = b[0] - a[0], b[1] - a[1]
    scale = width / (2 * (dx * dx + dy * dy) ** 0.5)
    u, v = -dy * scale, dx * scale
    start = len(vertices) // 3
    for z in (0, 0.0008):
        for (x, y), sign in ((a, -1), (b, -1), (b, 1), (a, 1)):
            vertices.extend((x + sign * u, y + sign * v, z))
    for i, j, k, last in (
        (3, 2, 1, 0),
        (4, 5, 6, 7),
        (0, 1, 5, 4),
        (1, 2, 6, 5),
        (2, 3, 7, 6),
        (3, 0, 4, 7),
    ):
        faces.extend(start + idx for idx in (i, j, k, i, k, last))


def paint(root: Any) -> None:
    groups: dict[str, tuple[list[float], list[int]]] = {}
    for x, y in [(0, 0), END]:
        for s in (-1, 1):
            stripe(groups, (x - 0.29, y + s * 0.26), (x + 0.29, y + s * 0.26), 0.026)
            stripe(groups, (x + s * 0.29, y - 0.26), (x + s * 0.29, y + 0.26), 0.026)
            for i in range(4):
                xx = x - 0.22 + i * 0.125
                stripe(groups, (xx, y + s * 0.36), (xx + 0.068, y + s * 0.293), 0.032)
    for side in (-1, 0, 1):
        prev = None
        for i in range(81):
            x = 0.29 + (END[0] - 0.58) * i / 80
            y, a = lane(x)
            p = (x - side * 0.26 * sin(a), y + side * 0.26 * cos(a))
            if prev and (side or i % 8 < 4):
                stripe(groups, prev, p) if side else stripe(groups, prev, p, 0.013, ".88 .91 .95 1")
            prev = p

    for index, (color, (vertices, faces)) in enumerate(groups.items()):
        name = f"road_paint_{index}"
        ET.SubElement(
            root.find("asset"),
            "mesh",
            name=name,
            vertex=" ".join(map(str, vertices)),
            face=" ".join(map(str, faces)),
        )
        ET.SubElement(
            root.find("worldbody"),
            "geom",
            type="mesh",
            mesh=name,
            rgba=color,
            contype="0",
            conaffinity="0",
            mass="0",
        )


def drive(root: Any, cart: Any) -> None:
    for name, kind, axis in (
        ("x", "slide", "1 0 0"),
        ("y", "slide", "0 1 0"),
        ("yaw", "hinge", "0 0 1"),
    ):
        name = "cart_" + name
        ET.SubElement(cart, "joint", name=name, type=kind, axis=axis)
        ET.SubElement(
            root.find("actuator"),
            "position",
            name=name,
            joint=name,
            kp="12000" if kind == "slide" else "600",
            dampratio="1",
        )


def command(data: Any, t: float) -> None:
    for name, target in zip(("cart_x", "cart_y", "cart_yaw"), pose(t), strict=True):
        data.actuator(name).ctrl[0] = target
