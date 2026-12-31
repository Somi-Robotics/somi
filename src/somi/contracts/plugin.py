"""Declarative plugin manifest schema (``somi.plugin/v1``)."""

from __future__ import annotations

from typing import Annotated, Literal

from packaging.specifiers import SpecifierSet
from packaging.version import Version
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from somi.core.access.permissions import Permission


class RobotContribution(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")
    embodiment_id: str
    capabilities: list[str] = Field(default_factory=list)
    name: str
    robot_type: str
    dof: int = Field(ge=1)
    body: str = "body.yaml"
    interface: str = "interface.yaml"
    entrypoint: str
    assets: list[str] = Field(default_factory=list)
    summary: str = ""


class CapabilityContribution(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")
    interface: str = "interface.yaml"
    summary: str = ""
    builtin_kind: Literal["vision", "experience", "custom"] = "custom"
    permissions: frozenset[Permission] | None = None
    entrypoint: str | None = None

    @field_validator("permissions", mode="before")
    @classmethod
    def explicit_permissions(cls, value: object) -> object:
        if value is None:
            raise ValueError("Use [] to request no permissions")
        return value


class SceneContribution(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")
    aliases: list[str] = Field(default_factory=list)
    robots: int = Field(default=1, ge=1)
    engine: str = "MuJoCo"
    stage: Literal["ready", "preview"] = "ready"
    tui_supported: bool = True
    vision_required: bool = False
    supports_drive: bool = False
    assets: list[str] = Field(default_factory=list)
    summary: str = ""
    session_entrypoint: str | None = None
    launch_entrypoint: str | None = None
    check_entrypoint: str | None = None

    @property
    def interactive(self) -> bool:
        """The v1 manifest switch applies to every live interface."""
        return self.tui_supported and bool(self.session_entrypoint)


PluginId = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")]
Distribution = Annotated[str, Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]*$")]
CapabilityName = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_]+(?:[.][a-zA-Z0-9_]+)+$")]


class Dependencies(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    plugins: dict[PluginId, str] = Field(default_factory=dict)
    optional: dict[PluginId, str] = Field(default_factory=dict)
    python: dict[Distribution, str] = Field(default_factory=dict)
    runtime: dict[Literal["somi"], str] = Field(default_factory=dict)
    assets: list[PluginId] = Field(default_factory=list)

    @model_validator(mode="after")
    def constraints(self) -> Dependencies:
        if self.plugins.keys() & self.optional.keys():
            raise ValueError("Duplicate required and optional dependency")
        for group in (self.plugins, self.optional, self.python, self.runtime):
            for constraint in group.values():
                SpecifierSet(constraint)
        return self


class DemoContribution(BaseModel):
    dependencies: Dependencies = Field(default_factory=Dependencies)
    requires_capabilities: list[CapabilityName] = Field(default_factory=list)
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")
    robots: int = Field(default=1, ge=1)
    supports_llm: bool = False
    options: list[Literal["audit_path", "vision", "task_hints"]] = Field(default_factory=list)
    default_body: str | None = None
    assets: list[str] = Field(default_factory=list)
    summary: str = ""
    entrypoint: str
    benchmark_entrypoint: str | None = None
    benchmark_aliases: list[Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")]] = Field(
        default_factory=list
    )
    benchmark_summary: str = ""
    benchmark_llm: bool = False
    benchmark_compare: bool = False

    @model_validator(mode="after")
    def check_benchmark(self) -> DemoContribution:
        if not self.benchmark_entrypoint and (
            self.benchmark_aliases
            or self.benchmark_summary
            or self.benchmark_llm
            or self.benchmark_compare
        ):
            raise ValueError("Benchmark options require benchmark_entrypoint")
        if self.benchmark_compare and not self.benchmark_llm:
            raise ValueError("Experience comparison requires benchmark_llm")
        return self


class ExtensionCommand(BaseModel):
    """An alias for one explicitly read-only, stateless capability tool."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_min_length=1)
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]*$")
    capability: str
    tool: str
    en: str
    zh: str


class ServiceContribution(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    entrypoint: str
    commands: list[str]
    permissions: frozenset[Literal["audit.read", "review.write"]]
    switchable: bool = False
    max_input_bytes: int | None = Field(default=None, gt=0)
    idle_timeout_s: int | None = Field(default=None, gt=0)


class PluginManifest(BaseModel):
    """Top-level ``plugin.yaml`` contract for built-in and external Somi plugins."""

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    sdk_api: Literal["somi.sdk/v1"] = "somi.sdk/v1"
    schema_id: Literal["somi.plugin/v1", "somi.plugin/v2"] = Field(alias="schema")
    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$")
    kind: Literal["driver", "capability", "scene", "bundle", "service", "interface"]
    version: str
    dependencies: Dependencies = Field(default_factory=Dependencies)
    requires_capabilities: list[CapabilityName] = Field(default_factory=list)

    @field_validator("version")
    @classmethod
    def valid_version(cls, value: str) -> str:
        Version(value)
        return value

    name: str
    summary: str = ""
    requires_modules: list[Annotated[str, Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$")]] = Field(
        default_factory=list
    )
    robots: list[RobotContribution] = Field(default_factory=list)
    capabilities: list[CapabilityContribution] = Field(default_factory=list)
    scenes: list[SceneContribution] = Field(default_factory=list)
    commands: list[ExtensionCommand] = Field(default_factory=list)
    demos: list[DemoContribution] = Field(default_factory=list)
    service: ServiceContribution | None = None

    @model_validator(mode="after")
    def check_service(self) -> PluginManifest:
        if (self.kind in {"interface", "service"}) != (self.service is not None):
            raise ValueError("Service kind requires a service contribution")
        if self.service and (
            self.robots or self.scenes or self.capabilities or self.commands or self.demos
        ):
            raise ValueError("Service plugins cannot add robot tools")
        return self
