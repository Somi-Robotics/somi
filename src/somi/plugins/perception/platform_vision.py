"""Estimate the directed transfer frame from three flat RGB-D fiducials."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from somi.plugins.perception.vision_tabletop.vision import (
    _backproject_many,
    detect_tabletop_objects_from_rgbd,
)

MARKERS = (
    ("origin_dot", -0.108, -0.104, "1 0 1 1"),
    ("axis_dot", 0.108, -0.104, "0 1 1 1"),
    ("key_dot", -0.108, 0.104, "1 1 0 1"),
)


def _platform(frame: dict[str, Any]) -> dict[str, Any]:
    r, g, b = frame["rgb"].astype(np.int16).transpose(2, 0, 1)
    centers = []
    for contrast in (
        np.minimum(r, b) - g,
        np.minimum(g, b) - r - 2 * np.abs(g - b),
        np.minimum(r, g) - b,
    ):
        v, u = np.where(contrast > 75)
        if len(u) < 16:
            raise ValueError("plate.occluded")
        depth = frame["depth"][v, u]
        if not np.isfinite(depth).all() or depth.min() <= 0:
            raise ValueError("plate.depth")
        points = _backproject_many(
            u.astype(float),
            v.astype(float),
            depth.astype(float),
            width=frame["width"],
            height=frame["height"],
            fovy_deg=frame["fovy_deg"],
            cam_pos=frame["cam_pos"],
            cam_mat=frame["cam_mat"],
        )
        center = points.mean(axis=0)
        if np.linalg.norm(points - center, axis=1).max() > 0.017:
            raise ValueError("plate.ambiguous")
        centers.append(center)
    origin, x, y = centers
    ex = x - origin
    ey = y - origin
    if (
        abs(float(np.linalg.norm(ex)) - 0.216) > 0.004
        or abs(float(np.linalg.norm(ey)) - 0.208) > 0.004
        or abs(float(ex @ ey)) > 0.001
        or ex[0] * ey[1] - ex[1] * ey[0] < 0
        or max(abs(ex[2]), abs(ey[2])) > 0.003
    ):
        raise ValueError("plate.identity")
    center = (x + y) / 2
    center[2] -= 0.001
    return dict(
        subject="transfer_plate",
        point=center.tolist(),
        yaw_rad=math.atan2(ex[1], ex[0]),
        calibration="top-rig/v1",
        tick=frame["tick"],
        sampled_ns=frame["sampled_ns"],
        domain=frame["domain"],
    )


def detect_platform(frame: dict[str, Any]) -> dict[str, Any]:
    result = detect_tabletop_objects_from_rgbd(frame)
    if frame["camera"] == "top_cam":
        # The yellow dot belongs to this fixture, not a tabletop cup.
        result["objects"].pop("yellow_cup", None)
        try:
            result["platform"] = _platform(frame)
        except ValueError as exc:
            result["platform_error"] = str(exc)
    return result
