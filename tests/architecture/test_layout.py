"""Keep discovery, package resources and Python implementations in one tree."""

import ast
from pathlib import Path

import yaml

from somi.core.resources import PLUGINS_DIR
from somi.sdk import PluginCatalog, scaffold_plugin, validate_plugin_dir

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src/somi"


def test_package_layout():
    assert PLUGINS_DIR == PACKAGE / "plugins"
    for retired in (ROOT / "plugins", ROOT / "sim", PACKAGE / "_resources"):
        assert not any(
            p.suffix in {".yaml", ".py", ".xml"} and "vendor" not in p.parts
            for p in retired.rglob("*")
        )
    assert not list(PLUGINS_DIR.glob("[!_]*.py"))
    for file in PACKAGE.rglob("*.py"):
        for parent in file.parents:
            if parent == PACKAGE.parent:
                break
            assert (parent / "__init__.py").is_file(), parent
    for module in (PACKAGE / "core").glob("*.py"):
        assert module.stem in {
            "__init__",
            "errors",
            "identity",
            "logging",
            "resources",
            "schema",
            "units",
        }, module


def test_plugins_own_entrypoints():
    catalog = PluginCatalog.discover()
    for file in PLUGINS_DIR.rglob("plugin.yaml"):
        data = yaml.safe_load(file.read_text(encoding="utf8"))
        root = file.parent
        assert catalog.get_plugin(data["id"]).plugin_dir.resolve() == root
        assert (root / "__init__.py").is_file()
        assert not any(
            parent.joinpath("plugin.yaml").exists()
            for parent in root.parents
            if parent.is_relative_to(PLUGINS_DIR)
        )
        for row in [
            data.get("service", {}),
            *data.get("robots", []),
            *data.get("scenes", []),
            *data.get("capabilities", []),
            *data.get("demos", []),
        ]:
            for key, entry in row.items():
                if not key.endswith("entrypoint") or not entry:
                    continue
                module, symbol = entry.split(":")
                if module.endswith(".py"):
                    source = root / module
                else:
                    source = ROOT / "src" / module.replace(".", "/")
                    source = (
                        source / "__init__.py" if source.is_dir() else source.with_suffix(".py")
                    )
                assert source.resolve().is_relative_to(root), entry
                tree = ast.parse(source.read_text(encoding="utf8"))
                assert any(
                    isinstance(node, ast.FunctionDef) and node.name == symbol for node in tree.body
                ), entry


def test_scaffold_is_self_contained(tmp_path):
    folder = scaffold_plugin(tmp_path, "probe")
    assert validate_plugin_dir(folder).id == "probe"
    assert "somi plugin check probe" in (folder / "README.md").read_text(encoding="utf8")
