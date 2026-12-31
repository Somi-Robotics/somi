"""Scoped file helpers for trusted plugins. Isolated workers get no filesystem handles."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import TYPE_CHECKING, Any

import yaml

from somi.core.assets.menagerie import asset_files
from somi.core.errors import PluginError
from somi.core.resources import VENDOR_DIR
from somi.core.workspace.files import atomic_write
from somi.core.workspace.paths import home

if TYPE_CHECKING:
    from somi.core.extensions.catalog import RegisteredPlugin


def child(root: Path, name: str) -> Path:
    path = root
    for part in name.split("/"):
        if (
            part in {"", ".", ".."}
            or "\\" in part
            or ":" in part
            or PureWindowsPath(part).is_reserved()
            or part.endswith((" ", "."))
        ):
            raise PluginError("Invalid plugin file path")
        path = path / part
        if path.is_symlink() or path.resolve() != root.resolve() / path.relative_to(root):
            raise PluginError("Plugin file link rejected")
    return path


@dataclass(frozen=True)
class Resources:
    root: Path
    _read: Callable[[], None] | None = None

    def read_bytes(self, name: str) -> bytes:
        if self._read:
            self._read()
        if self.root.is_symlink():
            raise PluginError("Plugin resource link rejected")
        return child(self.root, name).read_bytes()

    def read_text(self, name: str) -> str:
        return self.read_bytes(name).decode("utf8")

    def read_yaml(self, name: str) -> Any:
        return yaml.safe_load(self.read_text(name))


@dataclass(frozen=True)
class Storage(Resources):
    _write: Callable[[], None] | None = None

    def write_text(self, name: str, text: str) -> None:
        if self._write:
            self._write()
        if self.root.is_symlink():
            raise PluginError("Plugin storage link rejected")
        dest = child(self.root, name)
        dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        atomic_write(dest, text)


@dataclass(frozen=True)
class Assets:
    declared: tuple[str, ...]

    def files(self, model: str) -> tuple[str, ...]:
        if model not in self.declared:
            raise PluginError("Undeclared plugin asset")
        return asset_files(model)

    def read_bytes(self, model: str, name: str) -> bytes:
        if name not in self.files(model):
            raise PluginError("Unlisted asset file")
        return Resources(VENDOR_DIR).read_bytes(name)


@dataclass(frozen=True)
class PluginFiles:
    plugin: RegisteredPlugin
    space: Path

    @property
    def assets(self) -> Assets:
        return Assets(tuple(self.plugin.manifest.dependencies.assets))

    @property
    def resources(self) -> Resources:
        return Resources(child(self.plugin.plugin_dir, "resources"))

    @property
    def config(self) -> Storage:
        return Storage(child(home(), "config/plugins/" + self.plugin.id))

    @property
    def cache(self) -> Storage:
        return Storage(child(home(), "cache/plugins/" + self.plugin.id))

    @property
    def storage(self) -> Storage:
        return Storage(child(self.space, "plugins/" + self.plugin.id + "/data"))

    def clean_cache(self) -> None:
        folder = self.cache.root
        if folder.exists():
            shutil.rmtree(folder)
