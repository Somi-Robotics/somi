"""Keep provider implementations and optional dependencies out of core assembly."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "src" / "somi"


def test_dependency_direction():
    paths = [
        path
        for folder in ("sdk", "contracts", "core", "safety")
        for path in (ROOT / folder).rglob("*.py")
    ]
    forbidden = ("mujoco", "openai", "textual", "somi.cli", "somi.plugins")
    errors = []
    for path in paths:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf8"))):
            if isinstance(node, ast.Import):
                names = [item.name for item in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [f"{node.module}.{item.name}" for item in node.names]
            else:
                continue
            for name in names:
                # Assembly may select the default factory, but cannot import a provider.
                if path.name in {"runtime.py", "session.py"} and name.startswith(
                    "somi.plugins.brains.factory."
                ):
                    continue
                if any(name == m or name.startswith(m + ".") for m in forbidden):
                    errors.append((path.name, node.lineno, name))
    assert not errors


def test_transitive_public_imports_without_providers():
    """Catch even indirect imports, including side effects of package initializers."""
    import subprocess
    import sys

    for entry in ("somi.contracts", "somi.sdk", "somi.core.runtime"):
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                f"""
import sys
sys.path.insert(0, {str(ROOT.parent)!r})
def audit(event,args):
    if event=="import" and args[0].split(".")[0] in ("mujoco","openai","textual"):
        raise AssertionError(args[0])
sys.addaudithook(audit)
import {entry}
for module in sys.modules:
    assert not module.startswith(("somi.plugins.mujoco","somi.plugins.scenes","somi.cli",
        "somi.plugins.brains.openai_brain","somi.plugins.demos","somi.plugins.vision")), module
""",
            ],
            check=True,
        )


def test_retired_modules_are_absent():
    from importlib.util import find_spec

    for old in (
        "hal",
        "runtime",
        "session",
        "resources",
        "brain",
        "memory",
        "registry",
        "arbiter",
        "audit",
        "guard",
        "assets",
        "reflect",
        "bus",
        "demos",
        "plugins.catalog",
        "plugins.manifest",
    ):
        assert find_spec(f"somi.{old}") is None, old
