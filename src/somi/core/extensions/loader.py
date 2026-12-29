"""Trusted Python entrypoint loader for built-in and external Somi plugins."""

from __future__ import annotations

import hashlib
import importlib
import importlib.util
import sys
from collections.abc import Callable
from functools import cache
from importlib.metadata import distribution
from pathlib import Path
from threading import RLock
from types import ModuleType
from typing import Any

from somi.core.errors import ConfigError

_CACHE_LOCK = RLock()
_LOADED_MODULES: dict[Path, tuple[str, ModuleType]] = {}


def forget_plugin(plugin_dir: Path) -> None:
    """Drop file entrypoints from discovery cache. Live runtimes retain their own handles."""
    root = plugin_dir.resolve()
    with _CACHE_LOCK:
        for target in list(_LOADED_MODULES):
            if target.is_relative_to(root):
                _, module = _LOADED_MODULES.pop(target)
                if sys.modules.get(module.__name__) is module:
                    del sys.modules[module.__name__]


def _load_file_module(plugin_dir: Path, plugin_id: str, rel_file: str) -> Any:
    root = plugin_dir.resolve()
    target = (root / rel_file).resolve()
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise ConfigError(
            f"Plugin entrypoint escapes plugin directory: {rel_file!r}",
            plugin_id=plugin_id,
            entrypoint=rel_file,
        ) from exc
    if not target.is_file():
        raise ConfigError(
            f"Plugin entrypoint file not found: {target}",
            plugin_id=plugin_id,
            path=str(target),
        )
    with _CACHE_LOCK:
        source = target.read_bytes()
        digest = hashlib.sha256(str(target).encode() + source).hexdigest()
        cached = _LOADED_MODULES.get(target)
        if cached is not None and cached[0] == digest:
            return cached[1]
        mod_name = f"somi_plugin_{plugin_id}_{target.stem}_{digest}"
        spec = importlib.util.spec_from_file_location(mod_name, target)
        if spec is None or spec.loader is None:
            raise ConfigError(
                f"Cannot create module spec for {target}",
                plugin_id=plugin_id,
                path=str(target),
            )
        module = importlib.util.module_from_spec(spec)
        # Register before exec_module so future annotations and dataclasses resolve cleanly.
        sys.modules[mod_name] = module
        try:
            exec(compile(source, str(target), "exec", dont_inherit=True), module.__dict__)
        except BaseException:
            sys.modules.pop(mod_name, None)
            raise
        if cached and sys.modules.get(cached[1].__name__) is cached[1]:
            del sys.modules[cached[1].__name__]
        _LOADED_MODULES[target] = (digest, module)
        return module


def load_entrypoint(plugin_dir: Path, plugin_id: str, spec: str) -> Callable[..., Any]:
    """Load a ``file.py:func`` or ``package.module:func`` plugin entrypoint callable."""
    if ":" not in spec:
        raise ConfigError(
            f"Invalid plugin entrypoint {spec!r} (expected 'target:callable')",
            plugin_id=plugin_id,
            entrypoint=spec,
        )
    target, _, attr = spec.partition(":")
    target, attr = target.strip(), attr.strip()
    if not target or not attr:
        raise ConfigError(
            f"Invalid plugin entrypoint {spec!r} (expected 'target:callable')",
            plugin_id=plugin_id,
            entrypoint=spec,
        )
    if target.endswith(".py"):
        module = _load_file_module(plugin_dir, plugin_id, target)
    else:
        module = importlib.import_module(target)
    obj = getattr(module, attr, None)
    if not callable(obj):
        raise ConfigError(
            f"Plugin entrypoint {spec!r} is missing or not callable",
            plugin_id=plugin_id,
            entrypoint=spec,
        )
    return obj  # type: ignore[no-any-return]


@cache
def builtin_provider(name: str) -> Callable[..., Any]:
    """Only load defaults owned by the installed host, never a namesake distribution."""
    for entry in distribution("somi").entry_points:
        if entry.group == "somi.providers" and entry.name == name:
            factory: Callable[..., Any] = entry.load()
            if callable(factory):
                return factory
    raise ConfigError(f"Missing built-in provider {name}. Reinstall Somi.")
