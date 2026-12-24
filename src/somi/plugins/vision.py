"""Pure-vision RGB-D tabletop object detector (zero ground-truth coordinates)."""

from __future__ import annotations

import math
from typing import Any

import numpy as np


def _backproject(
    u: float,
    v: float,
    depth_m: float,
    *,
    width: int,
    height: int,
    fovy_deg: float,
    cam_pos: np.ndarray[Any, np.dtype[np.float64]],
    cam_mat: np.ndarray[Any, np.dtype[np.float64]],
) -> list[float]:
    """Back-project pixel ``(u, v)`` + depth (m) into ``base_link`` 3D coordinates."""
    fy = (height / 2.0) / math.tan(math.radians(fovy_deg) / 2.0)
    fx = fy
    cx = (width - 1) / 2.0
    cy = (height - 1) / 2.0
    p_cam = np.array(
        [(u - cx) * depth_m / fx, -(v - cy) * depth_m / fy, -depth_m],
        dtype=np.float64,
    )
    p_world = cam_pos + cam_mat @ p_cam
    return [round(float(val), 4) for val in p_world]


def detect_tabletop_objects_from_rgbd(rgbd: dict[str, Any]) -> dict[str, Any]:
    """Segment tabletop objects purely from RGB + depth pixels.

    Returns estimated 3D object centers in ``base_link`` frame (meters).
    """
    rgb = np.asarray(rgbd["rgb"], dtype=np.int16)
    depth = np.asarray(rgbd["depth"], dtype=np.float64)
    r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    camera = str(rgbd.get("camera", "top_cam"))
    if camera == "top_cam":
        # Ignore overhead robot arm links high above the table
        cam_z = float(rgbd["cam_pos"][2])
        valid = depth > (cam_z - 0.18)
    else:
        valid = depth > 0.05

    masks = {
        "red_cube": valid & (r > 150) & (r - g > 60) & (r - b > 60),
        "blue_cube": valid & (b > 140) & (b - r > 50) & (b > g),
        "yellow_cup": valid & (r > 160) & (g > 130) & (r - b > 80) & (g - b > 60),
        "tray": valid & (g > 110) & (g - r > 35) & (g - b > 20),
    }

    objects: dict[str, Any] = {}
    for name, mask in masks.items():
        ys, xs = np.nonzero(mask)
        if len(xs) < 10:
            continue
        u = float(np.mean(xs))
        v = float(np.mean(ys))
        d = float(np.median(depth[ys, xs]))
        top_pos = _backproject(
            u,
            v,
            d,
            width=int(rgbd["width"]),
            height=int(rgbd["height"]),
            fovy_deg=float(rgbd["fovy_deg"]),
            cam_pos=rgbd["cam_pos"],
            cam_mat=rgbd["cam_mat"],
        )
        # Estimate physical bounding-box width/depth from pixel extent at depth d
        p_min = _backproject(
            float(np.min(xs)),
            float(np.max(ys)),
            d,
            width=int(rgbd["width"]),
            height=int(rgbd["height"]),
            fovy_deg=float(rgbd["fovy_deg"]),
            cam_pos=rgbd["cam_pos"],
            cam_mat=rgbd["cam_mat"],
        )
        p_max = _backproject(
            float(np.max(xs)),
            float(np.min(ys)),
            d,
            width=int(rgbd["width"]),
            height=int(rgbd["height"]),
            fovy_deg=float(rgbd["fovy_deg"]),
            cam_pos=rgbd["cam_pos"],
            cam_mat=rgbd["cam_mat"],
        )
        size_m = [
            round(abs(p_max[0] - p_min[0]), 4),
            round(abs(p_max[1] - p_min[1]), 4),
            round(max(0.005, top_pos[2]), 4),
        ]
        # For tabletop objects, center is ~top_z/2; if stacked (top_z > 0.08m),
        # estimate grasp center ~2.5cm below the observed top surface instead of top_z/2.
        stacked = top_pos[2] > 0.08
        center_z = round(
            max(0.005, (top_pos[2] - 0.025) if stacked else (top_pos[2] / 2.0)),
            4,
        )
        objects[name] = {
            "pos_m": [top_pos[0], top_pos[1], center_z],
            "size_m": size_m,
            "top_z_m": top_pos[2],
            "stacked_hint": stacked,
            "pixel_count": len(xs),
            "frame": "base_link",
            "source": "rgbd_vision",
        }
    return {
        "objects": objects,
        "camera": camera,
        "frame_axes": "+x=right, -x=left, +y=up/back, -y=down/front, +z=up",
    }
