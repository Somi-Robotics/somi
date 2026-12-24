"""Pydantic models for ``somi.interface/v1`` plugin interface descriptions."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from somi.core.schema import VersionedModel
from somi.core.units import Unit

PluginKind = Literal["driver", "capability", "brain", "interface", "guard", "profile"]
ParamType = Literal["float", "int", "str", "bool"]
RiskLevel = Literal["low", "medium", "high"]
TrustLevel = Literal["L1", "L2", "L3", "L4"]


class PluginMeta(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    kind: PluginKind
    version: str
    embodiment_id: str | None = None
    author: str | None = None
    signature: str | None = None


class ParamSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    type: ParamType
    unit: Unit | None = None
    frame: str | None = None
    range: tuple[float, float] | None = None
    default: Any = None
    required: bool = True
    description: str = ""

    @model_validator(mode="after")
    def _check_range(self) -> ParamSpec:
        if self.range is not None and self.range[0] > self.range[1]:
            raise ValueError(f"invalid range: min {self.range[0]} > max {self.range[1]}")
        return self


class FailureMode(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    code: str
    hint: str


class ToolSafety(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    risk: RiskLevel = "medium"
    requires_trust: TrustLevel = "L1"
    read_only: bool = False


class ToolExample(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    call: str
    note: str = ""


class ToolSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name: str
    summary: str
    capability: str | None = None
    params: dict[str, ParamSpec] = Field(default_factory=dict)
    preconditions: list[str] = Field(default_factory=list)
    side_effects: list[str] = Field(default_factory=list)
    failure_modes: list[FailureMode] = Field(default_factory=list)
    safety: ToolSafety = Field(default_factory=ToolSafety)
    examples: list[ToolExample] = Field(default_factory=list)


class InterfaceSpec(VersionedModel):
    """Self-describing interface manifest (``interface.yaml``)."""

    SCHEMA_KIND = "interface"
    SCHEMA_MAJOR = 1

    plugin: PluginMeta
    tools: list[ToolSpec] = Field(default_factory=list)
