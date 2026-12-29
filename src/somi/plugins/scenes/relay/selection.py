"""Offline view scheduling. Training sees discrete observations, never the robot."""

from __future__ import annotations

import json
from typing import Any

import mujoco
import numpy as np

from somi.plugins.scenes.relay.assemble import load
from somi.plugins.scenes.relay.guidance import observe
from somi.plugins.scenes.relay.road import command

CAMERAS = ("arm_left__load", "arm_right__load", "arm_left__dock", "head_rgbd")
SWITCH = 0.15


def sample(offset: float) -> list[dict[str, bool]]:
    """A fresh physical trajectory per split. Score projections against held-out truth."""
    m, d = load(travel=True)
    frames = []
    with mujoco.Renderer(m, 360, 640) as renderer:
        for step in range(round(16 / m.opt.timestep)):
            command(d, d.time)
            mujoco.mj_step(m, d)
            if step % round(0.4 / m.opt.timestep) != round(offset / m.opt.timestep):
                continue
            hits = {}
            for camera in CAMERAS:
                estimate = observe(renderer, m, d, camera)
                hits[camera] = bool(
                    estimate is not None
                    and np.linalg.norm(estimate - d.body("cart_01").xpos[:2]) < 0.02
                )
            frames.append(hits)
    return frames


def transitions(frames: list[dict[str, bool]]) -> list[dict[str, Any]]:
    rows = []
    for index, hits in enumerate(frames):
        for previous in CAMERAS:
            for camera, hit in hits.items():
                successor = f"{index + 1}.{camera}" if index + 1 < len(frames) else None
                rows.append(
                    dict(
                        state=f"{index}.{previous}",
                        action=camera,
                        reward=int(hit) - SWITCH * (previous != camera),
                        next_state=successor,
                    )
                )
    return rows


def evaluate(frames: list[dict[str, bool]], policy: dict[str, str]) -> dict[str, float]:
    previous = CAMERAS[0]
    hits = switches = 0
    for index, row in enumerate(frames):
        camera = policy[f"{index}.{previous}"]
        hits += int(row[camera])
        switches += int(camera != previous)
        previous = camera
    return dict(hits=hits, switches=switches, score=round(hits - SWITCH * switches, 2))


def compare(learner: Any, planner: Any) -> None:
    train = sample(0.05)
    transitions_train = transitions(train)
    batch = dict(transitions=transitions_train, alpha=1.0, gamma=0.95)
    direct = learner.call("train", batch)
    dreamed = planner.call("plan", dict(batch, q=direct["q"], steps=4096, seed=42, horizon=8))
    replayed = learner.call(
        "train", dict(batch, q=direct["q"], transitions=(transitions_train * 7)[:4096])
    )
    backward = learner.call("train", dict(batch, transitions=list(reversed(transitions_train))))
    test = sample(0.25)
    scores = {c: evaluate(test, dict.fromkeys(direct["policy"], c)) for c in CAMERAS}
    scores["direct"] = evaluate(test, direct["policy"])
    scores["replay"] = evaluate(test, replayed["policy"])
    scores["reverse"] = evaluate(test, backward["policy"])
    scores["dream"] = evaluate(test, dreamed["policy"])
    print(
        json.dumps(
            dict(frames=len(test), status="unverified", activated=False, scores=scores), indent=2
        )
    )
