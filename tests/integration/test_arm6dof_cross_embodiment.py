from __future__ import annotations

import math
from pathlib import Path

from somi.sdk import SomiRuntime


def test_arm6dof_ik_and_pure_vision(tmp_path: Path, require_offscreen_gl: None) -> None:
    rt = SomiRuntime.build(space_dir=tmp_path / "vault", body="arm6dof", brain_mode="disabled")
    arbiter = rt.arbiter
    try:
        # 1. Pure-vision detection on cluttered 6-DOF scene
        vis = arbiter.dispatch("detect_objects_vision", {})["objects"]
        assert {"red_cube", "blue_cube", "yellow_cup", "tray"}.issubset(vis.keys())
        assert "size_m" in vis["tray"]

        # 2. 6-DOF Jacobian IK reaches target pose through Guard + Arbiter
        target = [0.20, 0.20, 0.18]
        res = arbiter.dispatch(
            "move_to_pose",
            {"x": target[0], "y": target[1], "z": target[2], "speed_scale": 0.4},
        )
        reached = res["reached_pos_m"]
        err = math.dist(target, reached)
        assert err < 0.03, f"6-DOF IK error too large: target={target}, reached={reached}"
    finally:
        rt.close()
