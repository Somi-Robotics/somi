"""Single-frame perception contract. No driver handle is supplied to detectors."""

from collections.abc import Callable
from typing import Any

RGBDDetector = Callable[[dict[str, Any]], dict[str, Any]]
