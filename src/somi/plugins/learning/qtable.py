"""Small discrete models shared by optional offline learners. Never dispatch actions."""

from __future__ import annotations

from typing import Annotated, Any, TypeVar

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from somi.core.errors import ConfigError

Label = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.-]{1,48}$")]
Reward = Annotated[float, Field(ge=-1000, le=1000)]
Value = Annotated[float, Field(ge=-100000, le=100000)]
Table = dict[Label, dict[Label, Value]]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Transition(Strict):
    state: Label
    action: Label
    reward: Reward
    next_state: Label | None


class Batch(Strict):
    transitions: list[Transition] = Field(min_length=1, max_length=4096)
    q: Table = Field(default_factory=dict)
    alpha: float = Field(default=0.5, gt=0, le=1)
    gamma: float = Field(default=0.95, ge=0, le=0.99)


T = TypeVar("T", bound=Batch)


def parse(schema: type[T], args: dict[str, Any]) -> T:
    try:
        batch = schema.model_validate(args)
    except ValidationError as exc:
        raise ConfigError(
            "Invalid discrete learning batch", fields=[e["loc"] for e in exc.errors()[:5]]
        ) from None
    if any(not row or len(row) > 64 for row in batch.q.values()):
        raise ConfigError("Expected 1 to 64 actions per state")
    for t in batch.transitions:
        row = batch.q.setdefault(t.state, {})
        row.setdefault(t.action, 0.0)
        if len(row) > 64:
            raise ConfigError("Too many actions")
    for t in batch.transitions:
        if t.next_state is not None and t.next_state not in batch.q:
            raise ConfigError("Missing successor actions. Use null for terminal transitions.")
    return batch


def update(batch: Batch, t: Transition) -> None:
    values = batch.q[t.state]
    future = 0.0 if t.next_state is None else max(batch.q[t.next_state].values())
    values[t.action] += batch.alpha * (t.reward + batch.gamma * future - values[t.action])


def candidate(batch: Batch, real: int, virtual: int) -> dict[str, Any]:
    return dict(
        status="unverified",
        activated=False,
        real_updates=real,
        virtual_updates=virtual,
        q=batch.q,
        policy={s: max(sorted(row), key=row.__getitem__) for s, row in batch.q.items()},
    )
