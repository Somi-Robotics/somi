from __future__ import annotations

import math

from somi.hal import MuJoCoTabletopBackend


def test_pure_vision_rgbd_localization_accuracy(require_offscreen_gl: None) -> None:
    backend = MuJoCoTabletopBackend(gui=False)
    try:
        gt = backend.get_scene_objects()["objects"]
        vision = backend.execute("detect_objects_vision", {})["objects"]

        assert set(vision.keys()) == {"red_cube", "blue_cube", "tray"}
        for name in ("red_cube", "blue_cube", "tray"):
            gt_pos = gt[name]["pos_m"]
            vis_pos = vision[name]["pos_m"]
            err = math.dist(gt_pos, vis_pos)
            assert err < 0.025, f"{name}: vision={vis_pos} vs gt={gt_pos} (err={err:.4f}m)"
            assert vision[name]["source"] == "rgbd_vision"
    finally:
        backend.close()
