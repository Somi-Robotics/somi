"""Integration tests for unified ROS 2-style CLI and external plugin lifecycle."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from somi.cli.main import app
from somi.core.errors import GuardRejectionError
from somi.core.runtime.assembly import SomiRuntime

runner = CliRunner()


def test_unified_cli_discovery_and_doctor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SOMI_HOME", str(tmp_path / "home"))
    vault = tmp_path / "vault"
    assert runner.invoke(app, ["init", str(vault)]).exit_code == 0

    for args, expected in (
        (["doctor", "--space", str(vault)], "Somi Doctor"),
        (["robot", "list"], "vx300s"),
        (["robot", "info", "cartesian"], "sim_tabletop_cartesian_v1"),
        (["scene", "list"], "dual_handover"),
        (["scene", "info", "dual_vx300s"], "dual_handover"),
        (["scene", "check", "tabletop"], '"ok": true'),
        (["demo", "list"], "pick_place"),
        (["plugin", "list"], "mujoco_vx300s"),
        (["asset", "list"], "vx300s"),
        (["capability", "list"], "vision_tabletop"),
        (["experience", "list", "--space", str(vault)], "Experiences"),
        (["audit", "list", "--space", str(vault)], "Audit Logs"),
        (["config", "list"], "SOMI_LLM_API_KEY"),
    ):
        res = runner.invoke(app, args)
        assert res.exit_code == 0, f"{args} failed: {res.stdout}"
        assert expected in res.stdout

    # Secret must always be redacted from config output
    marker = "synthetic-redaction-marker"
    monkeypatch.setenv("SOMI_LLM_API_KEY", marker)
    cfg = runner.invoke(app, ["config", "get", "SOMI_LLM_API_KEY"])
    assert cfg.exit_code == 0
    assert marker not in cfg.stdout


def test_external_plugin_full_lifecycle_without_core_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SOMI_HOME", str(tmp_path / "somi_home"))
    src_root = tmp_path / "external_src"
    vault = tmp_path / "vault"
    assert runner.invoke(app, ["init", str(vault)]).exit_code == 0

    # 1. Scaffold, validate, and install an external robot plugin.
    c = runner.invoke(app, ["plugin", "create", "ext_bot", "--dir", str(src_root)])
    assert c.exit_code == 0, c.stdout
    plugin_dir = src_root / "ext_bot"

    chk = runner.invoke(app, ["plugin", "check", str(plugin_dir)])
    assert chk.exit_code == 0, chk.stdout

    inst = runner.invoke(app, ["plugin", "install", str(plugin_dir)])
    assert inst.exit_code == 0, inst.stdout

    # 2. Immediately discoverable by robot, plugin, and demo commands.
    robots = runner.invoke(app, ["robot", "list"])
    assert robots.exit_code == 0 and "ext_bot" in robots.stdout

    state = runner.invoke(app, ["robot", "state", "ext_bot", "--space", str(vault)])
    assert state.exit_code == 0 and "ext_ext_bot_v1" in state.stdout

    demo = runner.invoke(app, ["demo", "run", "ext_bot_demo", "--space", str(vault)])
    assert demo.exit_code == 0 and "reached=[0.1, 0.1, 0.2]" in demo.stdout

    # 3. Guard & Charter still strictly govern the external plugin.
    rt = SomiRuntime.build(
        space_dir=vault,
        body="ext_bot",
        vision=False,
        require_brain=False,
    )
    try:
        with pytest.raises(GuardRejectionError):
            rt.arbiter.dispatch("move_to_pose", {"x": 0.0, "y": 0.0, "z": -0.5})
    finally:
        rt.close()

    # 4. Uninstall cleanly without affecting built-in plugins.
    from somi.core.extensions.loader import _LOADED_MODULES

    assert any("ext_bot" in path.parts for path in _LOADED_MODULES)
    rem = runner.invoke(app, ["plugin", "remove", "ext_bot"])
    assert not any("ext_bot" in path.parts for path in _LOADED_MODULES)
    assert rem.exit_code == 0, rem.stdout
    bad_rem = runner.invoke(app, ["plugin", "remove", "mujoco_vx300s"])
    assert bad_rem.exit_code == 2


@pytest.fixture
def sensor_plugin(tmp_path, monkeypatch):
    import yaml

    from somi.core.extensions.scaffold import scaffold_plugin

    monkeypatch.setenv("SOMI_HOME", str(tmp_path / "home"))
    src = scaffold_plugin(tmp_path / "plugins", "sensor_bot")
    path = src / "plugin.yaml"
    spec = yaml.safe_load(path.read_text(encoding="utf-8"))
    spec["robots"][0]["capabilities"] = ["sample_sensor"]
    spec["capabilities"] = [
        dict(id="sample_sensor", interface="sensor.yaml", entrypoint="sensor.py:build")
    ]
    path.write_text(yaml.safe_dump(spec), encoding="utf-8")
    (src / "sensor.yaml").write_text("""schema: somi.interface/v1
plugin: {id: sample_sensor, kind: capability, version: 0.1.0}
tools:
  - name: sample
    summary: Read sensor
    params:
      channel: {type: int, range: [0, 2]}
    safety: {risk: low, requires_trust: L1, read_only: true}
""")
    (src / "sensor.py").write_text(
        'def build(*,backend):\n    return {"sample":lambda args: {"channel":args["channel"]}}\n'
    )
    return src


def test_declared_capability_is_registered_and_guarded(tmp_path, sensor_plugin):
    from somi.core.extensions.catalog import install_plugin

    src = sensor_plugin
    install_plugin(src)
    rt = SomiRuntime.build(space_dir=tmp_path / "vault", body="sensor_bot", require_brain=False)
    try:
        assert rt.arbiter.dispatch("sample", {"channel": 1}) == {"channel": 1}
        with pytest.raises(GuardRejectionError):
            rt.arbiter.dispatch("sample", {"channel": 10})
        assert any(e.tool == "sample" and e.event_type == "tool_call" for e in rt.audit.read_all())
    finally:
        rt.close()


def test_pick_place_cli_options(tmp_path, monkeypatch):
    from somi.core.extensions.catalog import RegisteredDemo

    seen = {}

    def run(self, **options):
        seen.update(options)
        return 0

    monkeypatch.setattr(RegisteredDemo, "run", run)
    log = tmp_path / "audit.jsonl"
    res = runner.invoke(
        app,
        [
            "demo",
            "run",
            "pick_place",
            "--llm",
            "--vision",
            "--no-task-hints",
            "--audit-path",
            str(log),
        ],
    )
    assert res.exit_code == 0, res.output
    assert seen["vision"] and seen["llm"] and not seen["task_hints"] and seen["audit_path"] == log
    assert runner.invoke(app, ["demo", "run", "pick_place", "--task", "hello"]).exit_code == 2


@pytest.mark.parametrize("stage", ["normal", "startup_error", "revoke", "inflight"])
def test_managed_plugin_lifecycle(tmp_path, sensor_plugin, monkeypatch, stage):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from unittest.mock import Mock

    from somi.core.bus import InMemoryBus
    from somi.core.extensions.catalog import RegisteredCapability, install_plugin
    from somi.core.extensions.lifecycle import ManagedCapability

    install_plugin(sensor_plugin)
    entered = Event()
    calls = []
    backend = Mock(embodiment_id="fake")
    backend.close.side_effect = lambda: calls.append("backend")

    def sample(args):
        if stage == "inflight":
            entered.set()
            assert backend.cancel_event.wait(3)
        return args

    def start():
        calls.append("start")
        if stage == "startup_error":
            raise RuntimeError("failed start")

    instance = ManagedCapability({"sample": sample}, lambda: calls.append("stop"), start)
    monkeypatch.setattr(RegisteredCapability, "load_handlers", lambda self, **kw: instance)

    def build():
        return SomiRuntime.build(
            space_dir=tmp_path / "vault",
            body="sensor_bot",
            brain_mode="disabled",
            backend_override=backend,
        )

    if stage == "startup_error":
        with pytest.raises(RuntimeError, match="failed start"):
            build()
        assert calls == ["start", "stop"]
        return
    rt = build()
    bus = InMemoryBus()
    rt.connect_bus(bus)
    assert any(t.name == "sample" for t in bus.discover_nodes()[0].tools)
    try:
        if stage == "inflight":
            with ThreadPoolExecutor() as pool:
                result = pool.submit(rt.arbiter.dispatch, "sample", {"channel": 1})
                assert entered.wait(3)
                rt.revoke_capability("sample_sensor")
                with pytest.raises(GuardRejectionError):
                    result.result(timeout=3)
        elif stage == "revoke":
            rt.revoke_capability("sample_sensor")
        if stage != "normal":
            assert all(t.name != "sample" for t in bus.discover_nodes()[0].tools)
            with pytest.raises(GuardRejectionError, match="revoked"):
                rt.arbiter.dispatch("sample", {"channel": 1})
            backend.execute.assert_not_called()
    finally:
        rt.close()
        rt.close()
    assert calls == ["start", "stop", "backend"]


@pytest.mark.parametrize(
    "case", ["missing", "version", "policy", "legacy", "downgrade", "allowed", "write"]
)
def test_capability_permissions(tmp_path, sensor_plugin, case):
    import yaml

    from somi.core.audit import AuditLogger
    from somi.core.errors import ConfigError, PluginError
    from somi.core.extensions.catalog import install_plugin
    from somi.core.workspace.paths import ensure_vault

    vault = tmp_path / "vault"
    ensure_vault(vault)
    requested = ["robot.observe", "audit.read", "experience.propose"]
    manifest = sensor_plugin / "plugin.yaml"
    spec = yaml.safe_load(manifest.read_text())
    if case not in ("legacy", "downgrade"):
        spec["capabilities"][0]["permissions"] = requested
    manifest.write_text(yaml.safe_dump(spec))
    if case == "write":
        interface = sensor_plugin / "sensor.yaml"
        interface.write_text(interface.read_text().replace("read_only: true", "read_only: false"))
    marker = tmp_path / "loaded"
    (sensor_plugin / "sensor.py").write_text(f"""from pathlib import Path
from somi.sdk import CapabilityContext
Path({str(marker)!r}).touch()
def build(*,context:CapabilityContext):
    def sample(args):
        if args["channel"]==1:
            return context.propose("grasping","test","verify contact")
        return {{"state":context.observe(),"audit":context.read_audit(),"saved":context.observe}}
    return {{"sample":sample}}
""")
    install_plugin(sensor_plugin)
    charter = vault / "charter.yaml"
    policy = yaml.safe_load(charter.read_text())
    policy["plugin_policy"] = {
        "allowed": [] if case == "policy" else requested,
        "allow_legacy_capabilities": case != "legacy",
    }
    charter.write_text(yaml.safe_dump(policy))
    if case not in ("missing", "legacy"):
        (vault / "plugin_grants.yaml").write_text(
            yaml.safe_dump(
                {
                    "sample_sensor": {
                        "plugin": "sensor_bot",
                        "version": "0.2.0" if case == "version" else "0.1.0",
                        "permissions": requested,
                    }
                }
            )
        )

    def build():
        return SomiRuntime.build(space_dir=vault, body="sensor_bot", brain_mode="disabled")

    if case not in ("allowed", "write"):
        with pytest.raises(ConfigError, match="denied"):
            build()
        assert not marker.exists()
        assert AuditLogger(vault / "audit/session.jsonl").read_all()[-1].outcome == "rejected"
        return
    rt = build()
    try:
        if case == "write":
            result = rt.arbiter.dispatch("sample", {"channel": 1})
            assert "candidate" in str(result)
            return
        with pytest.raises(PluginError, match="Permission denied"):
            rt.arbiter.dispatch("sample", {"channel": 1})
        from somi.core.audit import AuditEvent

        rt.audit.record(
            AuditEvent(event_type="tool_call", actor="peer", robot_id="peer", tool="private")
        )
        result = rt.arbiter.dispatch("sample", {"channel": 0})
        assert result["audit"] and all(e["tool"] != "private" for e in result["audit"])
        assert result["state"]["frame"] == "base_link"
        assert all(
            set(e) == {"timestamp", "event_type", "tool", "outcome"} for e in result["audit"]
        )
        with pytest.raises(PluginError):
            result["saved"]()
        rt.revoke_capability("sample_sensor")
        with pytest.raises(PluginError):
            result["saved"]()
        assert any(e.rule == "plugin.revoke" for e in rt.audit.read_all())
    finally:
        rt.close()


@pytest.mark.parametrize(
    "permissions", [None, ["robot.execute"], ["experience.approve"], ["charter.modify"]]
)
def test_invalid_capability_permissions(permissions):
    from pydantic import ValidationError

    from somi.contracts import PluginManifest

    with pytest.raises(ValidationError):
        PluginManifest.model_validate(
            dict(
                schema="somi.plugin/v1",
                id="test",
                name="test",
                kind="capability",
                version="1",
                capabilities=[dict(id="test", permissions=permissions)],
            )
        )


def test_audit_failure_blocks_capability(tmp_path, sensor_plugin, monkeypatch):
    from somi.core.extensions.catalog import install_plugin

    install_plugin(sensor_plugin)
    rt = SomiRuntime.build(space_dir=tmp_path / "vault", body="sensor_bot", brain_mode="disabled")
    calls = []

    def failed(event):
        raise OSError("audit unavailable")

    try:
        with monkeypatch.context() as patch:
            patch.setattr(rt.audit, "record", failed)
            patch.setitem(rt.arbiter._handlers, "sample", lambda args: calls.append(args))
            with pytest.raises(OSError, match="audit unavailable"):
                rt.arbiter.dispatch("sample", {"channel": 1})
            assert calls == []
    finally:
        rt.close()


@pytest.mark.parametrize(
    "case", ["sdk", "dependency", "external_driver", "require_process", "process_grant"]
)
def test_plugin_activation_policy(tmp_path, sensor_plugin, case):
    import yaml

    from somi.core.workspace.paths import ensure_vault
    from somi.sdk import ConfigError, install_plugin

    path = sensor_plugin / "plugin.yaml"
    spec = yaml.safe_load(path.read_text())
    if case == "sdk":
        spec["sdk_api"] = "somi.sdk/v2"
        path.write_text(yaml.safe_dump(spec))
        with pytest.raises(ConfigError, match="sdk_api"):
            install_plugin(sensor_plugin)
        return
    if case == "dependency":
        spec["requires_modules"] = ["missing_somi_test_dependency"]
    if case == "process_grant":
        spec["capabilities"][0]["permissions"] = ["robot.observe"]
    path.write_text(yaml.safe_dump(spec))
    install_plugin(sensor_plugin)
    vault = tmp_path / "vault"
    ensure_vault(vault)
    path = vault / "charter.yaml"
    policy = yaml.safe_load(path.read_text())
    policy["plugin_policy"] = {
        "allow_external_drivers": case != "external_driver",
        "require_process": case == "require_process",
        "allowed": ["robot.observe"],
    }
    path.write_text(yaml.safe_dump(policy))
    if case == "process_grant":
        (vault / "plugin_grants.yaml").write_text(
            "sample_sensor: {plugin: sensor_bot, version: 0.1.0, execution: process, "
            "permissions: [robot.observe]}"
        )
    with pytest.raises(ConfigError, match=r"denied|disabled|missing dependencies"):
        SomiRuntime.build(space_dir=vault, body="sensor_bot", brain_mode="disabled")
