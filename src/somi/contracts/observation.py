"""Evidence carried between trusted adapters. Coordinates are metres."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

XYZ = tuple[float, float, float]
Relation = Literal[
    "held_by", "supported_by", "inside", "inserted_into", "attached_to", "observed_by"
]


class Observation(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        allow_inf_nan=False,
        str_min_length=1,
        str_strip_whitespace=True,
    )
    observation_id: str | None = None
    task_id: str | None = None
    run_id: str | None = None
    yaw_rad: float | None = None
    clock_error_ns: int = Field(default=0, ge=0)
    world: str
    observer: str
    subject: str
    sensor: str
    frame: str
    domain: str
    sequence: int = Field(ge=0)
    sampled_ns: int = Field(ge=0)
    ttl_ns: int = Field(gt=0)
    tick: int | None = Field(default=None, ge=0)
    body_seq: int = Field(ge=0)
    calibration: str
    error_m: float | None = Field(ge=0)
    point: XYZ
    relation: tuple[Relation, str, bool] | None = None


class Evidence(BaseModel):
    model_config = ConfigDict(frozen=True)
    observation: Observation
    received_ns: int
    grant: int
