"""Safety charter model (``somi.charter/v1``)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from somi.core.schema import VersionedModel
from somi.core.units import Quantity, Unit

DataLevel = Literal["raw", "derived", "semantic"]


class AxisLimit(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    min: float
    max: float
    unit: Unit = Unit.METER

    @model_validator(mode="after")
    def _check_bounds(self) -> AxisLimit:
        if self.min > self.max:
            raise ValueError(f"axis min {self.min} > max {self.max}")
        return self

    def min_si(self) -> float:
        return Quantity(value=self.min, unit=self.unit).to_si().value

    def max_si(self) -> float:
        return Quantity(value=self.max, unit=self.unit).to_si().value


class WorkspaceBounds(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    frame: str = "base_link"
    x: AxisLimit
    y: AxisLimit
    z: AxisLimit


class ForbiddenZone(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    frame: str = "base_link"
    x: AxisLimit
    y: AxisLimit
    z: AxisLimit

    def contains(self, x: float, y: float, z: float) -> bool:
        return (
            self.x.min_si() <= x <= self.x.max_si()
            and self.y.min_si() <= y <= self.y.max_si()
            and self.z.min_si() <= z <= self.z.max_si()
        )


class MotionLimits(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    max_speed_scale: float = Field(default=0.5, gt=0.0, le=1.0)
    max_gripper_force: Quantity = Field(
        default_factory=lambda: Quantity(value=40.0, unit=Unit.NEWTON)
    )


class PrivacyPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    default_data_level: DataLevel = "semantic"


class Charter(VersionedModel):
    """Human-readable safety & privacy charter (``charter.yaml``)."""

    SCHEMA_KIND = "charter"
    SCHEMA_MAJOR = 1

    workspace: WorkspaceBounds
    limits: MotionLimits = Field(default_factory=MotionLimits)
    forbidden_zones: list[ForbiddenZone] = Field(default_factory=list)
    privacy: PrivacyPolicy = Field(default_factory=PrivacyPolicy)

    @classmethod
    def from_yaml(cls, path: Path) -> Charter:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls.model_validate(raw)
