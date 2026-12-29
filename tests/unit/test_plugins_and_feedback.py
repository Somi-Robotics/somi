"""Unit tests for standardized execution feedback and plugin discovery."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from somi.contracts.feedback import extract_reassessment_reason, make_feedback
from somi.core.errors import ConfigError
from somi.core.extensions.catalog import PluginCatalog, validate_plugin_dir
from somi.core.extensions.loader import load_entrypoint
from somi.core.extensions.scaffold import scaffold_plugin


def test_execution_feedback_extraction() -> None:
    info = {"execution_feedback": make_feedback(code="ok", message="all good", severity="info")}
    assert extract_reassessment_reason(info) is None

    warn = {
        "execution_feedback": make_feedback(
            code="grasp.tip_only",
            message="tip contact only",
            severity="warning",
            requires_reassessment=True,
        )
    }
    assert extract_reassessment_reason(warn) == "tip contact only"
    assert extract_reassessment_reason({}) is None


def test_builtin_plugins_discover_and_validate() -> None:
    cat = PluginCatalog.discover()
    assert {"cartesian", "arm6dof", "vx300s"}.issubset(cat.robots)
    assert {"vision_tabletop", "experience_engine"}.issubset(cat.capabilities)
    assert {"tabletop", "dual_handover", "relay"}.issubset(cat.scenes)
    assert {"pick_place", "llm_pick_place", "dual_handover"}.issubset(cat.demos)
    assert cat.get_scene("dual_vx300s").id == "dual_handover"

    for reg in cat.plugins.values():
        manifest = validate_plugin_dir(reg.plugin_dir)
        assert manifest.id == reg.id


def test_loader_blocks_directory_escape(tmp_path: Path) -> None:
    plugin_dir = tmp_path / "p"
    plugin_dir.mkdir()
    outside = tmp_path / "escape.py"
    outside.write_text("def run(): return 1\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="escapes plugin directory"):
        load_entrypoint(plugin_dir, "p", "../escape.py:run")


def test_scaffold_validates_and_rejects_bad_id(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="Invalid plugin id"):
        scaffold_plugin(tmp_path, "Bad/Name")
    created = scaffold_plugin(tmp_path, "demo_bot")
    manifest = validate_plugin_dir(created)
    assert manifest.id == "demo_bot"
    assert manifest.robots[0].id == "demo_bot"


def test_static_validation_upgrade_rollback_and_remove(tmp_path, monkeypatch):
    from somi.core.extensions.catalog import install_plugin, remove_plugin

    monkeypatch.setenv("SOMI_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("SOMI_PLUGIN_PATH", raising=False)
    src = scaffold_plugin(tmp_path / "sources", "probe")
    code = src / "backend.py"
    marker = tmp_path / "activated"
    code.write_text(
        code.read_text(encoding="utf-8")
        + f"\nfrom pathlib import Path\nPath({str(marker)!r}).touch()\n",
        encoding="utf-8",
    )
    validate_plugin_dir(src)
    reg = install_plugin(src)
    assert not marker.exists()
    before = (reg.plugin_dir / "backend.py").read_bytes()
    code.write_text(code.read_text(encoding="utf-8") + "\n# update\n", encoding="utf-8")
    original = Path.rename

    def fail_candidate(self, dest):
        if self.name == "candidate":
            raise OSError("simulated replacement failure")
        return original(self, dest)

    with monkeypatch.context() as m:
        m.setattr(Path, "rename", fail_candidate)
        with pytest.raises(OSError, match="replacement failure"):
            install_plugin(src, force=True)
    assert (reg.plugin_dir / "backend.py").read_bytes() == before
    install_plugin(src, force=True)
    assert (reg.plugin_dir / "backend.py").read_bytes() == code.read_bytes()
    assert not marker.exists()
    root = reg.plugin_dir.parent
    bad_names = ["unmanaged", "", "bad/id", "UPPER"]
    try:
        (root / "linked").symlink_to(reg.plugin_dir, target_is_directory=True)
        bad_names.insert(0, "linked")
    except OSError:
        if sys.platform != "win32":
            raise
    (root / "unmanaged").mkdir()
    for name in bad_names:
        with pytest.raises(ConfigError):
            remove_plugin(name)
    assert reg.plugin_dir.exists()
    remove_plugin("probe")
    assert not reg.plugin_dir.exists()


def test_conflicting_contribution_rejected_before_install(tmp_path, monkeypatch):
    from somi.core.extensions.catalog import install_plugin

    monkeypatch.setenv("SOMI_HOME", str(tmp_path / "home"))
    src = scaffold_plugin(tmp_path / "src", "extra")
    manifest = src / "plugin.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace("  - id: extra_demo", "  - id: pick_place"),
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="Duplicate demo"):
        install_plugin(src)
    assert "extra" not in PluginCatalog.discover().plugins
