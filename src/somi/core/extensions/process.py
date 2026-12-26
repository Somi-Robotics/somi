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
from somi.core.extensions.catalog import RegisteredCapability
from somi.core.extensions.lifecycle import Handlers

MAX_BYTES = 1024**2
TIMEOUT = 5.0


def process_handlers(
    cap: RegisteredCapability, tools: set[str], check_cancelled: Callable[[], None]
) -> Handlers:
    if sys.platform != "linux" or cap.spec.permissions != frozenset():
        raise ConfigError("Process execution requires Linux and permissions: []")
    cap.plugin.require_dependencies()
    root = str(cap.plugin.plugin_dir.resolve())

    def run(name: str, args: dict[str, Any]) -> dict[str, Any]:
        request = json.dumps(
            dict(
                root=root,
                plugin=cap.plugin.id,
                entrypoint=cap.spec.entrypoint,
                tools=sorted(tools),
                name=name,
                args=args,
            ),
            allow_nan=False,
        ).encode()
        if len(request) > MAX_BYTES:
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
                [sys.executable, "-I", "-B", str(Path(__file__).resolve().with_name("worker.py"))],
                cwd=cwd,
                env={"OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "LANG": "C.UTF-8"},
                stdin=source,
                stdout=target,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            ) as child:
                deadline = time.monotonic() + TIMEOUT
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
