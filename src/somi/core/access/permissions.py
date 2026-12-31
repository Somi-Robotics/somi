"""Capability permissions supported by the in-process host."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, StrictBool

Permission = Literal[
    "robot.observe",
    "audit.read",
    "experience.propose",
    "config.read",
    "cache.read",
    "cache.write",
    "storage.read",
    "storage.write",
]


class PluginPolicy(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    allowed: frozenset[Permission] = frozenset()
    allow_external_drivers: StrictBool = True
    require_process: StrictBool = False
    allow_legacy_capabilities: StrictBool = True


class CapabilityGrant(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    execution: Literal["in_process", "process", "isolated"] = "in_process"
    plugin: str
    version: str
    permissions: frozenset[Permission]
