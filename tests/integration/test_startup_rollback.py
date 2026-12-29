"""Exercise startup failures without hardware, model calls or downloaded meshes."""

from unittest.mock import Mock, patch

import pytest

from somi.contracts.brain import BrainConfig
from somi.core.bus import InMemoryBus
from somi.core.errors import ConfigError, PluginError
from somi.core.extensions.catalog import PluginCatalog
from somi.core.runtime.assembly import SomiRuntime
from somi.plugins.scenes.dual_handover import world as scene


@pytest.mark.parametrize("borrowed", [False, True])
def test_brain_failure_keeps_original_exception_and_ownership(tmp_path, borrowed):
    backend = Mock(embodiment_id="sim_arm6dof_v1")
    backend.close.side_effect = RuntimeError("secondary")
    robot = PluginCatalog.discover().get_robot("arm6dof")
    with (
        patch.object(type(robot), "create_backend", return_value=backend),
        patch("somi.core.runtime.assembly.BrainConfig.from_env", return_value=BrainConfig("dummy")),
        patch(
            "somi.plugins.brains.openai_brain.OpenAIBrain", side_effect=RuntimeError("brain failed")
        ),
        pytest.raises(RuntimeError, match="brain failed"),
    ):
        SomiRuntime.build(
            space_dir=tmp_path / "single", backend_override=backend if borrowed else None
        )
    assert backend.close.call_count == (0 if borrowed else 1)


@pytest.mark.parametrize("stage", ["backend", "runtime", "join", "service", "router"])
def test_partial_pair_releases_resources_and_can_restart(tmp_path, stage):
    bus = InMemoryBus()
    events = []

    def resource(name):
        obj = Mock(embodiment_id="sim_vx300s_v1")
        obj.close.side_effect = lambda: events.append(name)
        return obj

    world, left, right = map(resource, ["world", "left", "right"])
    build = SomiRuntime.build

    def build_runtime(**kwargs):
        if stage == "runtime" and kwargs["robot_id"] == "arm_right":
            raise RuntimeError("runtime")
        return build(**kwargs)

    def joined(msg):
        if stage == "join" and msg.sender_id == "arm_right":
            raise RuntimeError("join")

    subscription = bus.subscribe("discovery/joined", joined)
    conflict = None
    if stage == "service":
        conflict = bus.advertise_service("robots/arm_right/state", lambda data: {})
    with (
        patch.object(scene, "build_dual_vx300s_xml", return_value=""),
        patch.object(scene.SharedMuJoCoWorld, "from_xml_string", return_value=world),
        patch.object(scene, "InMemoryBus", return_value=bus),
        patch(
            "somi.core.runtime.assembly.BrainConfig.from_env", side_effect=ConfigError("offline")
        ),
        patch.object(scene, "MuJoCoVX300SBackend") as backend,
    ):
        backend.side_effect = [left, RuntimeError("backend") if stage == "backend" else right]
        with (
            patch.object(SomiRuntime, "build", side_effect=build_runtime),
            patch.object(
                scene,
                "BusToolRouter",
                side_effect=RuntimeError("router") if stage == "router" else None,
            ),
            pytest.raises(
                PluginError if stage == "service" else RuntimeError,
                match="already advertised" if stage == "service" else stage,
            ),
        ):
            scene.build_dual_vx300s_runtimes(tmp_path)
        assert events == (["left", "world"] if stage == "backend" else ["right", "left", "world"])
        assert not bus.discover_nodes()
        subscription.unsubscribe()
        if conflict:
            conflict.unsubscribe()
        events.clear()
        backend.side_effect = [resource("left"), resource("right")]
        pair = scene.build_dual_vx300s_runtimes(tmp_path)
        assert len(bus.discover_nodes()) == 2
        pair.close()
        assert events == ["right", "left", "world"]
        assert not bus.discover_nodes()
        assert not bus._subscriptions
        assert not pair.arm_left.arbiter._takeover_listeners
        assert not pair.arm_right.arbiter._release_listeners
