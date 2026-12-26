"""Host-validated proposals and restart observations. No executable actions."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator


class _Record(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        str_min_length=1,
        str_strip_whitespace=True,
        allow_inf_nan=False,
    )


class Subgoal(_Record):
    key: str
    owner: str
    target: str
    depends_on: tuple[str, ...] = ()
    retries: int = Field(default=0, ge=0, strict=True)


class TaskPlan(_Record):
    version: str
    objective: str
    steps: tuple[Subgoal, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def ordered(self) -> TaskPlan:
        known: set[str] = set()
        for step in self.steps:
            if step.key in known or not known.issuperset(step.depends_on):
                raise ValueError("Duplicate or unresolved dependency")
            known.add(step.key)
        return self


class RecoverySnapshot(_Record):
    task_id: str
    run_id: str
    world_id: str
    version: str
    domain: str
    sampled_ns: int = Field(ge=0, strict=True)
    # Explicit empty tuples mean inspected and empty. Missing data is invalid.
    held_by: tuple[tuple[str, str], ...]
    reserved_by: tuple[tuple[str, str], ...]
    observation_ids: tuple[str, ...] = Field(min_length=1)
