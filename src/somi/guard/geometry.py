"""Geometric predicates shared by local and coordinated motion checks."""

import math
from collections.abc import Sequence


def segment_intersects_box(
    start: Sequence[float],
    end: Sequence[float],
    minimum: Sequence[float],
    maximum: Sequence[float],
) -> bool:
    """Intersect the closed segment with three closed slabs. Unknown geometry blocks."""
    if any(len(point) != 3 for point in (start, end, minimum, maximum)):
        return True
    low, high = 0.0, 1.0
    intersects = True
    for x, y, lower, upper in zip(start, end, minimum, maximum, strict=True):
        delta = y - x
        if lower > upper or not all(map(math.isfinite, (x, y, lower, upper, delta))):
            return True
        if delta == 0:
            if not lower <= x <= upper:
                intersects = False
            continue
        a, b = sorted(((lower - x) / delta, (upper - x) / delta))
        low, high = max(low, a), min(high, b)
    return intersects and low <= high
