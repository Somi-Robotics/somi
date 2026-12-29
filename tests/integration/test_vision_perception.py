from __future__ import annotations

import math

from somi.sdk import SomiRuntime


def test_pure_vision_rgbd_localization_accuracy(tmp_path, require_offscreen_gl: None) -> None:
    rt = SomiRuntime.build(space_dir=tmp_path / "vault", body="cartesian", brain_mode="disabled")
    try:
        gt = rt.backend.get_scene_objects()["objects"]
        vision = rt.arbiter.dispatch("detect_objects_vision", {})["objects"]

        assert set(vision.keys()) == {"red_cube", "blue_cube", "tray"}
        for name in ("red_cube", "blue_cube", "tray"):
            gt_pos = gt[name]["pos_m"]
            vis_pos = vision[name]["pos_m"]
            err = math.dist(gt_pos, vis_pos)
            assert err < 0.025, f"{name}: vision={vis_pos} vs gt={gt_pos} (err={err:.4f}m)"
            assert vision[name]["source"] == "rgbd_vision"
    finally:
        rt.close()


def test_default_vision_capability(tmp_path, require_offscreen_gl, monkeypatch):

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


def test_snapshot_views_and_ambiguous_pixels_do_not_move(tmp_path, require_offscreen_gl):
    from contextlib import closing

    import numpy as np

    from somi.plugins.perception.vision_tabletop.vision import detect_tabletop_objects_from_rgbd

    with closing(
        SomiRuntime.build(space_dir=tmp_path / "v", body="cartesian", brain_mode="disabled")
    ) as rt:
        start = rt.backend.state()["ee_pos_m"]
        top, side = (
            rt.arbiter.dispatch("detect_objects_vision", {"camera": cam})
            for cam in ("top_cam", "side_cam")
        )
        assert (
            math.dist(top["objects"]["red_cube"]["pos_m"], side["objects"]["red_cube"]["pos_m"])
            < 0.025
        )
        frame = rt.backend.render_rgbd("top_cam")
        rgb = frame["rgb"].copy()
        depth = frame["depth"].copy()
        missing = detect_tabletop_objects_from_rgbd(dict(frame, depth=np.zeros_like(depth)))
        assert not missing["objects"]
        rgb[36:47, 50:61] = [240, 0, 0]
        depth[36:47, 50:61] = float(frame["cam_pos"][2]) - 0.05
        conflict = detect_tabletop_objects_from_rgbd(dict(frame, rgb=rgb, depth=depth))
        assert "red_cube" in conflict["ambiguous"]
        assert "red_cube" not in conflict["objects"]
        assert start == rt.backend.state()["ee_pos_m"]


def test_rotated_tray_center_with_one_occluded_corner():
    import numpy as np

    from somi.plugins.perception.vision_tabletop.vision import detect_tabletop_objects_from_rgbd

    height, width = 240, 320
    v, u = np.indices((height, width))
    angle = math.radians(-13)
    c, s = math.cos(angle), math.sin(angle)
    x = (u - (width - 1) / 2) * 0.002
    y = -(v - (height - 1) / 2) * 0.002
    a, b = x * c + y * s, -x * s + y * c
    mask = (abs(a) <= 0.12) & (abs(b) <= 0.12) & (a + b > -0.11)
    rgb = np.zeros((height, width, 3), dtype=np.uint8)
    rgb[mask] = [20, 190, 70]
    frame = dict(
        rgb=rgb,
        depth=np.full((height, width), 1.0),
        height=height,
        width=width,
        fovy_deg=math.degrees(2 * math.atan(0.24)),
        cam_pos=[0, 0, 1.01],
        cam_mat=np.eye(3),
    )
    tray = detect_tabletop_objects_from_rgbd(frame)["objects"]["tray"]
    assert math.hypot(*tray["pos_m"][:2]) < 0.002
    assert abs(tray["yaw_rad"] - angle) < math.radians(1)
