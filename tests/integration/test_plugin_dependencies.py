from types import SimpleNamespace

import pytest
import yaml
from typer.testing import CliRunner

from somi.cli.main import app
from somi.contracts.plugin import Dependencies
from somi.core.errors import ConfigError, PluginError
from somi.core.extensions.catalog import PluginCatalog, RegisteredPlugin, remove_plugin
from somi.core.extensions.services import set_enabled
from somi.sdk import PluginFiles, install_plugin, scaffold_plugin


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("SOMI_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SOMI_PLUGIN_PATH", raising=False)


def graph(edges, tmp_path):
    template = PluginCatalog.discover().get_plugin("rl")
    return PluginCatalog(
        [
            RegisteredPlugin(
                template.manifest.model_copy(
                    update={
                        "id": key,
                        "dependencies": Dependencies(plugins={k: ">=0.1" for k in values}),
                    }
                ),
                tmp_path / key,
                "builtin",
            )
            for key, values in edges.items()
        ]
    )


def test_dependency_order_and_rollback(tmp_path, monkeypatch):
    cat = graph({"a": "cb", "b": "d", "c": "d", "d": ""}, tmp_path)
    log = []

    def factory(key):
        def start():
            log.append(key)
            if key == "a":
                raise RuntimeError("failed")

        return SimpleNamespace(start=start, close=lambda: log.append("-" + key))

    monkeypatch.setattr(cat, "service", factory)
    with pytest.raises(RuntimeError, match="failed"), cat.open_service("a", tmp_path):
        pytest.fail("unexpected activation")
    assert log == ["d", "b", "c", "a", "-a", "-c", "-b", "-d"]
    with pytest.raises(ConfigError, match="requires d"):
        set_enabled(cat, "d", False)
    with pytest.raises(ConfigError, match="a -> b -> a"):
        graph({"a": "b", "b": "a"}, tmp_path).get_plugin("a").require_dependencies()


def test_feature_scope_and_diagnostics(tmp_path):
    cat = PluginCatalog.discover()
    set_enabled(cat, "dream", False)
    reg = cat.get_plugin("scene_relay")
    assert not any("dream" in e for e in reg.plan(cat.get_demo("relay").spec).errors)
    runner = CliRunner()
    result = runner.invoke(app, ["plugin", "deps", "relay_learning"])
    assert result.exit_code and "dream" in result.output and "disabled" in result.output
    assert "relay_learning" in runner.invoke(app, ["plugin", "tree"]).output
    assert "dream" in runner.invoke(app, ["plugin", "doctor"]).output
    set_enabled(cat, "dream", True)


def write_spec(folder, **changes):
    path = folder / "plugin.yaml"
    data = yaml.safe_load(path.read_text())
    data.update(changes)
    path.write_text(yaml.safe_dump(data))


def test_external_upgrade_and_storage(tmp_path):
    base = scaffold_plugin(tmp_path, "base_unit")
    source = scaffold_plugin(tmp_path, "consumer")
    write_spec(
        source,
        schema="somi.plugin/v2",
        dependencies=dict(
            plugins={"base_unit": "<1"},
            optional={"absent": ">0"},
            python={"packaging": ">=23"},
            runtime={"somi": ">=0.0.1"},
        ),
    )
    with pytest.raises(ConfigError, match="missing plugin"):
        install_plugin(source)
    install_plugin(base)
    dest = install_plugin(source)
    cat = PluginCatalog.discover()
    reg = cat.get_plugin("consumer")
    assert reg.plan().warnings and not reg.plan().errors
    files = PluginFiles(reg, tmp_path / "vault")
    assert files.resources.read_yaml("defaults.yaml") == {}
    for area in [files.storage, files.cache, files.config]:
        area.write_text("sub/value", "saved")
    with pytest.raises(ConfigError, match="consumer requires"):
        remove_plugin("base_unit")
    write_spec(base, version="1.0")
    with pytest.raises(ConfigError, match="consumer requires"):
        install_plugin(base, force=True)
    assert PluginCatalog.discover().get_plugin("base_unit").manifest.version == "0.1.0"
    write_spec(source, version="0.2.0")
    (source / "resources/defaults.yaml").write_text("size: 3")
    install_plugin(source, force=True)
    assert files.resources.read_yaml("defaults.yaml") == {"size": 3}
    for args in [["resources"], ["config"], ["cache", "clean"]]:
        result = CliRunner().invoke(app, ["plugin", *args, "consumer"])
        assert result.exit_code == 0, result.output
    assert not files.cache.root.exists()
    remove_plugin("consumer")
    assert not dest.plugin_dir.exists()
    assert files.storage.read_text("sub/value") == files.config.read_text("sub/value") == "saved"
    remove_plugin("base_unit")


def test_file_boundaries(tmp_path):
    files = PluginFiles(PluginCatalog.discover().get_plugin("studio"), tmp_path / "space")
    for bad in ["../other", "/etc", "a/../b", "C:/private", "a\\b", ""]:
        with pytest.raises(PluginError):
            files.storage.write_text(bad, "bad")
    files.storage.write_text("ok", "1")
    try:
        (files.storage.root / "link").symlink_to(tmp_path, target_is_directory=True)
    except OSError:
        pytest.skip("Symlinks unavailable")
    with pytest.raises(PluginError):
        files.storage.write_text("link/other", "bad")
    assert not (tmp_path / "other").exists()


def test_offline_checks(tmp_path):
    source = scaffold_plugin(tmp_path, "probe")
    write_spec(
        source,
        requires_capabilities=["missing.test"],
        dependencies={
            "python": {"packaging": "<1"},
            "assets": ["unknown"],
            "runtime": {"somi": ">100"},
        },
    )
    cat = PluginCatalog.discover(extra_roots=[tmp_path])
    errors = cat.get_plugin("probe").plan().errors
    assert len(errors) == 4
    with pytest.raises(ValueError):
        Dependencies(plugins={"probe": "latest"})


def test_capability_files_require_active_authorized_write(tmp_path):
    from somi.core.audit import AuditLogger
    from somi.core.extensions.permissions import CapabilityHost

    reg = PluginCatalog.discover().get_plugin("studio")
    cap = SimpleNamespace(
        plugin=reg, id="test", spec=SimpleNamespace(permissions={"storage.write"})
    )
    host = CapabilityHost(
        cap,
        SimpleNamespace(check_cancelled=lambda: None),
        AuditLogger(tmp_path / "events.jsonl"),
        None,
        tmp_path,
    )
    ctx = host.context
    with pytest.raises(PluginError, match="Undeclared"):
        ctx.assets.files("g1")
    assert "Somi" in ctx.resources.read_text("index.html")

    def write(args):
        ctx.storage.write_text("out", "test")
        return {}

    handlers = host.wrap(
        {"query": write, "save": write, "cache": lambda _: ctx.cache.write_text("bad", "1")},
        {"query"},
    )
    for op in [write, handlers["query"], handlers["cache"]]:
        with pytest.raises(PluginError, match="denied"):
            op({})
    handlers["save"]({})
    assert PluginFiles(reg, tmp_path).storage.read_text("out") == "test"
    assert not PluginFiles(reg, tmp_path / "other").storage.root.exists()
    host.close()
    with pytest.raises(PluginError, match="revoked"):
        handlers["save"]({})


def test_active_body_must_supply_capability(tmp_path):
    from somi.sdk import SomiRuntime

    base = scaffold_plugin(tmp_path, "provider")
    install_plugin(base)
    other = scaffold_plugin(tmp_path, "receiver")
    spec = other / "interface.yaml"
    spec.write_text(spec.read_text().replace("manipulation.move_to_pose", "fixture.custom"))
    write_spec(other, requires_capabilities=["manipulation.move_to_pose"])
    install_plugin(other)
    with pytest.raises(ConfigError, match="requires active capabilities"):
        SomiRuntime.build(space_dir=tmp_path / "vault", body="receiver", brain_mode="disabled")
