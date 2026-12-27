"""Frame-labelled quantities, expressed in metres."""

from pydantic import BaseModel, ConfigDict

from somi.contracts.observation import XYZ


class Point(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        allow_inf_nan=False,
        str_min_length=1,
        str_strip_whitespace=True,
    )
    frame: str
    xyz: XYZ


class Displacement(BaseModel):
    model_config = Point.model_config
    axes: str
    delta: XYZ
