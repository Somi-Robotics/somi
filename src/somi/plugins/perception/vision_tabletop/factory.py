"""Bind a frame detector to one robot's camera."""

from collections.abc import Callable
from typing import Any

from somi.contracts.perception import RGBDDetector
from somi.core.errors import ConfigError
from somi.core.extensions.lifecycle import Handlers


def build(
    *, capture: Callable[..., dict[str, Any]], detector: RGBDDetector | None = None
) -> Handlers:
    if detector is None:
        from somi.plugins.perception.vision_tabletop.vision import detect_tabletop_objects_from_rgbd

        detector = detect_tabletop_objects_from_rgbd
    if not callable(detector) or not callable(capture):
        raise ConfigError("Vision requires an RGB-D camera and callable detector")

    def detect(args: dict[str, Any]) -> dict[str, Any]:
        return detector(capture(camera=args.get("camera", "top_cam")))

    return {"detect_objects_vision": detect}
