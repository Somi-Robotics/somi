"""Host-stamped samples from a trusted, bounded, read-only adapter."""

from typing import Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


class HardwareSample(BaseModel):
    model_config = ConfigDict(
        strict=True,
        frozen=True,
        extra="forbid",
        allow_inf_nan=False,
        str_min_length=1,
        revalidate_instances="always",
    )
    robot_id: str
    embodiment_id: str
    session_id: str
    seq: int = Field(ge=0)
    received_ns: int = Field(ge=0)
    frame: Literal["base_link"]
    position_m: tuple[float, float, float]
    joints_rad: tuple[float, ...] = Field(min_length=1)
    estop: bool
    interlock: bool
    watchdog_ok: bool
    drives_enabled: bool


class HardwareReader(Protocol):
    def read(self) -> HardwareSample:
        """Return the latest buffered sample without blocking, or raise."""
        ...

    def close(self) -> None: ...
