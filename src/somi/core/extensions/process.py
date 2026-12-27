"""Bound crash, output and execution costs for trusted, stateless tools."""

import contextlib
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from somi.core.errors import ConfigError, PluginError
from somi.core.extensions.catalog import RegisteredCapability, RegisteredPlugin
from somi.core.extensions.lifecycle import Handlers

MAX_BYTES = 1024**2
TIMEOUT = 5.0


def process_handlers(
    cap: RegisteredCapability,
    tools: set[str],
    check_cancelled: Callable[[], None],
    *,
    isolated: bool = False,
) -> Handlers:
    if sys.platform != "linux" or cap.spec.permissions != frozenset():
        raise ConfigError("Process execution requires Linux and permissions: []")
    cap.plugin.require_dependencies()
    return worker_handlers(
        cap.plugin, cap.spec.entrypoint, tools, check_cancelled, isolated=isolated
    )


def worker_handlers(
    plugin: RegisteredPlugin,
    entrypoint: str | None,
    tools: set[str],
    check_cancelled: Callable[[], None],
    *,
    isolated: bool,
    max_bytes: int = MAX_BYTES,
    timeout: float = TIMEOUT,
) -> Handlers:
    if sys.platform != "linux":
        raise ConfigError("Worker requires Linux")
    root = str(plugin.plugin_dir.resolve())

    worker = Path(__file__).resolve().with_name("worker.py")
    command = [sys.executable, "-I", "-B", str(worker)]
    if isolated:
        if not Path("/usr/bin/bwrap").is_file() or not Path("/usr/bin/python3").is_file():
            raise ConfigError("Isolated execution requires bubblewrap and system Python")
        source_name, _, factory = (entrypoint or "").partition(":")
        source_path = (Path(root) / source_name).resolve()
        if (
            not source_path.is_relative_to(root)
            or source_path.suffix != ".py"
            or not source_path.is_file()
            or not factory.isidentifier()
        ):
            raise ConfigError("Expected a single Python file entrypoint")
        command = [
            "/usr/bin/bwrap",
            "--unshare-all",
            "--die-with-parent",
            "--new-session",
            "--ro-bind",
            "/usr",
            "/usr",
            "--symlink",
            "usr/lib",
            "/lib",
            "--symlink",
            "usr/lib64",
            "/lib64",
            "--dev",
            "/dev",
            "--tmpfs",
            "/tmp",
            "--ro-bind",
            str(worker),
            "/worker.py",
            "--ro-bind",
            str(source_path),
            "/plugin.py",
            "--chdir",
            "/tmp",
            "--",
            "/usr/bin/python3",
            "-I",
            "-S",
            "-B",
            "/worker.py",
            "isolated",
        ]
        entrypoint = "plugin.py:" + factory
        root = "/"

    def run(name: str, args: dict[str, Any]) -> dict[str, Any]:
        request = json.dumps(
            dict(
                root=root,
                plugin=plugin.id,
                entrypoint=entrypoint,
                tools=sorted(tools),
                name=name,
                args=args,
            ),
            allow_nan=False,
        ).encode()
        if len(request) > min(MAX_BYTES, max_bytes):
            raise PluginError("Worker input too large")
        check_cancelled()
        with (
            tempfile.TemporaryDirectory() as cwd,
            tempfile.TemporaryFile() as source,
            tempfile.TemporaryFile() as target,
        ):
            source.write(request)
            source.seek(0)
            with subprocess.Popen(
                command,
                cwd=cwd,
                env={"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "LANG": "C.UTF-8"},
                stdin=source,
                stdout=target,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            ) as child:
                deadline = time.monotonic() + min(TIMEOUT, timeout)
                try:
                    while child.poll() is None:
                        check_cancelled()
                        if time.monotonic() >= deadline:
                            raise PluginError("Capability worker timed out")
                        time.sleep(0.01)
                finally:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(child.pid, signal.SIGKILL)
                if child.returncode != 0:
                    raise PluginError("Capability worker failed")
            check_cancelled()
            target.seek(0)
            raw = target.read(MAX_BYTES + 1)
            if len(raw) <= MAX_BYTES:
                try:
                    result = json.loads(raw)
                    if isinstance(result, dict):
                        json.dumps(result, allow_nan=False)
                        return result
                except (ValueError, RecursionError):
                    pass
            raise PluginError("Invalid capability worker output")

    def bind(name: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
        return lambda args: run(name, args)

    return {name: bind(name) for name in tools}
