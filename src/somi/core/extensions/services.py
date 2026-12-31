"""Host-managed, explicitly granted one-shot services. No fallback to host imports."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path
from threading import Event
from types import TracebackType
from typing import Any

from somi.contracts.plugin import PluginManifest
from somi.core.audit import AuditEvent, AuditLogger
from somi.core.errors import ConfigError, PluginError
from somi.core.extensions.catalog import PluginCatalog, RegisteredPlugin, validate_plugin_dir
from somi.core.extensions.dependencies import protect
from somi.core.extensions.lifecycle import prepare_provider
from somi.core.extensions.permissions import load_grants
from somi.core.extensions.process import worker_handlers
from somi.core.workspace.files import atomic_write
from somi.core.workspace.paths import home
from somi.safety.guard import Charter


def disabled_marker(reg: RegisteredPlugin) -> Path:
    return home() / "disabled" / f"{reg.id}.flag"


def require_enabled(reg: RegisteredPlugin) -> None:
    if disabled_marker(reg).exists():
        raise ConfigError(f"Plugin disabled / 插件已停用: somi plugin enable {reg.id}")


def set_enabled(cat: PluginCatalog, plugin_id: str, enabled: bool) -> bool:
    reg = cat.get_plugin(plugin_id)
    spec = reg.manifest.service
    if not spec:
        raise ConfigError("Not a managed service or interface / 仅支持服务或界面")
    if not enabled:
        protect(cat, plugin_id)
    if spec.switchable:
        with cat.open_service(plugin_id, home()) as host:
            provider = host.provider
            if not enabled or not provider.enabled():
                provider.switch(enabled)
            return bool(provider.enabled())
    flag = disabled_marker(reg)
    if enabled:
        reg.require_dependencies()
        flag.unlink(missing_ok=True)
    else:
        flag.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        atomic_write(flag, "disabled\n")
    return not flag.exists()


def validate_external(manifest: PluginManifest) -> None:
    spec = manifest.service
    if (
        manifest.kind != "service"
        or not spec
        or spec.permissions
        or spec.switchable
        or manifest.requires_modules
        or not re.fullmatch(r"[A-Za-z_]\w*\.py:[A-Za-z_]\w*", spec.entrypoint)
        or not spec.commands
        or len(set(spec.commands)) != len(spec.commands)
        or any(not re.fullmatch(r"[a-z][a-z0-9_]{0,47}", cmd) for cmd in spec.commands)
    ):
        raise ConfigError("External services require single-file commands and permissions: []")


@contextmanager
def demo_services(
    cat: PluginCatalog, demo_id: str, space: Path
) -> Iterator[dict[str, ServiceSession]]:
    demo = cat.demos[demo_id]
    plan = demo.plugin.plan(demo.spec)
    plan.check()
    with ExitStack() as stack:
        yield start_dependencies(stack, cat, demo.plugin, plan.order[:-1], space)


def start_dependencies(
    stack: ExitStack, cat: PluginCatalog, root: RegisteredPlugin, order: list[str], space: Path
) -> dict[str, ServiceSession]:
    result = {}
    for name in order:
        reg = cat.get_plugin(name)
        if reg.manifest.kind != "service":
            continue
        if reg.source == "builtin" and (
            root.source != "builtin"
            or not reg.manifest.service
            or reg.manifest.service.permissions
            or reg.manifest.service.switchable
        ):
            raise ConfigError(f"Explicit activation required for {name}")
        result[name] = stack.enter_context(ServiceSession(cat, name, space, resolved=True))
    return result


class ServiceSession:
    def __init__(
        self, catalog: PluginCatalog, plugin_id: str, space: Path, *, resolved: bool = False
    ):
        self.dependencies: dict[str, ServiceSession] = {}
        self.resolved = resolved
        self.catalog = catalog
        self.reg = catalog.get_plugin(plugin_id)
        self.space = space
        self._stop = Event()
        self._cleanup = ExitStack()
        self._active = False
        self.provider: Any = None

    def __enter__(self) -> ServiceSession:
        if self._active or self._stop.is_set():
            raise PluginError("Service already started or closed")
        try:
            require_enabled(self.reg)
            if not self.resolved:
                plan = self.reg.plan()
                plan.check()
                self.dependencies = start_dependencies(
                    self._cleanup, self.catalog, self.reg, plan.order[:-1], self.space
                )
            if self.reg.source == "builtin":
                self.provider = self.catalog.service(self.reg.id)
                start = prepare_provider(self._cleanup, self.provider)
                if start is not None:
                    start()
            else:
                validate_external(self.reg.manifest)
                self._audit = AuditLogger(self.space / "audit" / "services.jsonl")
                self._check()
                if validate_plugin_dir(self.reg.plugin_dir) != self.reg.manifest:
                    raise ConfigError("Service changed during discovery")
                spec = self.reg.manifest.service
                assert spec is not None
                self._handlers = worker_handlers(
                    self.reg,
                    spec.entrypoint,
                    set(spec.commands),
                    self._check,
                    isolated=True,
                    max_bytes=spec.max_input_bytes or 1024**2,
                    timeout=spec.idle_timeout_s or 5,
                )
            self._active = True
            return self
        except BaseException:
            self.close()
            raise

    def _check(self) -> None:
        if self._stop.is_set():
            raise PluginError("Service closed")
        require_enabled(self.reg)
        grant = load_grants(self.space).get(self.reg.id)
        if (
            not grant
            or grant.plugin != self.reg.id
            or grant.version != self.reg.manifest.version
            or grant.execution != "isolated"
            or grant.permissions
            or not (self.reg.plugin_dir / "plugin.yaml").is_file()
        ):
            raise ConfigError("Isolated service grant denied or revoked")
        Charter.from_yaml(self.space / "charter.yaml")

    def call(self, command: str, args: dict[str, Any]) -> dict[str, Any]:
        if not self._active:
            raise PluginError("Inactive service")
        self.reg.require_dependencies()
        for dep in self.dependencies.values():
            if dep.reg.source != "builtin":
                dep._check()
        builtin = self.reg.source == "builtin"
        if builtin:
            spec = self.reg.manifest.service
            operation = getattr(self.provider, "run_offline", None)
            if (
                self.reg.manifest.kind != "service"
                or not spec
                or spec.permissions
                or command not in spec.commands
                or not callable(operation)
            ):
                raise PluginError("Unknown offline service operation")
            require_enabled(self.reg)
            self._audit = AuditLogger(self.space / "audit" / "services.jsonl")
        elif command not in self._handlers:
            raise PluginError("Unknown isolated operation")
        else:
            self._check()
        spec = self.reg.manifest.service
        if not spec:
            raise PluginError("Missing service declaration")
        try:
            size = len(json.dumps(args, allow_nan=False).encode())
        except (TypeError, ValueError, RecursionError) as exc:
            raise ConfigError("Expected finite JSON input") from exc
        if size > (spec.max_input_bytes or 1024**2):
            raise ConfigError("Input exceeds plugin budget")
        success = False
        try:
            if builtin:
                assert callable(operation)
                result: dict[str, Any] = operation(command, args)
                require_enabled(self.reg)
            else:
                result = self._handlers[command](args)
                self._check()
            success = True
            return result
        finally:
            self._audit.record(
                AuditEvent(
                    event_type="tool_call",
                    actor=self.reg.id,
                    tool=command,
                    args={"version": self.reg.manifest.version},
                    outcome="ok" if success else "error",
                )
            )

    def close(self) -> None:
        self._active = False
        self._stop.set()
        self.provider = None
        self._cleanup.close()

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()
