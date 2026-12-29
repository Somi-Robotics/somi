"""Check interaction code against heterogeneous devices and optional assembly."""

import ast
import re
import runpy
from importlib.util import resolve_name
from pathlib import Path
from unittest.mock import Mock

import pytest

from somi.core.runtime.assembly import SomiRuntime
from somi.core.runtime.session import SomiSession

ROOT = Path(__file__).resolve().parents[2]


def dependencies(text, package):
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        if isinstance(node, ast.ImportFrom):
            base = resolve_name("." * node.level + (node.module or ""), package)
            yield from (base + "." + alias.name for alias in node.names)


def violations(text, package):
    forbidden = (
        "mujoco",
        "somi.plugins.simulators.mujoco",
        "somi.plugins.drivers",
        "somi.plugins.scenes",
        "somi.plugins.demos",
        "sim.mujoco",
    )
    return [
        name
        for name in dependencies(text, package)
        if name.split(".")[0] == "mujoco"
        or name.startswith(tuple(f + "." for f in forbidden))
        or name in forbidden
    ]


def test_interface_imports():
    assert violations("from ... import drivers", "somi.plugins.interfaces.tui")
    assert violations("import somi.plugins.scenes.foo", "somi.plugins.interfaces.studio")
    for kind in ("tui", "studio"):
        folder = ROOT / "src/somi/plugins/interfaces" / kind
        for path in folder.rglob("*.py"):
            package = ".".join(path.parent.relative_to(ROOT / "src").parts)
            assert not violations(path.read_text(encoding="utf8"), package), path
        for path in folder.rglob("*.js"):
            assert not re.search(r"meta\.scene\s*[!=]=", path.read_text(encoding="utf8")), path


@pytest.mark.parametrize(
    "experience,memory", [(True, False), (False, True), (False, False), (True, True)]
)
def test_optional_runtime(tmp_path, experience, memory):
    factory = Mock()
    rt = SomiRuntime.build(
        space_dir=tmp_path / "space",
        brain_mode="disabled",
        backend_override=Mock(embodiment_id="sim_arm6dof_v1"),
        experience=experience,
        memory_enabled=memory,
        reflection=False,
        controller_factory=factory,
    )
    s = SomiSession.single(rt)
    try:
        assert s.brain is None and not s.replay("noop", s.token).hit
        assert (rt._memory is not None) == memory
        assert (rt._exp_engine is not None) == experience
        assert any("experience" in t.name for t in rt.registry.list_tools()) == experience
        factory.assert_not_called()
        assert rt.controller is factory.return_value
        factory.assert_called_once_with(rt)
    finally:
        s.close()


def test_external_device_ui(tmp_path, monkeypatch):
    from somi.plugins.interfaces.studio.commands import execute_local
    from somi.plugins.interfaces.studio.server import Studio

    monkeypatch.setenv("SOMI_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SOMI_PLUGIN_PATH", raising=False)
    runpy.run_path(str(ROOT / "scripts/check_device.py"))["install"](tmp_path)
    rt = SomiRuntime.build(space_dir=tmp_path / "space", body="weather_mast", minimal=True)
    s = SomiSession.single(rt)
    try:
        from somi.plugins.interfaces.tui.app import SomiTUI

        app = SomiTUI.from_session(s, model_name="offline")
        assert not app._supports_command("/nudge")
        assert not app._supports_command("/approve")
        ui = Studio(s, None, rt.catalog, "space", None)
        name = s.current.name
        assert ui.meta["displays"][name][1]["axes"] == ["E", "N"]
        assert ui.signals()[name]["heat"] == 290.5
        assert not ui.frames.cameras
        replies = []
        execute_local(s, "/state", s.token, lambda role, msg: replies.append(msg))
        assert "290.5 K" in replies[0]
        results = []
        execute_local(s, f"/move {name} 0 0 0", s.token, lambda role, msg: results.append(role))
        assert results == ["error"]
        policy = rt.backend.signal_access
        before = policy.versions()
        policy.select(["wind"])
        policy.select(["wind", "temperature"])
        assert "temperature" not in policy.filter(rt.backend.state(), before)
        ui.close()
    finally:
        s.close()


def test_failed_interactive_config_releases_session(tmp_path, monkeypatch):
    from somi.cli.interactive import open_session
    from somi.core.errors import ConfigError
    from somi.core.extensions.catalog import PluginCatalog

    session = Mock()
    session.configure_signals.side_effect = ConfigError("invalid")
    monkeypatch.setattr(SomiRuntime, "build", Mock(return_value=Mock()))
    monkeypatch.setattr(SomiSession, "single", Mock(return_value=session))
    with (
        pytest.raises(ConfigError),
        open_session(
            PluginCatalog.discover(),
            tmp_path,
            scene=None,
            body="cartesian",
            mode="disabled",
            signals=["invalid"],
        ),
    ):
        pytest.fail("Invalid session was exposed")
    session.close.assert_called_once_with()


@pytest.mark.parametrize("body", ["cartesian", "arm6dof"])
def test_standalone_replay_is_read_only(body, tmp_path):
    from somi.cli.interactive import open_session
    from somi.core.extensions.catalog import PluginCatalog
    from somi.plugins.interfaces.studio.server import Studio

    cat = PluginCatalog.discover()
    with open_session(cat, tmp_path, scene=None, body=body, mode="disabled") as (s, _):
        world = s.current.backend.view_source()
        ui = Studio(s, world, cat, "space", None)
        try:
            first = ui.frames.snapshot()["tick"]
            world.step(50)
            before = world.data.qpos.copy()
            ui.frames.seek(first)
            assert world.tick == first + 50 and (world.data.qpos == before).all()
        finally:
            ui.close()
        assert world.timeline is None
