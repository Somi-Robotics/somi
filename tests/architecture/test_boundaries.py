"""Keep provider implementations and optional dependencies out of core assembly."""

import ast
import sys
from importlib.util import resolve_name
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "src" / "somi"


def test_dependency_direction():
    paths = [
        path
        for folder in ("sdk", "contracts", "core", "safety")
        for path in (ROOT / folder).rglob("*.py")
    ]
    allowed = sys.stdlib_module_names | {"somi", "numpy", "pydantic", "yaml", "rich", "packaging"}
    errors = []
    for path in paths:
        relative = path.relative_to(ROOT)
        package = ".".join(("somi", *relative.parent.parts))
        forbidden = ["somi.cli", "somi.plugins"]
        if relative.parts[0] != "sdk":
            forbidden.append("somi.sdk")
        if relative.parts[0] in ("contracts", "safety"):
            forbidden.append("somi.core.runtime")
        for node in ast.walk(ast.parse(path.read_text(encoding="utf8"))):
            if isinstance(node, ast.Import):
                names = [item.name for item in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = resolve_name("." * node.level + (node.module or ""), package)
                names = [f"{base}.{item.name}" for item in node.names]
            elif (
                isinstance(node, ast.Call)
                and node.args
                and isinstance(node.args[0], ast.Constant)
                and isinstance(node.args[0].value, str)
                and ast.unparse(node.func)
                in {"__import__", "import_module", "importlib.import_module"}
            ):
                names = [resolve_name(node.args[0].value, package)]
            else:
                continue
            for name in names:
                if name.split(".")[0] not in allowed or any(
                    name == m or name.startswith(m + ".") for m in forbidden
                ):
                    errors.append((str(relative), node.lineno, name))
    assert not errors


def test_transitive_public_imports_without_providers():
    """Catch even indirect imports, including side effects of package initializers."""
    import subprocess
    import sys

    for entry in ("somi.contracts", "somi.sdk", "somi.core.runtime.assembly"):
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
    assert not module.startswith(("somi.plugins.", "somi.cli")), module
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


def test_minimal_driver_does_not_construct_optional_services(tmp_path, monkeypatch):
    from unittest.mock import Mock

    from somi.core.runtime import assembly as runtime
    from somi.core.runtime.session import SomiSession

    def unavailable(*args, **kwargs):
        raise AssertionError("Optional service initialized in minimal mode")

    for factory in ("builtin_provider", "default_brain_provider"):
        monkeypatch.setattr(runtime, factory, unavailable)
    backend = Mock(embodiment_id="sim_arm6dof_v1")
    rt = runtime.SomiRuntime.build(
        space_dir=tmp_path / "space", minimal=True, backend_override=backend
    )
    session = SomiSession.single(rt)
    try:
        assert session.brain is None
        assert "get_body_state" in {tool.name for tool in rt.registry.list_tools()}
        assert not any("experience" in tool.name for tool in rt.registry.list_tools())
    finally:
        session.close()
    backend.close.assert_called_once_with()


def test_base_distribution_dependencies():
    """Review any expansion of the default install, on each tested platform."""
    from importlib.metadata import requires

    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name

    allowed = {"numpy", "pydantic", "pyyaml", "typer", "rich", "packaging"}
    for raw in requires("somi") or []:
        requirement = Requirement(raw)
        if requirement.marker and not requirement.marker.evaluate({"extra": ""}):
            continue
        assert canonicalize_name(requirement.name) in allowed, raw
        assert not requirement.extras and not requirement.url, raw
