from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from somi.cli.main import app
from somi.core.audit import AuditEvent, AuditLogger
from somi.core.errors import ConfigError, GuardRejectionError
from somi.core.events import EventStream
from somi.core.extensions.catalog import PluginCatalog, RegisteredPlugin
from somi.core.runtime.assembly import SomiRuntime


def test_services_are_discovered_but_not_granted_to_external_code(tmp_path, monkeypatch):
    monkeypatch.setenv("SOMI_HOME", str(tmp_path))
    monkeypatch.delenv("SOMI_SLEEP", raising=False)
    runner = CliRunner()
    cat = PluginCatalog.discover()
    reg = cat.get_plugin("sleep")
    assert reg.manifest.service.switchable
    assert not cat.service("sleep").enabled()
    external = PluginCatalog([RegisteredPlugin(reg.manifest, tmp_path, "user")])
    with pytest.raises(ConfigError):
        external.service("sleep")
    for command, enabled in [("enable", True), ("disable", False)]:
        assert runner.invoke(app, ["plugin", command, "sleep"]).exit_code == 0
        assert cat.service("sleep").enabled() == enabled
    for name in ("body_history", "tui"):
        assert runner.invoke(app, ["plugin", "disable", name]).exit_code == 0
        with pytest.raises(ConfigError, match="disabled"), cat.open_service(name, tmp_path):
            pass
        assert runner.invoke(app, ["plugin", "enable", name]).exit_code == 0


def test_bounded_subscription_filters_independently():
    stream = EventStream(2)
    first = stream.subscribe("action.failed")
    second = stream.subscribe()
    for name in ("task.started", "action.failed", "task.failed"):
        stream.emit(name, robot_id="r", world_id="w", task_id="t", run_id="u")
    assert [e.name for e in first.poll()] == ["action.failed"]
    assert first.dropped == 1 and first.poll() == []
    assert [e.sequence for e in second.poll()] == [2, 3]
    assert stream.subscribe().poll() == []


def test_real_events_and_rejection(tmp_path):
    rt = SomiRuntime.build(space_dir=tmp_path / "robot", body="arm6dof", brain_mode="disabled")
    sub = rt.events.subscribe()
    try:
        with rt.identity.run() as ids, rt.arbiter.task_context(ids.task_id, ids.run_id):
            rt.arbiter.dispatch("get_body_state", {}, actor="demo")
            with pytest.raises(GuardRejectionError):
                rt.arbiter.dispatch("move_to_pose", dict(x=0.1, y=0.1, z=-1), actor="demo")
        events = sub.poll()
        assert events[0].name == "task.started" and events[-1].name == "task.ended"
        assert {"observation.updated", "action.rejected"} <= {e.name for e in events}
        assert all(e.run_id == ids.run_id and not hasattr(e, "args") for e in events)
    finally:
        rt.close()


def test_measured_history_groups_and_deduplicates(tmp_path: Path):
    log = AuditLogger(tmp_path / "audit" / "session.jsonl")
    common = dict(actor="demo", robot_id="r", world_id="w", embodiment_id="arm", run_id="run")
    event = AuditEvent(
        **common,
        event_type="tool_call",
        action_id="move",
        tool="move_to_pose",
        args=dict(x=-0.01, y=0.01, z=0.12),
        reached_pos_m=(-0.013, 0.014, 0.12),
    )
    log.record(event)
    log.record(event)
    log.record(event.model_copy(update=dict(action_id="missing", reached_pos_m=None)))
    log.record(event.model_copy(update=dict(robot_id="other")))
    log.record(
        AuditEvent(
            **common,
            event_type="peer_observation",
            action_id="peer",
            args=dict(
                observer="b",
                sensor="wrist",
                subject="r/pinch",
                calibration="1",
                body_calibration="2",
            ),
            peer_residual_m=0.003,
        )
    )
    log.record(
        AuditEvent(
            **common,
            event_type="tool_call",
            action_id="grip",
            tool="set_gripper",
            args=dict(state="close"),
            grasp_confirmed=False,
        )
    )
    before = log.path.read_bytes()
    result = CliRunner().invoke(app, ["robot", "history", "--space", str(tmp_path)])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert len(data["profiles"]) == 2 and data["duplicates"] == 1
    arm = data["profiles"][0]
    assert arm["regions"] == [dict(cell_xyz=[-1, 0, 1], mean_mm=5, max_mm=5, samples=1)]
    assert arm["peers"][0]["mean_mm"] == 3 and arm["unconfirmed"] == arm["unmeasured"] == 1
    assert log.path.read_bytes() == before


def test_standalone_history_survives_shutdown(tmp_path):
    from somi.plugins.services.body_history.service import history

    root = tmp_path / "arm"
    for _ in range(2):
        rt = SomiRuntime.build(space_dir=root, body="arm6dof", brain_mode="disabled")
        try:
            with rt.identity.run():
                rt.arbiter.dispatch(
                    "move_to_pose", dict(x=0.25, y=0.18, z=0.16, speed_scale=0.25), actor="demo"
                )
        finally:
            rt.close()
    profile = history(root)["profiles"][0]
    assert profile["regions"][0]["samples"] == 2
    assert sum(r["samples"] for r in profile["daily"]) == 2


def test_managed_builtin_rolls_back_and_closes_once(tmp_path, monkeypatch):
    from types import SimpleNamespace

    cat = PluginCatalog.discover()
    events = []

    def start():
        events.append("start")

    def fail():
        raise RuntimeError("startup failed")

    instance = SimpleNamespace(start=start, close=lambda: events.append("close"))
    monkeypatch.setattr(cat, "service", lambda name: instance)
    with cat.open_service("sleep", tmp_path) as session:
        assert session.provider is instance
    session.close()
    assert events == ["start", "close"]
    instance.start = fail
    with pytest.raises(RuntimeError), cat.open_service("sleep", tmp_path):
        pass
    assert events == ["start", "close", "close"]


@pytest.fixture
def external_service(tmp_path, monkeypatch):
    from somi.core.extensions import install_plugin
    from somi.core.workspace.paths import ensure_vault

    root = tmp_path / "external"
    root.mkdir()
    space = tmp_path / "space"
    ensure_vault(space)
    monkeypatch.setenv("SOMI_HOME", str(tmp_path / "home"))
    (root / "plugin.yaml").write_text("""schema: somi.plugin/v1
id: count_local
kind: service
version: "1"
name: demo
service:
  entrypoint: worker.py:build
  commands: [count]
  permissions: []
""")
    (root / "worker.py").write_text(f"""
from pathlib import Path
import os
def build(*,context):
    def count(data):
        return dict(n=len(data["values"]),visible=Path({str(space / "charter.yaml")!r}).exists(),
                    host="SOMI_HOME" in os.environ)
    return dict(count=count)
""")
    install_plugin(root)
    return PluginCatalog.discover(), space


def test_external_no_fallback_or_revoked(external_service, monkeypatch):
    from somi.core.extensions import services

    cat, space = external_service
    with pytest.raises(ConfigError), cat.open_service("count_local", space):
        pass
    grant = space / "plugin_grants.yaml"
    grant.write_text(
        'count_local: {plugin: count_local, version: "1", permissions: [], execution: process}'
    )
    with pytest.raises(ConfigError), cat.open_service("count_local", space):
        pass
    grant.write_text(grant.read_text().replace("process", "isolated"))

    def worker(reg, entry, commands, check, **options):
        assert options["isolated"]

        def call(data):
            grant.unlink()
            check()

        return {"count": call}

    monkeypatch.setattr(services, "worker_handlers", worker)
    with (
        cat.open_service("count_local", space) as session,
        pytest.raises(ConfigError, match="revoked"),
    ):
        for value in [float("nan"), "x" * (1024**2 + 1)]:
            with pytest.raises(ConfigError, match=r"finite|budget"):
                session.call("count", {"value": value})
            assert grant.exists()
        session.call("count", {})


def test_external_real_isolation(external_service):
    import os

    if not os.getenv("SOMI_TEST_BWRAP"):
        pytest.skip("requires enabled user namespaces")
    cat, space = external_service
    (space / "plugin_grants.yaml").write_text(
        'count_local: {plugin: count_local, version: "1", permissions: [], execution: isolated}'
    )
    with cat.open_service("count_local", space) as session:
        assert session.call("count", {"values": [1, 2]}) == dict(n=2, visible=False, host=False)


def test_interface_gate_before_robot_start(tmp_path, monkeypatch):
    monkeypatch.setenv("SOMI_HOME", str(tmp_path))
    runner = CliRunner()
    cat = PluginCatalog.discover()
    reg = cat.get_plugin("tui")
    assert reg.manifest.kind == "interface"
    assert runner.invoke(app, ["plugin", "doctor", "tui"]).exit_code == 0
    assert runner.invoke(app, ["plugin", "disable", "tui"]).exit_code == 0
    monkeypatch.setattr(SomiRuntime, "build", lambda **kw: pytest.fail("unexpected startup"))
    result = runner.invoke(app, ["tui", "--body", "cartesian"])
    assert result.exit_code == 2 and "plugin enable tui" in result.output
    external = PluginCatalog([RegisteredPlugin(reg.manifest, tmp_path, "user")])
    with pytest.raises(ConfigError, match="built-in"):
        external.open_interface("tui", tmp_path)


def test_service_disabled_does_not_grant_on_enable(external_service):
    from somi.core.extensions.services import set_enabled

    cat, space = external_service
    assert not set_enabled(cat, "count_local", False)
    with pytest.raises(ConfigError, match="disabled"), cat.open_service("count_local", space):
        pass
    assert set_enabled(cat, "count_local", True)
    with pytest.raises(ConfigError, match="grant"), cat.open_service("count_local", space):
        pass
