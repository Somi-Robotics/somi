"""Host services for trusted Python capabilities. This is not a sandbox."""

import sys
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path
from threading import local
from typing import Any

import yaml
from pydantic import TypeAdapter, ValidationError

from somi.contracts.driver import RobotBackend
from somi.contracts.memory import ExperienceProposer
from somi.core.access.permissions import CapabilityGrant, Permission, PluginPolicy
from somi.core.audit import AuditEvent, AuditLogger
from somi.core.errors import ConfigError, PluginError
from somi.core.extensions.catalog import RegisteredCapability
from somi.core.extensions.files import Assets, PluginFiles, Resources, Storage
from somi.core.extensions.lifecycle import Handlers


def load_grants(space: Path) -> dict[str, CapabilityGrant]:
    path = space / "plugin_grants.yaml"
    try:
        raw = path.read_text(encoding="utf8")
    except FileNotFoundError:
        return {}
    try:
        return TypeAdapter(dict[str, CapabilityGrant]).validate_python(yaml.safe_load(raw))
    except (yaml.YAMLError, ValidationError):
        raise ConfigError("Invalid plugin_grants.yaml") from None


def record(
    audit: AuditLogger, cap: RegisteredCapability, action: str, denied: bool = False
) -> None:
    audit.record(
        AuditEvent(
            event_type="plugin_permission",
            actor=cap.plugin.id,
            tool=cap.id,
            args={
                "version": cap.plugin.manifest.version,
                "permissions": sorted(cap.spec.permissions or ()),
            },
            outcome="rejected" if denied else "ok",
            rule="plugin." + action,
        )
    )


def authorize(
    cap: RegisteredCapability,
    policy: PluginPolicy,
    grant: CapabilityGrant | None,
    audit: AuditLogger,
) -> None:
    requested = cap.spec.permissions
    if requested is None:
        allowed = policy.allow_legacy_capabilities and grant is None
    else:
        allowed = (
            grant is not None
            and grant.plugin == cap.plugin.id
            and grant.version == cap.plugin.manifest.version
            and requested <= grant.permissions
            and requested <= policy.allowed
        )
    process = grant is not None and grant.execution in ("process", "isolated")
    if (policy.require_process and not process) or (
        process and (requested != frozenset() or sys.platform != "linux")
    ):
        allowed = False
    record(
        audit,
        cap,
        grant.execution if process and grant else ("legacy" if requested is None else "authorize"),
        not allowed,
    )
    if not allowed:
        raise ConfigError(f"Capability {cap.id!r} denied by plugin_policy or plugin_grants.yaml")


@dataclass(frozen=True)
class CapabilityContext:
    assets: Assets
    resources: Resources
    config: Resources
    cache: Storage
    storage: Storage
    observe: Callable[[], dict[str, Any]]
    read_audit: Callable[[], list[dict[str, Any]]]
    propose: Callable[[str, str, str], dict[str, Any]]


class CapabilityHost:
    def __init__(
        self,
        cap: RegisteredCapability,
        backend: RobotBackend,
        audit: AuditLogger,
        engine: ExperienceProposer | None,
        space: Path,
    ):
        self.cap = cap
        self.audit = audit
        self._call = local()
        self.closed = False

        def check(permission: Permission) -> None:
            active = getattr(self._call, "active", False)
            allowed = (
                active
                and not self.closed
                and permission in (cap.spec.permissions or ())
                and (
                    permission not in {"experience.propose", "cache.write", "storage.write"}
                    or not self._call.read_only
                )
            )
            if not allowed:
                record(audit, cap, permission, True)
                raise PluginError(f"Permission denied: {permission}")
            backend.check_cancelled()
            record(audit, cap, permission)

        def observe() -> dict[str, Any]:
            check("robot.observe")
            policy = backend.signal_access
            before = policy.versions() if policy else {}
            snapshot = deepcopy(backend.state())
            return policy.filter(snapshot, before) if policy else snapshot

        def read_audit() -> list[dict[str, Any]]:
            check("audit.read")
            return [
                e.model_dump(include={"timestamp", "event_type", "tool", "outcome"})
                for e in audit.read_all()
                if e.robot_id == backend.identity.robot.robot_id
                and e.world_id == backend.identity.robot.world_id
            ]

        def propose(topic: str, title: str, lesson: str) -> dict[str, Any]:
            check("experience.propose")
            if engine is None:
                raise PluginError("Experience disabled")
            return engine.propose(topic=topic, title=title, lesson=lesson)

        files = PluginFiles(cap.plugin, space)
        self.context = CapabilityContext(
            files.assets,
            files.resources,
            Resources(files.config.root, lambda: check("config.read")),
            Storage(files.cache.root, lambda: check("cache.read"), lambda: check("cache.write")),
            Storage(
                files.storage.root, lambda: check("storage.read"), lambda: check("storage.write")
            ),
            observe,
            read_audit,
            propose,
        )

    def wrap(self, handlers: Handlers, read_only: set[str]) -> Handlers:
        def bind(name: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
            handler = handlers[name]

            def call(args: dict[str, Any]) -> dict[str, Any]:
                if self.closed:
                    raise PluginError("Capability revoked")
                self._call.active = True
                self._call.read_only = name in read_only
                try:
                    return handler(args)
                finally:
                    self._call.active = False

            return call

        return {name: bind(name) for name in handlers}

    def close(self) -> None:
        self.closed = True
        record(self.audit, self.cap, "revoke")
