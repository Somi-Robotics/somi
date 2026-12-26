"""Cross-platform helpers for MuJoCo passive viewers and OpenGL diagnostics."""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from somi.core.errors import PluginError

_REEXEC_ENV = "_SOMI_MJPYTHON_REEXEC"


def is_macos_mjpython_active() -> bool:
    """Return True when running inside MuJoCo's ``mjpython`` launcher on macOS."""
    if sys.platform != "darwin":
        return False
    try:
        from mujoco import viewer as mj_viewer
    except ImportError:
        return False
    mjpython_state = getattr(mj_viewer, "_MJPYTHON", None)
    return mjpython_state is not None


def find_mjpython() -> Path | None:
    """Locate ``mjpython`` in the active Python environment first, then on ``PATH``."""
    env_bin = Path(sys.executable).absolute().parent
    for name in ("mjpython", "mjpython.exe"):
        candidate = env_bin / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    found = shutil.which("mjpython")
    return Path(found) if found else None


def _format_mjpython_command(
    *,
    module: str | None,
    script_path: Path | None,
    argv: Sequence[str],
) -> str:
    if script_path is not None:
        cmd = ["mjpython", str(script_path), *argv]
    else:
        cmd = ["mjpython", "-m", module or "somi.cli.main", *argv]
    return " ".join(shlex.quote(part) for part in cmd)


def maybe_reexec_under_mjpython(
    *,
    gui: bool,
    module: str = "somi.cli.main",
    script_path: Path | None = None,
    argv: Sequence[str] | None = None,
) -> None:
    """On macOS, re-run GUI commands under ``mjpython`` when needed.

    MuJoCo's passive viewer requires Cocoa UI ownership on the main thread on
    macOS, which is only provided by ``mjpython``. Calling this helper before
    creating a runtime lets ``somi ... --gui`` work seamlessly on macOS while
    remaining a no-op on Linux, Windows, and headless runs.
    """
    if not gui or sys.platform != "darwin" or is_macos_mjpython_active():
        return

    args = list(sys.argv[1:] if argv is None else argv)
    recommended = _format_mjpython_command(
        module=None if script_path is not None else module,
        script_path=script_path,
        argv=args,
    )
    if os.environ.get(_REEXEC_ENV) == "1":
        raise PluginError(
            "macOS GUI viewer requires mjpython, but mjpython did not activate properly. "
            f"Run directly with: {recommended}"
        )

    mjpython = find_mjpython()
    if mjpython is None:
        raise PluginError(
            "macOS MuJoCo --gui requires mjpython, which was not found in this environment. "
            f"Install/verify mujoco and run: {recommended}"
        )

    target = (
        [str(mjpython), str(script_path)]
        if script_path is not None
        else [
            str(mjpython),
            "-m",
            module,
        ]
    )
    env = dict(os.environ)
    env[_REEXEC_ENV] = "1"
    raise SystemExit(subprocess.call([*target, *args], env=env))


def launch_passive_viewer(model: Any, data: Any) -> Any:
    """Launch ``mujoco.viewer.launch_passive`` with actionable cross-platform errors."""
    if sys.platform == "darwin" and not is_macos_mjpython_active():
        raise PluginError(
            "macOS MuJoCo GUI requires mjpython (e.g. `mjpython -m somi.cli.main ... --gui`)."
        )
    try:
        from mujoco import viewer as mj_viewer

        return mj_viewer.launch_passive(model, data)
    except RuntimeError as exc:
        if sys.platform == "darwin":
            hint = "Run under `mjpython` on macOS."
        elif sys.platform == "win32":
            hint = "Verify OpenGL GPU drivers are available on Windows."
        else:
            hint = "Verify DISPLAY/WAYLAND_DISPLAY or use headless mode without --gui."
        raise PluginError(f"Failed to launch MuJoCo viewer: {exc}. {hint}") from exc


def gl_backend_status() -> tuple[str, str]:
    """Return ``(status_markup, detail)`` for ``somi doctor`` graphics diagnostics."""
    gl = os.environ.get("MUJOCO_GL", "").strip()
    if gl.lower() in ("disable", "disabled", "off", "false", "0"):
        return "[yellow]WARN[/yellow]", f"MUJOCO_GL={gl} disables rendering"
    if sys.platform == "darwin":
        if gl.lower() in ("egl", "osmesa"):
            return (
                "[yellow]WARN[/yellow]",
                f"MUJOCO_GL={gl} is Linux-only; unset it on macOS to use native CGL",
            )
        mjpy = find_mjpython()
        detail = f"native CGL, MUJOCO_GL={gl or 'default'}"
        if mjpy is not None:
            return ("[green]OK[/green]", f"{detail}, mjpython={mjpy}")
        return (
            "[yellow]WARN[/yellow]",
            f"{detail}, mjpython not found (required for --gui on macOS)",
        )
    if sys.platform == "win32":
        if gl.lower() in ("egl", "osmesa"):
            return (
                "[yellow]WARN[/yellow]",
                f"MUJOCO_GL={gl} is Linux-only; unset it on Windows to use native WGL",
            )
        return ("[green]OK[/green]", f"native WGL, MUJOCO_GL={gl or 'default'}")
    return ("[green]OK[/green]", f"MUJOCO_GL={gl or 'default (glx/glfw)'}")
