from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from functools import lru_cache

import pytest

from somi import i18n

if sys.platform.startswith("linux"):
    os.environ.setdefault("MUJOCO_GL", "egl")


@lru_cache(maxsize=1)
def offscreen_gl_error() -> str:
    """Isolate native graphics failures from the physics-only test process."""
    probe = """
import mujoco
model = mujoco.MjModel.from_xml_string("<mujoco><worldbody/></mujoco>")
with mujoco.Renderer(model, height=16, width=16) as renderer:
    renderer.update_scene(mujoco.MjData(model))
    renderer.render()
"""
    try:
        result = subprocess.run([sys.executable, "-c", probe], capture_output=True, timeout=30)
    except subprocess.TimeoutExpired:
        return "OpenGL probe timed out"
    if result.returncode == 0:
        return ""
    lines = result.stderr.decode(errors="replace").splitlines()
    return f"OpenGL probe exited {result.returncode}: {lines[-1][:180] if lines else 'no stderr'}"


@pytest.fixture(autouse=True)
def _reset_lang() -> Iterator[None]:
    i18n.set_lang("en")
    yield
    i18n.set_lang("en")


@pytest.fixture
def require_offscreen_gl() -> None:
    if error := offscreen_gl_error():
        known_host_error = (sys.platform == "win32" and "gladLoadGL error" in error) or (
            sys.platform == "darwin" and "CGLError: invalid pixel format" in error
        )
        if known_host_error and os.environ.get("SOMI_ALLOW_GL_SKIP") == "1":
            pytest.skip(error)
        pytest.fail(error)
