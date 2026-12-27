"""Plan opposite-end grasps in each camera's local base frame."""

from dataclasses import dataclass
from math import cos, isfinite, sin
from typing import Any

from somi.core.errors import PluginError


@dataclass(frozen=True)
class Jaw:
    pad_half: float
    housing_half: float
    opening: float

    @classmethod
    def measure(cls, state: dict[str, Any], opening: float | None) -> "Jaw":
        bounds = state["gripper"]["collision_bounds_pinch"]

        def radius(link: str) -> float:
            return max(abs(float(bounds[link][side][2])) for side in ("min_m", "max_m"))

        return cls(
            max(radius(side + "_finger_link") for side in ("left", "right")),
            max(radius("gripper_link"), radius("gripper_prop_link")),
            opening or 0,
        )


@dataclass(frozen=True)
class OpposedGrasp:
    length: float
    width: float
    left_offset: float
    right_offset: float
    clearance: float
    revision: str = "opposed/v1"

    @classmethod
    def plan(cls, length: float, width: float, left: Jaw, right: Jaw) -> "OpposedGrasp":
        if not all(
            isfinite(x) and x > 0
            for x in (
                length,
                width,
                left.opening,
                right.opening,
                left.pad_half,
                right.pad_half,
                left.housing_half,
                right.housing_half,
            )
        ):
            raise PluginError("Missing block or jaw geometry")
        if width + 0.01 > min(left.opening, right.opening):
            raise PluginError("Insufficient jaw opening")
        # Keep both pad footprints inside the block with extra margin for the occluded end.
        a = length / 2 - left.pad_half - 0.0035
        b = length / 2 - right.pad_half - 0.0055
        gap = (
            a + b - max(left.housing_half, left.pad_half) - max(right.housing_half, right.pad_half)
        )
        if min(a, b) <= 0 or gap < 0.010 or length <= width:
            raise PluginError("Insufficient space for opposite grippers")
        return cls(length, width, a, b, gap)

    def target(self, detection: dict[str, Any], *, receiver: bool) -> tuple[float, float]:
        yaw = detection["yaw_rad"]
        if not isfinite(yaw) or abs(yaw) > 0.5:
            raise PluginError("Unexpected block orientation")
        x, y = detection["axis_center_m"]
        visible = detection["axis_size_m"][0]
        if (
            not all(isfinite(v) for v in (x, y, visible))
            or not self.length * 0.45 <= visible <= self.length + 0.012
        ):
            raise PluginError("Uncertain block extent")
        # Receiver sees a partial silhouette. Anchor to the exposed end.
        offset = (
            visible / 2 - (self.length / 2 - self.right_offset) if receiver else -self.left_offset
        )
        return x + offset * cos(yaw), y + offset * sin(yaw)
