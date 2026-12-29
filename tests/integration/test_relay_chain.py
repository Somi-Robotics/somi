"""Exercise the public demo registration and optional large-asset test."""

import json
import os

import pytest

from somi.core.extensions.catalog import PluginCatalog


def test_relay_offline_registration():
    demo = PluginCatalog.discover().get_demo("relay")
    assert demo.spec.robots == 4
    assert demo.spec.supports_llm
    for name in ("assembly.py", "delivery.py", "guidance.py", "relay_control.py"):
        assert (demo.plugin.plugin_dir / name).is_file()


@pytest.mark.skipif(os.getenv("SOMI_TEST_RELAY") != "1", reason="Needs G1, VX300S and offscreen GL")
def test_relay_chain(tmp_path):
    demo = PluginCatalog.discover().get_demo("relay")
    assert demo.run(gui=False, space=tmp_path / "relay") == 0
    rows = [
        json.loads(line)
        for path in tmp_path.glob("relay/scenes/relay/*/audit/session.jsonl")
        for line in path.read_text().splitlines()
    ]
    calls = [r for r in rows if r["event_type"] == "tool_call"]
    assert {r["robot_id"] for r in calls} == {"arm_left", "arm_right", "cart_01", "torso_hand_01"}
    assert len({(r["task_id"], r["run_id"]) for r in calls}) == 1
    assert all(r["task_id"] and r["run_id"] and r["action_id"] for r in calls)


@pytest.mark.skipif(os.getenv("SOMI_TEST_RELAY") != "1", reason="Needs Relay assets")
def test_relay_interlocks(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from somi.core.errors import GuardRejectionError, PluginError, SomiError
    from somi.core.resources import VENDOR_DIR
    from somi.plugins.scenes.relay import assemble, assembly, relay_control

    monkeypatch.setattr(assemble, "VENDOR_DIR", VENDOR_DIR)
    session, cell = assembly.build(tmp_path)
    try:
        before = cell.world.tick
        for arm in ("arm_left", "arm_right"):
            tools = {t.name for t in cell.members[arm].registry.list_tools()}
            assert "search_experience" in tools and "move_to_pose" not in tools
        session.brain = SimpleNamespace(
            run=lambda *a, **kw: SimpleNamespace(turns=1, completed=True), close=lambda: None
        )
        with pytest.raises(PluginError, match="Incomplete physical relay"):
            relay_control.run_task(session, cell)
        session.brain = None
        ids, token = session.identity.new_run(), session.token
        with session.task(ids, token):
            with pytest.raises(GuardRejectionError):
                session.dispatch("cart_01__drive_to_dock", {}, token=token)
            with monkeypatch.context() as stage:
                stage.setitem(cell.status, "arm_right", "holding")
                cell.target = (0, 0)
                cell.rim_version = cell.members["arm_left"].cameras.require("load")
                cell.rim_time = cell.world.data.time - 31
                with pytest.raises(GuardRejectionError, match="Expired rim"):
                    session.dispatch("arm_right__insert_peg", {}, token=token)
                cell.rim_time = cell.world.data.time
                session.set_cameras("arm_left", [])
                with pytest.raises(GuardRejectionError, match="Camera unavailable"):
                    session.dispatch("arm_right__insert_peg", {}, token=token)
            assert cell.observe_cart(None, "arm_left__load") is None
            session.set_cameras("arm_right", [])
            session.set_cameras("torso_hand_01", [])
            with monkeypatch.context() as stage:
                stage.setitem(cell.status, "arm_left", "clear")
                stage.setitem(cell.status, "arm_right", "clear")
                with pytest.raises(GuardRejectionError, match="No peer guidance"):
                    session.dispatch("cart_01__drive_to_dock", {}, token=token)
                stage.setitem(cell.status, "cart", "parked")
                stage.setitem(cell.status, "g1", "turned")
                with pytest.raises(GuardRejectionError, match="Camera unavailable"):
                    session.dispatch("torso_hand_01__inspect_tray", {}, token=token)
            assert cell.world.tick == before
            session.focus = "cart_01"

            def stop(tick):
                cell.world.tick_observer = None
                session.takeover(ids)

            cell.world.tick_observer = stop
            with pytest.raises(SomiError):
                session.dispatch("arm_left__pick_cup", {}, token=token)
            assert token.is_set() and cell.fault
            assert session.current.arbiter.human_active
            assert not cell.members["arm_left"].arbiter.human_active
    finally:
        session.close()
