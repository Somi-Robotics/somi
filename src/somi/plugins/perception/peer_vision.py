"""Estimate a marked gripper pose from one local RGB-D frame, without scene IDs."""

from __future__ import annotations

from math import atan2
from typing import Any

import numpy as np

from somi.plugins.perception.vision_tabletop.vision import _backproject_many

Array = np.ndarray[Any, Any]
# Non-collinear fiducials in gripper_link. Pinch is 100 mm down its X axis.
MARKERS = (
    ("pink", (0.0, -0.035, 0.070), "1 0 1 1"),
    ("cyan", (0.0, 0.035, 0.070), "0 1 1 1"),
    ("yellow", (0.0, 0.0, 0.105), "1 1 0 1"),
)
RADIUS = 0.007
SUBJECT = "arm_right/pinch"
CALIBRATION = "wrist-rig/v1"


def _center(frame: dict[str, Any], mask: Array) -> Array:
    v, u = np.where(mask)
    if len(v) < 20:
        raise ValueError("missing_marker")
    d = frame["depth"][v, u].astype(float)
    if not np.isfinite(d).all() or d.min() <= 0:
        raise ValueError("missing_depth")
    points = _backproject_many(
        u.astype(float),
        v.astype(float),
        d,
        width=frame["width"],
        height=frame["height"],
        fovy_deg=frame["fovy_deg"],
        cam_pos=frame["cam_pos"],
        cam_mat=frame["cam_mat"],
    )
    # Fit the surface of a sphere. Never treat visible-side depth as its center.
    mean = points.mean(axis=0)
    offset = points - mean
    center, _, rank, _ = np.linalg.lstsq(
        2 * offset, np.sum(offset**2, axis=1) - np.mean(np.sum(offset**2, axis=1)), rcond=None
    )
    residual = np.abs(np.linalg.norm(offset - center, axis=1) - RADIUS)
    if rank != 3 or not np.isfinite(residual).all() or residual.max() > 0.001:
        raise ValueError("ambiguous_marker")
    return np.asarray(mean + center)


def detect_gripper(frame: dict[str, Any]) -> dict[str, Any]:
    if frame["camera"] != "wrist_cam":
        raise ValueError("wrist_camera_required")
    r, g, b = frame["rgb"].astype(np.int16).transpose(2, 0, 1)
    try:
        markers = np.array(
            [
                _center(frame, contrast > 70)
                for contrast in (np.minimum(r, b) - g, np.minimum(g, b) - r, np.minimum(r, g) - b)
            ]
        )
        # Proper rotation only. Reject inconsistent marker geometry.
        design = np.array([point for _, point, _ in MARKERS])
        x = design - design.mean(axis=0)
        y = markers - markers.mean(axis=0)
        u, _, vt = np.linalg.svd(x.T @ y)
        rotation = u @ np.diag([1, 1, np.linalg.det(u @ vt)]) @ vt
        if np.linalg.norm(x @ rotation - y, axis=1).max() > 0.001 or rotation[0, 2] > -0.98:
            raise ValueError("invalid_rig")
        pinch = (np.array([0.10, 0.0, 0.0]) - design.mean(axis=0)) @ rotation + markers.mean(axis=0)
    except (ValueError, np.linalg.LinAlgError) as exc:
        return {"observed": False, "reason": str(exc)}
    return {
        "observed": True,
        "subject": SUBJECT,
        "sensor": frame["camera"],
        "frame": "arm_left/base_link",
        "calibration": CALIBRATION,
        "point": pinch.tolist(),
        "yaw_rad": atan2(rotation[1, 1], rotation[1, 0]),
        "tick": frame["tick"],
        "sampled_ns": frame["sampled_ns"],
        "domain": frame["domain"],
    }


def inspect_frame(frame: dict[str, Any]) -> dict[str, Any]:
    """Run the optical negative controls locally. Only measurements leave the arm."""
    result = detect_gripper(frame)
    if not result["observed"]:
        return result
    rgb = frame["rgb"]
    duplicate = rgb.copy()
    # A second patch of the same colour cannot count as a second independent view.
    duplicate[2:12, 2:12] = [255, 0, 255]
    probes = {
        "occluded": dict(frame, rgb=np.zeros_like(rgb)),
        "duplicate_marker": dict(frame, rgb=duplicate),
        "missing_depth": dict(frame, depth=np.zeros_like(frame["depth"])),
    }
    result["optical_controls"] = {
        name: detect_gripper(probe).get("reason", "accepted") for name, probe in probes.items()
    }
    return result
