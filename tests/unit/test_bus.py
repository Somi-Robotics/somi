from __future__ import annotations

import pytest

from somi.contracts.capability import ToolSpec
from somi.core.bus import BusMessage, InMemoryBus, NodeDescriptor
from somi.core.errors import PluginError


def test_in_memory_bus_pubsub_wildcard_and_unsubscribe() -> None:
    bus = InMemoryBus()
    received: list[BusMessage] = []

    with bus.subscribe("robots/*/events", received.append):
        bus.publish(
            "robots/arm_a/events",
            {"state": "moving"},
            sender_id="arm_a",
            world_id="lab",
            task_id="t1",
        )
        bus.publish(
            "robots/arm_a/other",
            {"state": "ignored"},
            sender_id="arm_a",
            world_id="lab",
        )

    assert len(received) == 1
    assert received[0].payload == {"state": "moving"}
    assert received[0].task_id == "t1"

    # After context exit, subscription is inactive
    bus.publish("robots/arm_a/events", {"state": "after"}, sender_id="arm_a")
    assert len(received) == 1
    bus.close()


def test_in_memory_bus_reentrant_publish_no_deadlock() -> None:
    bus = InMemoryBus()
    events: list[str] = []

    def handler(msg: BusMessage) -> None:
        events.append(msg.topic)
        if msg.topic == "a":
            bus.publish("b", {"from": msg.sender_id}, sender_id="sub")

    bus.subscribe("a", handler)
    bus.subscribe("b", handler)
    bus.publish("a", {}, sender_id="pub")
    assert events == ["a", "b"]
    bus.close()


def test_in_memory_bus_services_and_errors() -> None:
    bus = InMemoryBus()
    sub = bus.advertise_service("math/add", lambda req: {"sum": req["a"] + req["b"]})

    assert bus.call_service("math/add", {"a": 2, "b": 3}) == {"sum": 5}
    with pytest.raises(PluginError, match="already advertised"):
        bus.advertise_service("math/add", lambda req: {})

    sub.unsubscribe()
    with pytest.raises(PluginError, match="unknown service"):
        bus.call_service("math/add", {"a": 1, "b": 1})
    bus.close()


def test_in_memory_bus_discovery_filtering() -> None:
    bus = InMemoryBus()
    joined: list[BusMessage] = []
    left: list[BusMessage] = []
    bus.subscribe("discovery/joined", joined.append)
    bus.subscribe("discovery/left", left.append)

    node_a = NodeDescriptor(
        robot_id="arm_a",
        world_id="lab",
        embodiment_id="sim_arm6dof_v1",
        tools=[ToolSpec(name="move_to_pose", summary="move", capability="manipulation.move")],
        capabilities=["manipulation.move"],
    )
    node_b = NodeDescriptor(
        robot_id="cam_b",
        world_id="lab",
        embodiment_id="camera_v1",
        tools=[ToolSpec(name="detect", summary="detect", capability="perception.detect")],
    )
    node_c = NodeDescriptor(
        robot_id="arm_c",
        world_id="other",
        embodiment_id="sim_arm6dof_v1",
        capabilities=["manipulation.move"],
    )

    bus.register_node(node_a)
    bus.register_node(node_b)
    bus.register_node(node_c)

    with pytest.raises(PluginError, match="already registered"):
        bus.register_node(node_a)

    assert {n.robot_id for n in bus.discover_nodes(world_id="lab")} == {"arm_a", "cam_b"}
    assert [
        n.robot_id for n in bus.discover_nodes(world_id="lab", capability="perception.detect")
    ] == ["cam_b"]
    assert {n.robot_id for n in bus.discover_nodes(capability="manipulation.move")} == {
        "arm_a",
        "arm_c",
    }

    bus.unregister_node("cam_b")
    assert [n.robot_id for n in bus.discover_nodes(world_id="lab")] == ["arm_a"]
    assert len(joined) == 3 and len(left) == 1
    bus.close()


def test_receipt_after_deadline_is_late_even_if_waiter_wakes_later(monkeypatch):

    from somi.core.bus import memory_bus

    now = 10.0
    monkeypatch.setattr(memory_bus, "monotonic", lambda: now)
    bus = memory_bus.InMemoryBus()
    calls = []

    def handle(packet):
        nonlocal now
        calls.append(packet["action_id"])
        now = 12.0
        return {"ok": True}

    bus.advertise_service("robots/r/call", handle)
    packet = {"action_id": "once", "tool": "work"}
    with pytest.raises(PluginError, match="outcome unknown"):
        bus.call_service("robots/r/call", packet, timeout_s=1)
    assert bus.call_service("robots/r/call", packet, timeout_s=1) == {"ok": True}
    assert calls == ["once"]
