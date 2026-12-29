"""Local operator data. No model input, network reads or actuator calls."""

from __future__ import annotations

import math
from collections.abc import Callable
from time import monotonic
from typing import Any

from somi.contracts.driver import RobotBackend
from somi.contracts.view import Signal


def read_signals(backend: RobotBackend, specs: tuple[Signal, ...]) -> dict[str, Any]:
    policy = backend.signal_access
    data: dict[str, Any] = dict(
        body=backend.embodiment_id,
        cameras=list(backend.camera_access.allowed) if backend.camera_access else [],
        signals=list(policy.allowed) if policy else [],
        groups=list(policy.installed) if policy else [],
    )
    try:
        state = backend.display_state()
        if isinstance(state.get("station"), str):
            data["station"] = state["station"]
        grip = state.get("gripper")
        if isinstance(grip, dict) and "holding_object" in grip:
            data["holding"] = grip["holding_object"]
        for spec in specs:
            if spec.field in data or spec.field in ("__proto__", "constructor"):
                continue
            value: Any = state.get(spec.group)
            if spec.key:
                value = value.get(spec.key) if isinstance(value, dict) else None
            values = value if isinstance(value, (list, tuple)) else [value]
            valid = 0 < len(values) <= 256 and all(
                type(v) in (int, float) and math.isfinite(v * spec.scale) for v in values
            )
            data[spec.field] = value if valid else None
    except Exception:
        data["unavailable"] = True
    return data


class TelemetryOnly:
    """No fake camera or replay when the device has no simulation clock."""

    failed = False

    def __init__(self, sample: Callable[[], dict[str, Any]]):
        self.sample = sample
        self.cameras: set[str] = set()
        self.origin = monotonic()

    def start(self) -> None:
        pass

    def close(self) -> None:
        pass

    def seek(self, tick: object) -> Any:
        raise ValueError("Replay unavailable")

    def get(
        self, name: str, view: object = None, at: int | None = None
    ) -> tuple[int, bytes] | None:
        raise ValueError("No camera")

    def snapshot(self) -> dict[str, Any]:
        elapsed = monotonic() - self.origin
        tick = int(elapsed * 1000)
        return dict(
            timeline=dict(first=tick, last=tick, stride=1, dt=0.001),
            tick=tick,
            sim_time=elapsed,
            robots=self.sample(),
        )
