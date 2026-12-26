"""Pure-vision RGB-D tabletop and mid-air object detector (zero ground-truth coords)."""

from __future__ import annotations

import math
from typing import Any

import numpy as np


def _fold_half_pi(rad: float) -> float:
    """Fold an undirected symmetric axis angle into (-pi/2, pi/2]."""
    wrapped = math.atan2(math.sin(rad), math.cos(rad))
    if wrapped <= -math.pi / 2.0:
        wrapped += math.pi
    elif wrapped > math.pi / 2.0:
        wrapped -= math.pi
    return wrapped


def _backproject_many(
    us: np.ndarray[Any, np.dtype[np.float64]],
    vs: np.ndarray[Any, np.dtype[np.float64]],
    depths_m: np.ndarray[Any, np.dtype[np.float64]],
    *,
    width: int,
    height: int,
    fovy_deg: float,
    cam_pos: np.ndarray[Any, np.dtype[np.float64]],
    cam_mat: np.ndarray[Any, np.dtype[np.float64]],
) -> np.ndarray[Any, np.dtype[np.float64]]:
    """Vectorized back-projection of pixels ``(u, v)`` + depth (m) into ``base_link``."""
    fy = (height / 2.0) / math.tan(math.radians(fovy_deg) / 2.0)
    fx = fy
    cx = (width - 1) / 2.0
    cy = (height - 1) / 2.0
    p_cam = np.stack(
        [(us - cx) * depths_m / fx, -(vs - cy) * depths_m / fy, -depths_m],
        axis=1,
    )
    return np.asarray(cam_pos + (p_cam @ cam_mat.T), dtype=np.float64)


def _estimate_horizontal_yaw(pts: np.ndarray[Any, np.dtype[np.float64]]) -> tuple[float, float]:
    """Return ``(yaw_rad, grasp_yaw_rad)`` in ``(-pi/2, pi/2]`` from 2D XY PCA."""
    if pts.shape[0] < 3:
        return 0.0, 0.0
    xy = pts[:, :2]
    centered = xy - xy.mean(axis=0, keepdims=True)
    cov = np.cov(centered.T)
    if cov.shape != (2, 2) or not np.all(np.isfinite(cov)):
        return 0.0, 0.0
    vals, vecs = np.linalg.eigh(cov)
    if float(vals[1]) < 1e-8:
        return 0.0, 0.0
    major = vecs[:, 1]
    yaw = _fold_half_pi(math.atan2(float(major[1]), float(major[0])))
    grasp_yaw = _fold_half_pi(yaw + math.pi / 2.0)
    return round(yaw, 4), round(grasp_yaw, 4)


def _tray_yaw(pts: np.ndarray[Any, np.dtype[np.float64]]) -> float:
    """Fit the visible tray perimeter. PCA is degenerate for a square."""
    x, y = pts[:, 0], pts[:, 1]

    def area(deg: int) -> float:
        angle = math.radians(deg)
        c, s = math.cos(angle), math.sin(angle)
        return float(np.ptp(x * c + y * s) * np.ptp(y * c - x * s))

    return math.radians(min(range(-45, 45), key=area))


def detect_tabletop_objects_from_rgbd(rgbd: dict[str, Any]) -> dict[str, Any]:
    """Segment tabletop and mid-air objects purely from RGB + depth pixels.

    Returns estimated 3D object centers, bounding boxes, and PCA horizontal
    orientations in ``base_link`` frame (meters / radians).
    """
    rgb = np.asarray(rgbd["rgb"], dtype=np.int16)
    depth = np.asarray(rgbd["depth"], dtype=np.float64)
    r, g, b = rgb[:, :, 0], rgb[:, :, 1], rgb[:, :, 2]
    camera = str(rgbd.get("camera", "top_cam"))
    if camera == "top_cam":
        cam_z = float(rgbd["cam_pos"][2])
        valid = depth > (cam_z - 0.45)
        tabletop_valid = depth > (cam_z - 0.18)
        midair_blue = valid & (~tabletop_valid) & (b > 150) & (b - r > 75) & (b - g > 40)
        blue_mask = (tabletop_valid & (b > 140) & (b - r > 50) & (b > g)) | midair_blue
    else:
        valid = depth > 0.05
        blue_mask = valid & (b > 140) & (b - r > 50) & (b > g)

    masks = {
        "red_cube": valid & (r > 150) & (r - g > 60) & (r - b > 60),
        "blue_cube": blue_mask,
        "yellow_cup": valid & (r > 160) & (g > 130) & (r - b > 80) & (g - b > 60),
        "tray": valid & (g > 110) & (g - r > 35) & (g - b > 20),
    }

    width = int(rgbd["width"])
    height = int(rgbd["height"])
    fovy_deg = float(rgbd["fovy_deg"])
    cam_pos = np.asarray(rgbd["cam_pos"], dtype=np.float64)
    cam_mat = np.asarray(rgbd["cam_mat"], dtype=np.float64)

    objects: dict[str, Any] = {}
    for name, mask in masks.items():
        ys, xs = np.nonzero(mask)
        if len(xs) < 10:
            continue
        ds = depth[ys, xs]
        pts = _backproject_many(
            xs.astype(np.float64),
            ys.astype(np.float64),
            ds,
            width=width,
            height=height,
            fovy_deg=fovy_deg,
            cam_pos=cam_pos,
            cam_mat=cam_mat,
        )
        p_min = pts.min(axis=0)
        p_max = pts.max(axis=0)
        med_d = float(np.median(ds))
        top_pos = _backproject_many(
            np.array([float(np.mean(xs))], dtype=np.float64),
            np.array([float(np.mean(ys))], dtype=np.float64),
            np.array([med_d], dtype=np.float64),
            width=width,
            height=height,
            fovy_deg=fovy_deg,
            cam_pos=cam_pos,
            cam_mat=cam_mat,
        )[0]
        top_z = round(float(top_pos[2]), 4)
        size_m = [
            round(float(p_max[0] - p_min[0]), 4),
            round(float(p_max[1] - p_min[1]), 4),
            round(max(0.005, top_z), 4),
        ]
        yaw_rad, grasp_yaw_rad = _estimate_horizontal_yaw(pts)
        if name == "tray" and camera == "top_cam":
            # A gripper or pedestal can hide one side of the tray and bias pixel means.
            top_pos[:2] = (p_min[:2] + p_max[:2]) / 2
            yaw_rad = round(_tray_yaw(pts), 4)
            grasp_yaw_rad = round(_fold_half_pi(yaw_rad + math.pi / 2), 4)
        # For tabletop objects, center is ~top_z/2; if stacked or held in mid-air (top_z > 0.08m),
        # estimate grasp center ~2.5cm below the observed top surface instead of top_z/2.
        stacked = top_z > 0.08
        center_z = round(
            max(0.005, (top_z - 0.025) if stacked else (top_z / 2.0)),
            4,
        )
        objects[name] = {
            "pos_m": [round(float(top_pos[0]), 4), round(float(top_pos[1]), 4), center_z],
            "bbox_min_m": [round(float(v), 4) for v in p_min],
            "bbox_max_m": [round(float(v), 4) for v in p_max],
            "size_m": size_m,
            "top_z_m": top_z,
            "yaw_rad": yaw_rad,
            "grasp_yaw_rad": grasp_yaw_rad,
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
