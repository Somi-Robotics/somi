import json
import sys

import pytest
import yaml
from typer.testing import CliRunner

from somi.cli.main import app
from somi.core.errors import ConfigError
from somi.core.extensions.catalog import validate_plugin_dir
from somi.core.workspace.paths import ensure_vault


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    root = tmp_path / "plugins"
    path = root / "calc"
    path.mkdir(parents=True)
    space = tmp_path / "vault"
    ensure_vault(space)
    monkeypatch.setenv("SOMI_PLUGIN_PATH", str(root))
    monkeypatch.setenv("SOMI_SPACE", str(space))
    (path / "plugin.yaml").write_text(
        """schema: somi.plugin/v1
id: calc
version: "1"
name: test
kind: capability
capabilities:
  - {id: calc, entrypoint: calc.py:build, permissions: []}
commands:
  - {id: double, capability: calc, tool: twice, en: Double value, zh: 数值翻倍}
""",
        encoding="utf8",
    )
    (path / "interface.yaml").write_text(
        """schema: somi.interface/v1
plugin: {id: calc, version: "1", kind: capability}
tools:
  - name: twice
    summary: Twice
    params:
      n: {type: int, range: [1, 10]}
    safety: {read_only: true, risk: low}
""",
        encoding="utf8",
    )
    (path / "calc.py").write_text(
        'raise RuntimeError("unexpected import")\ndef build(*,context): pass'
    )
    return path, space


def test_metadata_only_and_grants(plugin):
    path, _space = plugin
    validate_plugin_dir(path)
    run = CliRunner()
    for args in [["list"], ["calc", "--help"], ["calc", "double", "--help"]]:
        r = run.invoke(app, ["--lang", "zh-CN", "ext", *args])
        assert r.exit_code == 0 and "数值翻倍" in r.output, r.output
    r = run.invoke(app, ["ext", "calc", "double", "--args", '{"n":3}'])
    assert r.exit_code == 2 and "denied" in r.output, r.output
    manifest = path / "plugin.yaml"
    data = yaml.safe_load(manifest.read_text(encoding="utf8"))
    data["commands"] *= 2
    manifest.write_text(yaml.safe_dump(data))
    with pytest.raises(ConfigError, match="duplicate command"):
        validate_plugin_dir(path)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux process provider")
@pytest.mark.parametrize("mode", ["process", "isolated"])
def test_extension_execution(plugin, mode):
    import os

    if mode == "isolated" and not os.environ.get("SOMI_TEST_BWRAP"):
        pytest.skip("requires enabled user namespaces")
    path, space = plugin
    grant = space / "plugin_grants.yaml"
    grant.write_text(f'calc: {{plugin: calc, version: "1", execution: {mode}, permissions: []}}')
    private = space / "charter.yaml"
    (path / "calc.py").write_text(f"""
from pathlib import Path
import os, socket
def build(*,context):
    def twice(args):
        if {mode!r}=="isolated":
            assert all(name=="lo" for _,name in socket.if_nameindex())
        return dict(value=2*args["n"],
                    visible=Path({str(private)!r}).exists(),host="SOMI_SPACE" in os.environ)
    return dict(twice=twice)
""")
    run = CliRunner()
    prefix = ["ext", "calc", "double", "--args"]
    assert run.invoke(app, [*prefix, '{"n":11}']).exit_code == 2
    r = run.invoke(app, [*prefix, '{"n":3}'])
    assert r.exit_code == 0, r.output
    assert json.loads(r.output) == dict(value=6, visible=mode == "process", host=False)
    from threading import Event

    from somi.cli.commands.ext import dispatch

    cancelled = Event()
    cancelled.set()
    with pytest.raises(ConfigError, match="cancelled"):
        dispatch(space, "calc", "double", '{"n":3}', token=cancelled)
    grant.write_text("{}")
    assert run.invoke(app, [*prefix, '{"n":3}']).exit_code == 2
