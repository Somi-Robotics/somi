"""Unit tests for Windows/macOS cross-platform helpers and diagnostics."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from somi.core.errors import PluginError
from somi.plugins.simulators.mujoco import viewer_support


def test_reexec_noop_on_non_darwin_or_headless(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[object] = []
    monkeypatch.setattr(viewer_support.subprocess, "call", lambda *a, **kw: calls.append((a, kw)))
    for plat in ("linux", "win32"):
        monkeypatch.setattr(viewer_support.sys, "platform", plat)
        viewer_support.maybe_reexec_under_mjpython(gui=True, argv=["demo", "run"])
    monkeypatch.setattr(viewer_support.sys, "platform", "darwin")
    viewer_support.maybe_reexec_under_mjpython(gui=False, argv=["demo", "run"])
    assert calls == []


def test_reexec_darwin_invokes_mjpython_and_prevents_loop(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(viewer_support.sys, "platform", "darwin")
    monkeypatch.setattr(viewer_support, "is_macos_mjpython_active", lambda: False)
    monkeypatch.delenv(viewer_support._REEXEC_ENV, raising=False)
    fake_mj = tmp_path / "mjpython"
    monkeypatch.setattr(viewer_support, "find_mjpython", lambda: fake_mj)

    seen: list[tuple[list[str], dict[str, str]]] = []

    def fake_call(cmd: list[str], env: dict[str, str]) -> int:
        seen.append((cmd, env))
        return 7

    monkeypatch.setattr(viewer_support.subprocess, "call", fake_call)
    with pytest.raises(SystemExit) as exc:
        viewer_support.maybe_reexec_under_mjpython(gui=True, argv=["tui", "--gui"])
    assert exc.value.code == 7
    assert seen[0][0] == [str(fake_mj), "-m", "somi.cli.main", "tui", "--gui"]
    assert seen[0][1][viewer_support._REEXEC_ENV] == "1"

    # Script mode
    script = tmp_path / "pick_place_demo.py"
    with pytest.raises(SystemExit) as exc2:
        viewer_support.maybe_reexec_under_mjpython(
            gui=True, script_path=script, argv=["--gui", "--body", "vx300s"]
        )
    assert exc2.value.code == 7
    assert seen[1][0] == [str(fake_mj), str(script), "--gui", "--body", "vx300s"]

    # Loop guard raises actionable PluginError
    monkeypatch.setenv(viewer_support._REEXEC_ENV, "1")
    with pytest.raises(PluginError, match="mjpython"):
        viewer_support.maybe_reexec_under_mjpython(gui=True, argv=["tui", "--gui"])


def test_reexec_darwin_missing_mjpython_raises_clear_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(viewer_support.sys, "platform", "darwin")
    monkeypatch.setattr(viewer_support, "is_macos_mjpython_active", lambda: False)
    monkeypatch.delenv(viewer_support._REEXEC_ENV, raising=False)
    monkeypatch.setattr(viewer_support, "find_mjpython", lambda: None)

    with pytest.raises(PluginError, match=r"mjpython -m somi\.cli\.main"):
        viewer_support.maybe_reexec_under_mjpython(gui=True, argv=["demo", "run", "--gui"])


def test_launch_passive_viewer_blocks_darwin_without_mjpython(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(viewer_support.sys, "platform", "darwin")
    monkeypatch.setattr(viewer_support, "is_macos_mjpython_active", lambda: False)
    with pytest.raises(PluginError, match="mjpython"):
        viewer_support.launch_passive_viewer(object(), object())


def test_gl_backend_status_per_platform(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(viewer_support.sys, "platform", "darwin")
    monkeypatch.setenv("MUJOCO_GL", "egl")
    status, detail = viewer_support.gl_backend_status()
    assert "WARN" in status and "Linux-only" in detail

    monkeypatch.delenv("MUJOCO_GL")
    monkeypatch.setattr(viewer_support, "find_mjpython", lambda: tmp_path / "mjpython")
    status, detail = viewer_support.gl_backend_status()
    assert "OK" in status and "mjpython=" in detail

    monkeypatch.setattr(viewer_support, "find_mjpython", lambda: None)
    status, detail = viewer_support.gl_backend_status()
    assert "WARN" in status and "not found" in detail

    monkeypatch.setattr(viewer_support.sys, "platform", "win32")
    monkeypatch.setenv("MUJOCO_GL", "osmesa")
    status, detail = viewer_support.gl_backend_status()
    assert "WARN" in status and "WGL" in detail

    monkeypatch.delenv("MUJOCO_GL")
    status, detail = viewer_support.gl_backend_status()
    assert "OK" in status and "native WGL" in detail

    monkeypatch.setattr(viewer_support.sys, "platform", "linux")
    monkeypatch.setenv("MUJOCO_GL", "egl")
    status, detail = viewer_support.gl_backend_status()
    assert "OK" in status and "egl" in detail


def test_tui_copy_text_darwin_pbcopy_and_windows_clip(monkeypatch: pytest.MonkeyPatch) -> None:
    from somi.plugins.interfaces.tui import app as tui_mod

    copied: list[str] = []
    runs: list[tuple[list[str], bytes]] = []
    dummy = SimpleNamespace(copy_to_clipboard=lambda text: copied.append(text))

    monkeypatch.setattr(
        tui_mod.subprocess,
        "run",
        lambda cmd, input=b"", check=False, timeout=2: runs.append((cmd, input)),
    )

    monkeypatch.setattr(tui_mod.sys, "platform", "darwin")
    monkeypatch.setattr(
        tui_mod.shutil, "which", lambda name: "/usr/bin/pbcopy" if name == "pbcopy" else None
    )
    tui_mod.SomiTUI._copy_text(dummy, "你好 Somi")
    assert copied == ["你好 Somi"]
    assert runs == [(["/usr/bin/pbcopy"], "你好 Somi".encode())]

    runs.clear()
    monkeypatch.setattr(tui_mod.sys, "platform", "win32")
    monkeypatch.setattr(
        tui_mod.shutil,
        "which",
        lambda name: "C:\\Windows\\System32\\clip.exe" if name == "clip.exe" else None,
    )
    tui_mod.SomiTUI._copy_text(dummy, "hi")
    assert runs == [(["C:\\Windows\\System32\\clip.exe"], "hi".encode("utf-16le"))]


def test_doctor_survives_invalid_gl_backend(tmp_path: Path) -> None:
    import os
    import subprocess
    import sys

    env = dict(
        os.environ,
        SOMI_HOME=str(tmp_path),
        MUJOCO_GL="invalid-driver",
        PYTHONUTF8="1",
        COLUMNS="140",
    )
    env.pop("SOMI_ENV_FILE", None)
    result = subprocess.run(
        [sys.executable, "-m", "somi.cli.main", "doctor"],
        env=env,
        capture_output=True,
        encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert all(word in result.stdout for word in ("graphics", "WARN", "MUJOCO_GL", "plugins"))
    assert "Traceback" not in result.stderr
