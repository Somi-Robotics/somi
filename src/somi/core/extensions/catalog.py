"""Plugin discovery, validation, installation, and unified registry catalog."""

from __future__ import annotations

import ast
import os
import re
import shutil
import tempfile
from dataclasses import dataclass, field, replace
from importlib.util import find_spec
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from somi.core.extensions.services import ServiceSession

import yaml
from pydantic import ValidationError

from somi.contracts.body import BodyProfile
from somi.contracts.plugin import (
    CapabilityContribution,
    DemoContribution,
    PluginManifest,
    RobotContribution,
    SceneContribution,
)
from somi.core.assets.menagerie import is_asset_ready
from somi.core.errors import ConfigError
from somi.core.extensions.dependencies import Plan, protect, resolve
from somi.core.extensions.lifecycle import Handlers, ManagedCapability
from somi.core.extensions.loader import forget_plugin, load_entrypoint
from somi.core.registry.registry import CapabilityRegistry
from somi.core.resources import PLUGINS_DIR
from somi.core.workspace.config import Settings

BUILTIN_PLUGINS_DIR = PLUGINS_DIR
PluginSource = Literal["builtin", "env", "user"]


def user_plugins_dir(home: Path | None = None) -> Path:
    base = home if home is not None else Settings.from_env().home
    return base / "plugins"


def _env_plugin_dirs() -> list[Path]:
    raw = os.environ.get("SOMI_PLUGIN_PATH", "").strip()
    if not raw:
        return []
    return [Path(p).expanduser() for p in raw.split(os.pathsep) if p.strip()]


def _safe_rel_path(plugin_dir: Path, rel: str, plugin_id: str) -> Path:
    root = plugin_dir.resolve()
    path = (root / rel).resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise ConfigError(
            f"Plugin file path escapes plugin directory: {rel!r}",
            plugin_id=plugin_id,
            path=rel,
        ) from exc
    return path


def _missing_assets(assets: list[str]) -> list[str]:
    return [a for a in assets if not is_asset_ready(a)]


def _parse_manifest(plugin_dir: Path) -> PluginManifest:
    manifest_path = plugin_dir / "plugin.yaml"
    if not manifest_path.is_file():
        raise ConfigError(
            f"Missing plugin.yaml in {plugin_dir}",
            path=str(manifest_path),
        )
    try:
        raw = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(
            f"Failed to read {manifest_path}: {exc}", path=str(manifest_path)
        ) from exc
    if not isinstance(raw, dict):
        raise ConfigError("plugin.yaml must be a YAML mapping", path=str(manifest_path))
    try:
        return PluginManifest.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(
            f"Invalid plugin.yaml in {plugin_dir}: {exc}",
            path=str(manifest_path),
        ) from exc


@dataclass(frozen=True)
class RegisteredPlugin:
    manifest: PluginManifest
    plugin_dir: Path
    source: PluginSource
    catalog: PluginCatalog | None = field(default=None, repr=False, compare=False)

    @property
    def id(self) -> str:
        return self.manifest.id

    def plan(self, demo: DemoContribution | None = None) -> Plan:
        return resolve(self.catalog or PluginCatalog([self]), self.id, demo)

    def dependency_summary(self) -> list[str]:
        lines = []
        plan = self.plan()
        lines.extend([*plan.lines, *plan.warnings, *plan.errors])
        for demo in self.manifest.demos:
            if (
                demo.dependencies.plugins
                or demo.dependencies.optional
                or demo.requires_capabilities
                or demo.dependencies.python
                or demo.dependencies.assets
                or demo.dependencies.runtime
            ):
                report = self.plan(demo)
                lines.extend(
                    f"{demo.id} · {item.strip()}"
                    for item in [*report.lines, *report.errors, *report.warnings]
                )
        return lines

    def require_dependencies(self, demo: DemoContribution | None = None) -> None:
        self.plan(demo).check()

    @property
    def missing_modules(self) -> list[str]:
        return [name for name in self.manifest.requires_modules if find_spec(name) is None]


@dataclass(frozen=True)
class RegisteredRobot:
    plugin: RegisteredPlugin
    spec: RobotContribution

    @property
    def id(self) -> str:
        return self.spec.id

    @property
    def body_path(self) -> Path:
        return _safe_rel_path(self.plugin.plugin_dir, self.spec.body, self.plugin.id)

    @property
    def interface_path(self) -> Path:
        return _safe_rel_path(self.plugin.plugin_dir, self.spec.interface, self.plugin.id)

    @property
    def missing_assets(self) -> list[str]:
        return _missing_assets(self.spec.assets)

    @property
    def status(self) -> str:
        if missing_modules := self.plugin.missing_modules:
            return f"Missing dependency: {', '.join(missing_modules)}"
        if errors := self.plugin.plan().errors:
            return ", ".join(errors)
        missing = self.missing_assets
        return f"Missing assets: {', '.join(missing)}" if missing else "Ready"

    def create_backend(self, *, gui: bool = False) -> Any:
        self.plugin.require_dependencies()
        factory = load_entrypoint(self.plugin.plugin_dir, self.plugin.id, self.spec.entrypoint)
        return factory(gui=gui)


@dataclass(frozen=True)
class RegisteredCapability:
    plugin: RegisteredPlugin
    spec: CapabilityContribution

    @property
    def id(self) -> str:
        return self.spec.id

    @property
    def interface_path(self) -> Path:
        return _safe_rel_path(self.plugin.plugin_dir, self.spec.interface, self.plugin.id)

    def load_handlers(self, **context: Any) -> Handlers | ManagedCapability:
        if not self.spec.entrypoint:
            return {}
        self.plugin.require_dependencies()
        factory = load_entrypoint(self.plugin.plugin_dir, self.plugin.id, self.spec.entrypoint)
        handlers: Handlers | ManagedCapability = factory(**context)
        return handlers


@dataclass(frozen=True)
class RegisteredScene:
    plugin: RegisteredPlugin
    spec: SceneContribution

    @property
    def id(self) -> str:
        return self.spec.id

    @property
    def missing_assets(self) -> list[str]:
        return _missing_assets(self.spec.assets)

    @property
    def status(self) -> str:
        if missing_modules := self.plugin.missing_modules:
            return f"Missing dependency: {', '.join(missing_modules)}"
        if errors := self.plugin.plan().errors:
            return ", ".join(errors)
        missing = self.missing_assets
        if missing:
            return f"Missing assets: {', '.join(missing)}"
        return "Preview" if self.spec.stage == "preview" else "Ready"

    def build_session(self, **kwargs: Any) -> Any:
        if not self.spec.interactive or not self.spec.session_entrypoint:
            raise ConfigError(
                f"Scene {self.id!r} does not expose an interactive session",
                scene=self.id,
            )
        self.plugin.require_dependencies()
        fn = load_entrypoint(self.plugin.plugin_dir, self.plugin.id, self.spec.session_entrypoint)
        return fn(**kwargs)

    def launch(self, **kwargs: Any) -> int:
        if not self.spec.launch_entrypoint:
            raise ConfigError(
                f"Scene {self.id!r} does not define a launch entrypoint", scene=self.id
            )
        self.plugin.require_dependencies()
        fn = load_entrypoint(self.plugin.plugin_dir, self.plugin.id, self.spec.launch_entrypoint)
        return int(fn(**kwargs) or 0)

    def check(self, **kwargs: Any) -> dict[str, Any]:
        if not self.spec.check_entrypoint:
            raise ConfigError(
                f"Scene {self.id!r} does not define a check entrypoint", scene=self.id
            )
        self.plugin.require_dependencies()
        fn = load_entrypoint(self.plugin.plugin_dir, self.plugin.id, self.spec.check_entrypoint)
        result: dict[str, Any] = fn(**kwargs)
        return result


@dataclass(frozen=True)
class RegisteredDemo:
    plugin: RegisteredPlugin
    spec: DemoContribution

    @property
    def id(self) -> str:
        return self.spec.id

    @property
    def missing_assets(self) -> list[str]:
        return _missing_assets(self.spec.assets)

    @property
    def status(self) -> str:
        if missing_modules := self.plugin.missing_modules:
            return f"Missing dependency: {', '.join(missing_modules)}"
        if errors := self.plugin.plan(self.spec).errors:
            return ", ".join(errors)
        missing = self.missing_assets
        return f"Missing assets: {', '.join(missing)}" if missing else "Ready"

    def benchmark(self, **kwargs: Any) -> int:
        spec = self.spec.benchmark_entrypoint
        if not spec:
            raise ConfigError(f"No benchmark registered for {self.id}")
        self.plugin.require_dependencies(self.spec)
        return int(load_entrypoint(self.plugin.plugin_dir, self.plugin.id, spec)(**kwargs))

    def run(self, **kwargs: Any) -> int:
        self.plugin.require_dependencies(self.spec)
        fn = load_entrypoint(self.plugin.plugin_dir, self.plugin.id, self.spec.entrypoint)
        return int(fn(**kwargs) or 0)


class PluginCatalog:
    """In-memory index of all discovered built-in, env, and user-installed plugins."""

    def __init__(self, plugins: list[RegisteredPlugin]) -> None:
        self.plugins: dict[str, RegisteredPlugin] = {}
        self.robots: dict[str, RegisteredRobot] = {}
        self.capabilities: dict[str, RegisteredCapability] = {}
        self.scenes: dict[str, RegisteredScene] = {}
        self._scene_aliases: dict[str, str] = {}
        self.demos: dict[str, RegisteredDemo] = {}
        self.benchmarks: dict[str, RegisteredDemo] = {}

        for reg in plugins:
            reg = replace(reg, catalog=self)
            if reg.id in self.plugins:
                raise ConfigError(
                    f"Duplicate plugin id {reg.id!r} in {reg.plugin_dir} "
                    f"and {self.plugins[reg.id].plugin_dir}",
                    plugin_id=reg.id,
                )
            commands = reg.manifest.commands
            if commands and (
                reg.id in {"list", "help"} or len({c.id for c in commands}) != len(commands)
            ):
                raise ConfigError("Reserved plugin id or duplicate command")
            for command in commands:
                cap = next(
                    (c for c in reg.manifest.capabilities if c.id == command.capability), None
                )
                if (
                    cap is None
                    or cap.permissions != frozenset()
                    or cap.builtin_kind != "custom"
                    or not cap.entrypoint
                ):
                    raise ConfigError("Commands require a local stateless capability")
            self.plugins[reg.id] = reg
            for r in reg.manifest.robots:
                if r.id in self.robots:
                    raise ConfigError(f"Duplicate robot id {r.id!r}", robot_id=r.id)
                self.robots[r.id] = RegisteredRobot(plugin=reg, spec=r)
            for c in reg.manifest.capabilities:
                if c.id in self.capabilities:
                    raise ConfigError(f"Duplicate capability id {c.id!r}", capability_id=c.id)
                self.capabilities[c.id] = RegisteredCapability(plugin=reg, spec=c)
            for s in reg.manifest.scenes:
                if s.id in self.scenes or s.id in self._scene_aliases:
                    raise ConfigError(f"Duplicate scene id {s.id!r}", scene_id=s.id)
                self.scenes[s.id] = RegisteredScene(plugin=reg, spec=s)
                for alias in s.aliases:
                    if alias in self.scenes or alias in self._scene_aliases:
                        raise ConfigError(f"Duplicate scene alias {alias!r}", scene_id=alias)
                    self._scene_aliases[alias] = s.id
            for d in reg.manifest.demos:
                if d.id in self.demos:
                    raise ConfigError(f"Duplicate demo id {d.id!r}", demo_id=d.id)
                demo = RegisteredDemo(plugin=reg, spec=d)
                self.demos[d.id] = demo
                if d.benchmark_entrypoint:
                    for name in (d.id, *d.benchmark_aliases):
                        if name in self.benchmarks:
                            raise ConfigError(f"Duplicate benchmark name {name!r}")
                        self.benchmarks[name] = demo
        for name, entry in self.benchmarks.items():
            if name != entry.id and name in self.demos:
                raise ConfigError(f"Benchmark alias shadows demo {name!r}")

    @classmethod
    def discover(
        cls,
        *,
        extra_roots: list[Path] | None = None,
        home: Path | None = None,
        include_builtin: bool = True,
    ) -> PluginCatalog:
        roots: list[tuple[Path, PluginSource]] = []
        if include_builtin and BUILTIN_PLUGINS_DIR.is_dir():
            roots.append((BUILTIN_PLUGINS_DIR, "builtin"))
        for env_dir in _env_plugin_dirs():
            if env_dir.is_dir():
                roots.append((env_dir, "env"))
        if extra_roots:
            for root in extra_roots:
                if root.is_dir():
                    roots.append((root, "env"))
        usr_dir = user_plugins_dir(home)
        if usr_dir.is_dir():
            roots.append((usr_dir, "user"))

        found: list[RegisteredPlugin] = []
        seen_dirs: set[Path] = set()
        for root, source in roots:
            manifest_files = sorted(root.rglob("plugin.yaml"))
            for mf in manifest_files:
                plugin_dir = mf.parent.resolve()
                if plugin_dir in seen_dirs:
                    continue
                seen_dirs.add(plugin_dir)
                manifest = _parse_manifest(plugin_dir)
                found.append(
                    RegisteredPlugin(manifest=manifest, plugin_dir=plugin_dir, source=source)
                )
        return cls(found)

    def open_interface(self, plugin_id: str, space: Path) -> ServiceSession:
        reg = self.get_plugin(plugin_id)
        if reg.source != "builtin" or reg.manifest.kind != "interface":
            raise ConfigError("Only built-in interfaces can receive a live session")
        return self.open_service(plugin_id, space)

    def open_service(self, plugin_id: str, space: Path) -> ServiceSession:
        from somi.core.extensions.services import ServiceSession

        return ServiceSession(self, plugin_id, space)

    def service(self, plugin_id: str) -> Any:
        reg = self.get_plugin(plugin_id)
        spec = reg.manifest.service
        if (
            not spec
            or reg.source != "builtin"
            or not reg.plugin_dir.resolve().is_relative_to(BUILTIN_PLUGINS_DIR.resolve())
        ):
            raise ConfigError("Only built-in services can run / 仅支持内置服务")
        from somi.core.extensions.services import require_enabled

        require_enabled(reg)
        reg.require_dependencies()
        return load_entrypoint(reg.plugin_dir, plugin_id, spec.entrypoint)()

    def get_plugin(self, plugin_id: str) -> RegisteredPlugin:
        reg = self.plugins.get(plugin_id)
        if reg is None:
            known = ", ".join(sorted(self.plugins))
            raise ConfigError(
                f"Unknown plugin {plugin_id!r} (available: {known})",
                plugin_id=plugin_id,
            )
        return reg

    def get_robot(self, robot_id: str) -> RegisteredRobot:
        reg = self.robots.get(robot_id)
        if reg is None:
            known = ", ".join(sorted(self.robots))
            raise ConfigError(
                f"Unknown robot body {robot_id!r} (available: {known})",
                body=robot_id,
            )
        return reg

    def get_capability(self, cap_id: str) -> RegisteredCapability:
        reg = self.capabilities.get(cap_id)
        if reg is None:
            known = ", ".join(sorted(self.capabilities))
            raise ConfigError(
                f"Unknown capability {cap_id!r} (available: {known})",
                capability_id=cap_id,
            )
        return reg

    def get_scene(self, scene_id: str) -> RegisteredScene:
        resolved = self._scene_aliases.get(scene_id, scene_id)
        reg = self.scenes.get(resolved)
        if reg is None:
            known = ", ".join(sorted(self.scenes))
            raise ConfigError(
                f"Unknown scene {scene_id!r} (available: {known})",
                scene=scene_id,
            )
        return reg

    def try_get_scene(self, scene_id: str) -> RegisteredScene | None:
        resolved = self._scene_aliases.get(scene_id, scene_id)
        return self.scenes.get(resolved)

    def get_demo(self, demo_id: str) -> RegisteredDemo:
        reg = self.demos.get(demo_id)
        if reg is None:
            known = ", ".join(sorted(self.demos))
            raise ConfigError(
                f"Unknown demo {demo_id!r} (available: {known})",
                demo=demo_id,
            )
        return reg

    def list_scene_names_with_aliases(self) -> list[str]:
        return sorted({*self.scenes.keys(), *self._scene_aliases.keys()})


def _inspect_entrypoint(root: Path, plugin_id: str, spec: str) -> None:
    """Inspect file declarations without importing plugins or their dependencies."""
    target, _, attr = spec.partition(":")
    target, attr = target.strip(), attr.strip()
    if not attr.isidentifier():
        raise ConfigError(f"Invalid plugin entrypoint: {spec}")
    if not target.endswith(".py"):
        # Looking up a dotted module can import its parent. Defer resolution to activation.
        if not all(part.isidentifier() for part in target.split(".")):
            raise ConfigError(f"Invalid plugin module: {target}")
        return
    path = _safe_rel_path(root, target, plugin_id)
    try:
        tree = ast.parse(path.read_bytes(), filename=str(path))
    except (OSError, SyntaxError, ValueError) as exc:
        raise ConfigError(f"Invalid plugin source {path}: {exc}") from exc
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.name == attr:
            return
        if isinstance(node, ast.ImportFrom) and any(
            (name.asname or name.name) == attr for name in node.names
        ):
            return
    raise ConfigError(f"Missing entrypoint declaration: {spec}")


def validate_plugin_dir(plugin_dir: Path) -> PluginManifest:
    """Static inspection only. Python plugins must be trusted before activation."""
    if plugin_dir.is_symlink() or not plugin_dir.is_dir():
        raise ConfigError(f"Expected a regular plugin directory: {plugin_dir}")
    _reject_symlinks(plugin_dir)
    try:
        return _validate_files(plugin_dir)
    except (OSError, UnicodeError, yaml.YAMLError, ValidationError) as exc:
        raise ConfigError(f"Invalid plugin files: {exc}") from exc


def _validate_files(plugin_dir: Path) -> PluginManifest:
    resolved = plugin_dir.resolve()
    if not resolved.is_dir():
        raise ConfigError(f"Plugin path is not a directory: {plugin_dir}", path=str(plugin_dir))
    manifest = _parse_manifest(resolved)
    PluginCatalog([RegisteredPlugin(manifest, resolved, "user")])

    if manifest.service:
        _inspect_entrypoint(resolved, manifest.id, manifest.service.entrypoint)
    for robot in manifest.robots:
        body_path = _safe_rel_path(resolved, robot.body, manifest.id)
        if_path = _safe_rel_path(resolved, robot.interface, manifest.id)
        profile = BodyProfile.from_yaml(body_path)
        interface = CapabilityRegistry().load_yaml(if_path)
        if (
            profile.identity.embodiment_id != robot.embodiment_id
            or interface.plugin.kind != "driver"
            or interface.plugin.embodiment_id not in (None, robot.embodiment_id)
        ):
            raise ConfigError(f"Driver interface or embodiment mismatch: {robot.id}")
        _inspect_entrypoint(resolved, manifest.id, robot.entrypoint)

    for cap in manifest.capabilities:
        if_path = _safe_rel_path(resolved, cap.interface, manifest.id)
        if CapabilityRegistry().load_yaml(if_path).plugin.kind != "capability":
            raise ConfigError(f"Invalid capability interface: {cap.id}")
        if cap.builtin_kind == "custom" and not cap.entrypoint:
            raise ConfigError(f"Missing capability entrypoint: {cap.id}")
        if cap.entrypoint:
            _inspect_entrypoint(resolved, manifest.id, cap.entrypoint)

    for command in manifest.commands:
        cap = next(c for c in manifest.capabilities if c.id == command.capability)
        registry = CapabilityRegistry()
        registry.load_yaml(_safe_rel_path(resolved, cap.interface, manifest.id))
        if not any(t.name == command.tool and t.safety.read_only for t in registry.list_tools()):
            raise ConfigError("Command must bind a read-only tool")

    for scene in manifest.scenes:
        for spec in (scene.session_entrypoint, scene.launch_entrypoint, scene.check_entrypoint):
            if spec:
                _inspect_entrypoint(resolved, manifest.id, spec)

    for demo in manifest.demos:
        _inspect_entrypoint(resolved, manifest.id, demo.entrypoint)
        if demo.benchmark_entrypoint:
            _inspect_entrypoint(resolved, manifest.id, demo.benchmark_entrypoint)

    return manifest


def _reject_symlinks(src_dir: Path) -> None:
    for path in src_dir.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise ConfigError(
                f"Refusing plugin symlink or special file: {path}",
                path=str(path),
            )


def _destination(plugin_id: str, dest_root: Path | None) -> Path:
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", plugin_id):
        raise ConfigError(f"Invalid plugin id: {plugin_id!r}")
    root = dest_root if dest_root is not None else user_plugins_dir()
    if root.is_symlink():
        raise ConfigError("User plugin root cannot be a symbolic link")
    if root.resolve().is_relative_to(BUILTIN_PLUGINS_DIR.resolve()):
        raise ConfigError("Cannot manage built-in files as user plugins")
    dest = root.resolve() / plugin_id
    if dest.is_symlink() or (dest / "plugin.yaml").is_symlink():
        raise ConfigError("Refusing linked plugin destination")
    if dest.exists() and (not dest.is_dir() or _parse_manifest(dest).id != plugin_id):
        raise ConfigError("Destination is not a matching installed plugin")
    return dest


def install_plugin(
    src_dir: Path,
    *,
    dest_root: Path | None = None,
    force: bool = False,
) -> RegisteredPlugin:
    """Check a staged copy and retain the previous installation until replacement."""
    manifest = validate_plugin_dir(src_dir)
    if manifest.service:
        from somi.core.extensions.services import validate_external

        validate_external(manifest)
    src = src_dir.resolve()
    dest = _destination(manifest.id, dest_root)
    root = dest.parent
    if any(c.builtin_kind != "custom" for c in manifest.capabilities):
        raise ConfigError("Built-in capability kinds are reserved")
    if root.is_relative_to(src) or src.is_relative_to(dest):
        raise ConfigError("Plugin source overlaps installation directory")
    if dest.exists():
        _reject_symlinks(dest)
    if dest.exists() and not force:
        raise ConfigError(f"Plugin {manifest.id!r} already installed (use --force to replace)")
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root.parent, prefix=".somi-stage-") as tmp:
        stage = Path(tmp) / "candidate"
        shutil.copytree(
            src, stage, symlinks=True, ignore=shutil.ignore_patterns("__pycache__", "*.pyc")
        )
        if list(stage.rglob("plugin.yaml")) != [stage / "plugin.yaml"]:
            raise ConfigError("Expected exactly one plugin manifest")
        candidate = validate_plugin_dir(stage)
        if candidate != manifest:
            raise ConfigError("Plugin manifest changed during installation")
        catalog = PluginCatalog.discover(extra_roots=[root])
        existing = [r for r in catalog.plugins.values() if r.plugin_dir != dest]
        reg = RegisteredPlugin(candidate, dest, "user")
        proposed = PluginCatalog([*existing, reg])
        resolve(proposed, reg.id, structural=True).check()
        protect(proposed, reg.id, candidate.version)
        # Keep backups outside discovery and outside temporary cleanup on rollback failure.
        backup = None
        if dest.exists():
            backup = Path(tempfile.mkdtemp(dir=root.parent, prefix=".somi-backup-")) / dest.name
            dest.rename(backup)
        try:
            stage.rename(dest)
        except BaseException:
            if backup is not None:
                backup.rename(dest)
                backup.parent.rmdir()
            raise
        if backup is not None:
            forget_plugin(dest)
            shutil.rmtree(backup.parent)
        return proposed.get_plugin(reg.id)


def remove_plugin(plugin_id: str, *, dest_root: Path | None = None) -> Path:
    """Only remove a direct child with its own matching manifest."""
    dest = _destination(plugin_id, dest_root)
    if not dest.is_dir():
        raise ConfigError(f"User plugin {plugin_id!r} is not installed")
    _reject_symlinks(dest)
    protect(PluginCatalog.discover(extra_roots=[dest.parent]), plugin_id)
    shutil.rmtree(dest)
    forget_plugin(dest)
    return dest
