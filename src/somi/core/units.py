"""Physical quantities with explicit units and reference frames.

Bare numbers for physical quantities are forbidden across Somi interfaces.
All values are stored internally in SI base units.
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict


class Unit(str, Enum):
    """Supported units. Values are canonical symbols."""

    METER = "m"
    MILLIMETER = "mm"
    RADIAN = "rad"
    DEGREE = "deg"
    SECOND = "s"
    NEWTON = "N"
    NEWTON_METER = "N*m"
    KILOGRAM = "kg"
    METER_PER_SECOND = "m/s"
    RADIAN_PER_SECOND = "rad/s"
    PASCAL = "Pa"
    RATIO = "1"  # dimensionless


# (si_unit, factor_to_si)
_TO_SI: dict[Unit, tuple[Unit, float]] = {
    Unit.MILLIMETER: (Unit.METER, 1e-3),
    Unit.DEGREE: (Unit.RADIAN, 3.141592653589793 / 180.0),
}


class Quantity(BaseModel):
    """A value with a unit and an optional reference frame."""

    model_config = ConfigDict(frozen=True)

    value: float
    unit: Unit
    frame: str | None = None

    def to_si(self) -> Quantity:
        si_unit, factor = _TO_SI.get(self.unit, (self.unit, 1.0))
        return Quantity(value=self.value * factor, unit=si_unit, frame=self.frame)

    def __str__(self) -> str:
        suffix = f" @{self.frame}" if self.frame else ""
        return f"{self.value:g} {self.unit.value}{suffix}"
