"""Declarative motion recipe. No executable plugin code or implicit calibration."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from somi.contracts.observation import XYZ


class MotionSkill(BaseModel):
    model_config = ConfigDict(
        frozen=True,
        extra="forbid",
        allow_inf_nan=False,
        str_min_length=1,
        str_strip_whitespace=True,
    )
    name: str
    revision: int = Field(gt=0)
    embodiment: str
    payload: str
    calibration: str
    axes: Literal["base_link", "gripper_yaw", "tool_link"] = "base_link"
    max_distance_m: float = Field(gt=0)
    step_m: float = Field(gt=0)
    tolerance_m: float = Field(gt=0)
    free_space_corrections: int = Field(default=0, ge=0, le=5)
    timeout_s: float = Field(gt=0)
    uncertainty_m: float = Field(ge=0)
    speed_scale: float = Field(default=0.3, ge=0.05, le=1.0)
    history_speed: bool = Field(default=False, strict=True)
    requires_interlock: bool = False
    requires_grasp: bool
    capabilities: tuple[str, ...] = ("get_body_state", "check_reachability", "move_to_pose")


class PerformanceKey(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", str_min_length=1, str_strip_whitespace=True
    )
    robot_id: str
    world_id: str
    embodiment: str
    payload: str
    calibration: str
    controller: str
    recipe: str
    recipe_digest: str
    revision: int = Field(gt=0)


class PerformanceSample(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False, str_min_length=1)
    run_id: str
    action_id: str
    profile: PerformanceKey
    target: XYZ
    measured: XYZ
    tolerance_m: float = Field(gt=0)


class CalibrationCandidate(BaseModel):
    """Read-only residual proposal. A verified candidate never changes driver settings."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False, str_min_length=1)
    profile: PerformanceKey
    source_runs: frozenset[str] = Field(min_length=1)
    measured_minus_target_m: XYZ


class ExperienceRef(BaseModel):
    model_config = ConfigDict(
        frozen=True, extra="forbid", str_strip_whitespace=True, str_min_length=1
    )
    topic: str
    entry_id: str
    revision: int = Field(gt=0)


class DerivedRecipe(BaseModel):
    """Portable proposal only. No execution authority survives import."""

    model_config = ConfigDict(
        frozen=True, extra="forbid", str_strip_whitespace=True, str_min_length=1
    )
    skill: MotionSkill
    source: ExperienceRef
    source_runs: frozenset[str] = Field(min_length=3)
    author: str


class SpeedAdvice(BaseModel):
    """Snapshot recommendation. Only the host may authorize motion."""

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    speed: float
    runs: tuple[str, ...] = ()
    median_m: float | None = Field(default=None, ge=0)
