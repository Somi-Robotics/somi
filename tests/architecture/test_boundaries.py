"""Keep provider implementations and optional dependencies out of core assembly."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "src" / "somi"


def test_dependency_direction():
    paths = [ROOT / "runtime.py", ROOT / "session.py", ROOT / "brain/contracts.py"]
    paths.extend([ROOT / "hal/base.py", ROOT / "hal/body_profile.py"])
    for folder in ("sdk", "contracts", "core", "guard", "arbiter", "audit", "registry", "bus"):
        paths.extend((ROOT / folder).rglob("*.py"))
    forbidden = (
        "mujoco",
        "openai",
        "textual",
        "somi.cli",
        "somi.plugins.mujoco",
        "somi.plugins.scenes",
        "somi.demos",
        "somi.brain.openai_brain",
        "somi.brain.OpenAIBrain",
        "somi.hal.dual_vx300s_scene",
        "somi.hal.shared_world",
    )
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
                if any(name == m or name.startswith(m + ".") for m in forbidden) or (
                    name.startswith("somi.hal.") and ("_backend." in name or "MuJoCo" in name)
                ):
                    errors.append((path.name, node.lineno, name))
    assert not errors
