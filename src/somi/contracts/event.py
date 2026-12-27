"""Immutable in-process notifications. No arguments, notes or provider text."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RuntimeEvent:
    name: str
    sequence: int
    domain: str
    monotonic_ns: int
    robot_id: str | None
    world_id: str | None
    task_id: str | None
    run_id: str | None
    action_id: str | None
    tool: str | None
