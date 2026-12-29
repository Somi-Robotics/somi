"""Bounded Dyna-style planning using observed outcomes, including terminal failures."""

from random import Random
from typing import Any

from pydantic import Field

from somi.plugins.learning.qtable import Batch, Transition, candidate, parse, update


class Plan(Batch):
    steps: int = Field(default=64, ge=1, le=4096)
    horizon: int = Field(default=4, ge=1, le=16)
    seed: int = Field(default=0, ge=0, le=2**32 - 1)


class Dream:
    def run_offline(self, command: str, args: dict[str, Any]) -> dict[str, Any]:
        batch = parse(Plan, args)
        rng = Random(batch.seed)
        model: dict[str, dict[str, list[Transition]]] = {}
        for t in batch.transitions:
            model.setdefault(t.state, {}).setdefault(t.action, []).append(t)
        states = sorted(model)
        actions = {s: sorted(row) for s, row in model.items()}
        state = None
        depth = starts = 0
        for _ in range(batch.steps):
            if depth >= batch.horizon or state is None or state not in model:
                state = rng.choice(states)
                depth = 0
                starts += 1
            action = rng.choice(actions[state])
            sample = rng.choice(model[state][action])
            update(batch, sample)
            state = sample.next_state
            depth += 1
        return dict(candidate(batch, 0, batch.steps), rollouts=starts, seed=batch.seed)


def service() -> Dream:
    return Dream()
