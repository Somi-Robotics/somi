"""Static robot body description (``somi.body/v1``)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

from somi.core.schema import VersionedModel

BodyType = Literal[
    "cartesian_gantry",
    "articulated_arm",
    "mobile_base",
    "quadruped",
    "humanoid",
    "continuum_arm",
    "custom",
]


class BodyIdentity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    embodiment_id: str
    type: BodyType
    environment: Literal["simulation", "hardware"] = "simulation"


class BodyStructure(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    degrees_of_freedom: int = Field(ge=1)
    base_frame: str = "base_link"
    end_effector: str = "parallel_gripper"
    gripper_max_opening_m: float | None = Field(default=None, gt=0.0)
    max_payload_kg: float | None = Field(default=None, gt=0.0)
    link_lengths_m: list[float] = Field(default_factory=list)


class BodySensor(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    type: str


class BodyMotion(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    control_mode: str = "cartesian_position"
    inverse_kinematics: bool = False
    orientation_control: bool = False


class BodyProfile(VersionedModel):
    """Static physical body schema (``body.yaml``)."""

    SCHEMA_KIND = "body"
    SCHEMA_MAJOR = 1

    identity: BodyIdentity
    structure: BodyStructure
    sensors: list[BodySensor] = Field(default_factory=list)
    motion: BodyMotion = Field(default_factory=BodyMotion)
    capabilities: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)

    @classmethod
    def from_yaml(cls, path: Path) -> BodyProfile:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls.model_validate(raw)

    def to_prompt_summary(self) -> str:
        """Render a concise body description for the Brain system prompt."""
        s = self.structure
        lines = [
            "## Body Profile (somi.body/v1)",
            f"- embodiment_id: {self.identity.embodiment_id} "
            f"({self.identity.type}, {self.identity.environment})",
            f"- DOF: {s.degrees_of_freedom}, base_frame: {s.base_frame}, "
            f"end_effector: {s.end_effector}",
        ]
        if s.gripper_max_opening_m is not None:
            lines.append(f"- gripper_max_opening_m: {s.gripper_max_opening_m} m")
        if s.max_payload_kg is not None:
            lines.append(f"- max_payload_kg: {s.max_payload_kg} kg")
        if s.link_lengths_m:
            lines.append(f"- link_lengths_m: {s.link_lengths_m}")
        lines.append(
            f"- motion: control_mode={self.motion.control_mode}, "
            f"ik={self.motion.inverse_kinematics}, "
            f"orientation_control={self.motion.orientation_control}"
        )
        if self.sensors:
            sensors = ", ".join(f"{sen.id}({sen.type})" for sen in self.sensors)
            lines.append(f"- sensors: {sensors}")
        for note in self.notes:
            lines.append(f"- note: {note}")
        return "\n".join(lines)
