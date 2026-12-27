"""Offline view scheduling. Training sees discrete observations, never the robot."""

import json

import mujoco
import numpy as np
from assemble import load
from guidance import observe
from road import command

CAMERAS = ("arm_left__load", "arm_right__load", "arm_left__dock", "head_rgbd")
SWITCH = 0.15


def sample(offset):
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


def transitions(frames):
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


def evaluate(frames, policy):
    previous = CAMERAS[0]
    hits = switches = 0
    for index, row in enumerate(frames):
        camera = policy[f"{index}.{previous}"]
        hits += int(row[camera])
        switches += int(camera != previous)
        previous = camera
    return dict(hits=hits, switches=switches, score=round(hits - SWITCH * switches, 2))


def compare(learner, planner):
    train = sample(0.05)
    batch = dict(transitions=transitions(train), alpha=1.0, gamma=0.95)
    direct = learner.call("train", batch)
    dreamed = planner.call("plan", dict(batch, q=direct["q"], steps=4096, seed=42, horizon=8))
    replayed = learner.call(
        "train", dict(batch, q=direct["q"], transitions=(batch["transitions"] * 7)[:4096])
    )
    backward = learner.call("train", dict(batch, transitions=list(reversed(batch["transitions"]))))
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
