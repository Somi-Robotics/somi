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


def test_default_vision_capability(tmp_path, require_offscreen_gl, monkeypatch):
    from somi.runtime import SomiRuntime

    rt = SomiRuntime.build(space_dir=tmp_path / "vault", body="cartesian", brain_mode="disabled")
    try:

        def unexpected(*args, **kwargs):
            raise AssertionError("Vision reached the legacy backend dispatcher")

        monkeypatch.setattr(rt.backend, "execute", unexpected)
        result = rt.arbiter.dispatch("detect_objects_vision", {})
        assert result["camera"] == "top_cam"
        assert set(result["objects"]) == {"red_cube", "blue_cube", "tray"}
    finally:
        rt.close()
