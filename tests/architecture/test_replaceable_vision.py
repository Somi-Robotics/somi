"""Exercise the public perception boundary without a renderer or model."""

from unittest.mock import Mock

import pytest

from somi.core.bus import InMemoryBus
from somi.core.errors import ConfigError, GuardRejectionError, PluginError
from somi.core.runtime.assembly import SomiRuntime


def test_frame_detector_and_revocation(tmp_path):
    backend = Mock(embodiment_id="sim_tabletop_cartesian_v1")
    frame = {"camera": "side_cam", "depth_m": [0.12]}
    backend.render_rgbd.return_value = frame
    expected = {"objects": {"sample": {"source": "replacement"}}, "camera": "side_cam"}
    detector = Mock(return_value=expected)
    bus = InMemoryBus()
    rt = SomiRuntime.build(
        space_dir=tmp_path / "vault",
        body="cartesian",
        brain_mode="disabled",
        backend_override=backend,
        vision_detector=detector,
    )
    try:
        rt.connect_bus(bus)
        assert bus.discover_nodes(capability="perception.detect")
        assert not bus.discover_nodes(capability="perception.get_scene_objects")
        assert "get_scene_objects" not in {
            t.name for spec in rt.registry.list_specs() for t in spec.tools
        }
        with pytest.raises(PluginError):
            rt.arbiter.dispatch("get_scene_objects", {})
        with pytest.raises(GuardRejectionError):
            rt.arbiter.dispatch("detect_objects_vision", {"camera": 12})
        backend.render_rgbd.assert_not_called()
        assert rt.arbiter.dispatch("detect_objects_vision", {"camera": "side_cam"}) == expected
        backend.render_rgbd.assert_called_once_with(camera="side_cam")
        detector.assert_called_once_with(frame)
        backend.execute.assert_not_called()
        assert any(
            e.event_type == "tool_call" and e.tool == "detect_objects_vision" and e.outcome == "ok"
            for e in rt.audit.read_all()
        )
        rt.revoke_capability("vision_tabletop")
        assert not bus.discover_nodes(capability="perception.detect")
        assert "detect_objects_vision" not in {t["name"] for t in rt.registry.to_mcp_tools()}
        with pytest.raises(GuardRejectionError):
            rt.arbiter.dispatch("detect_objects_vision", {})
        assert detector.call_count == 1
    finally:
        rt.close()
        bus.close()


def test_disabled_vision(tmp_path):
    backend = Mock(embodiment_id="sim_tabletop_cartesian_v1")
    with pytest.raises(ConfigError, match="enabled RGB-D"):
        SomiRuntime.build(
            space_dir=tmp_path / "vault",
            body="cartesian",
            vision=False,
            vision_detector=Mock(),
            brain_mode="disabled",
            backend_override=backend,
        )
    rt = SomiRuntime.build(
        space_dir=tmp_path / "vault",
        body="cartesian",
        vision=False,
        brain_mode="disabled",
        backend_override=backend,
    )
    bus = InMemoryBus()
    try:
        rt.connect_bus(bus)
        assert not bus.discover_nodes(capability="perception.detect")
        assert bus.discover_nodes(capability="perception.get_scene_objects")
        with pytest.raises(PluginError):
            rt.arbiter.dispatch("detect_objects_vision", {})
        backend.render_rgbd.assert_not_called()
        backend.execute.assert_not_called()
    finally:
        rt.close()
        bus.close()
