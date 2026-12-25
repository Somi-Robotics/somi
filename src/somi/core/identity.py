"""Instance identity and scoped task/run correlation for a single robot."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from somi.core.errors import ConfigError


class MountPose(BaseModel):
    """Static base_link pose in world. Metadata only until frame conversion lands."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    xyz_m: tuple[float, float, float] = (0.0, 0.0, 0.0)
    rpy_rad: tuple[float, float, float] = (0.0, 0.0, 0.0)


class RobotIdentity(BaseModel):
    model_config = ConfigDict(frozen=True)
    allow_legacy_cache: bool = True
    robot_id: str = Field(pattern=r"^[A-Za-z0-9_-]+$")
    world_id: str = Field(default="local", pattern=r"^[A-Za-z0-9_-]+$")
    mount_pose: MountPose = Field(default_factory=MountPose)

    def matches_cache(self, robot_id: str | None, world_id: str | None) -> bool:
        if robot_id is None and world_id is None:
            # Old unbound trajectories are confined to the default single-robot setup.
            return (
                self.allow_legacy_cache
                and self.world_id == "local"
                and self.mount_pose == MountPose()
            )
        return robot_id == self.robot_id and world_id == self.world_id

    @classmethod
    def load(
        cls,
        space: Path,
        embodiment_id: str,
        *,
        robot_id: str | None = None,
        world_id: str | None = None,
    ) -> RobotIdentity:
        path = space / "somi.yaml"
        try:
            data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
            if not isinstance(data, dict):
                raise ConfigError("somi.yaml must contain a mapping")
            robot = robot_id if robot_id is not None else data.get("robot_id", "auto")
            automatic = robot == "auto"
            if automatic:
                robot = (
                    "robot_"
                    + uuid5(NAMESPACE_URL, space.resolve().as_uri() + "#" + embodiment_id).hex[:16]
                )
            return cls(
                allow_legacy_cache=automatic,
                robot_id=robot,
                world_id=world_id if world_id is not None else data.get("world_id", "local"),
                mount_pose=data.get("mount_pose", {}),
            )
        except (ValidationError, yaml.YAMLError, OSError) as exc:
            raise ConfigError(f"Invalid identity in {path}: {exc}") from exc


class RunIds(BaseModel):
    model_config = ConfigDict(frozen=True)
    robot_id: str
    world_id: str
    task_id: str = Field(default_factory=lambda: uuid4().hex, min_length=1)
    run_id: str = Field(default_factory=lambda: uuid4().hex)


class IdentityScope:
    """One scope per runtime. Nested calls share IDs without leaking into another worker."""

    def __init__(self, robot: RobotIdentity | None = None) -> None:
        self.robot = robot or RobotIdentity(robot_id="robot_" + uuid4().hex[:16])
        self._active: ContextVar[RunIds | None] = ContextVar("somi_run", default=None)
        self._session = self.new_run()

    def new_run(self, task_id: str | None = None) -> RunIds:
        return RunIds(
            robot_id=self.robot.robot_id,
            world_id=self.robot.world_id,
            task_id=task_id if task_id is not None else uuid4().hex,
        )

    def new_action_id(self) -> str:
        """Generate a unique identifier for a single dispatched action."""
        return uuid4().hex

    @property
    def current(self) -> RunIds:
        return self._active.get() or self._session

    @contextmanager
    def run(self, *, task_id: str | None = None, ids: RunIds | None = None) -> Iterator[RunIds]:
        active = ids or self.new_run(task_id)
        if (active.robot_id, active.world_id) != (self.robot.robot_id, self.robot.world_id):
            raise ConfigError("Run belongs to a different robot or world")
        token = self._active.set(active)
        try:
            yield active
        finally:
            self._active.reset(token)

    @contextmanager
    def ensure_run(self) -> Iterator[RunIds]:
        current = self._active.get()
        if current is not None:
            yield current
        else:
            with self.run() as ids:
                yield ids
