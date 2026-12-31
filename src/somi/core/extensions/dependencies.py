"""Offline dependency planning for one installed version per plugin."""

from __future__ import annotations

from dataclasses import dataclass, field
from importlib import metadata
from typing import TYPE_CHECKING

import yaml
from packaging.specifiers import SpecifierSet

from somi import __version__
from somi.core.assets.menagerie import is_asset_ready, list_asset_ids
from somi.core.errors import ConfigError

if TYPE_CHECKING:
    from somi.contracts.plugin import DemoContribution, PluginManifest
    from somi.core.extensions.catalog import PluginCatalog, RegisteredCapability, RegisteredRobot


@dataclass
class Plan:
    order: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    lines: list[str] = field(default_factory=list)

    def check(self) -> None:
        if self.errors:
            raise ConfigError("; ".join(self.errors))


def protect(cat: PluginCatalog, key: str, version: str | None = None) -> None:
    for reg in cat.plugins.values():
        scopes: list[PluginManifest | DemoContribution] = [reg.manifest, *reg.manifest.demos]
        for scope in scopes:
            spec = scope.dependencies.plugins.get(key)
            if spec is None or (scope.id == key and scope is reg.manifest):
                continue
            if version is None and scope is not reg.manifest:
                continue  # A missing feature prerequisite only disables that feature.
            if version is None or version not in SpecifierSet(spec):
                raise ConfigError(f"{scope.id} requires {key}{spec}")


def resolve(
    cat: PluginCatalog,
    key: str,
    demo: DemoContribution | None = None,
    *,
    structural: bool = False,
    _optional: bool = True,
) -> Plan:
    from somi.core.extensions.services import disabled_marker

    plan = Plan()
    path: list[str] = []

    def visit(name: str) -> None:
        if name in path:
            plan.errors.append("Dependency cycle: " + " -> ".join([*path, name]))
            return
        if name in plan.order:
            return
        reg = cat.get_plugin(name)
        path.append(name)
        if not structural:
            for module in reg.missing_modules:
                plan.errors.append(f"{name} missing dependencies: {module}")
        scopes: list[DemoContribution | PluginManifest] = [reg.manifest]
        if demo and name == key:
            scopes.append(demo)
        for scope in scopes:
            deps = scope.dependencies
            for child, spec in sorted(deps.plugins.items()):
                target = cat.plugins.get(child)
                plan.lines.append("  " * len(path) + child + spec)
                if not target:
                    plan.errors.append(f"{scope.id} missing plugin {child}{spec}")
                    continue
                if target.manifest.version not in SpecifierSet(spec):
                    plan.errors.append(
                        f"{scope.id} requires {child}{spec}, found {target.manifest.version}"
                    )
                if disabled_marker(target).exists() and not structural:
                    plan.errors.append(f"Plugin disabled: somi plugin enable {child}")
                visit(child)
            if structural:
                continue
            if _optional:
                for child, spec in sorted(deps.optional.items()):
                    target = cat.plugins.get(child)
                    plan.lines.append("  " * len(path) + child + spec + " (optional)")
                    if (
                        not target
                        or disabled_marker(target).exists()
                        or target.manifest.version not in SpecifierSet(spec)
                        or resolve(cat, child, _optional=False).errors
                    ):
                        plan.warnings.append(f"{scope.id} optional unavailable: {child}{spec}")
            for dist, spec in deps.python.items():
                plan.lines.append(f"  python · {dist}{spec}")
                try:
                    if metadata.version(dist) in SpecifierSet(spec):
                        continue
                except metadata.PackageNotFoundError:
                    pass
                plan.errors.append(f"{scope.id} requires Python package {dist}{spec}")
            for spec in deps.runtime.values():
                plan.lines.append(f"  somi{spec}")
                if __version__ not in SpecifierSet(spec):
                    plan.errors.append(f"{scope.id} requires somi{spec}")
            for asset in deps.assets:
                plan.lines.append(f"  asset · {asset}")
                if asset not in list_asset_ids() or not is_asset_ready(asset):
                    plan.errors.append(f"{scope.id} missing asset {asset}")
            for capability in scope.requires_capabilities:
                plan.lines.append(f"  capability · {capability}")
                if not provides(cat, capability):
                    plan.errors.append(f"{scope.id} missing capability {capability}")
        path.pop()
        plan.order.append(name)

    visit(key)
    return plan


def provides(cat: PluginCatalog, capability: str) -> bool:
    """Static advertised capabilities only. Execution still needs runtime authorization."""
    from somi.core.extensions.services import disabled_marker

    items: list[RegisteredRobot | RegisteredCapability] = [
        *cat.robots.values(),
        *cat.capabilities.values(),
    ]
    for item in items:
        if disabled_marker(item.plugin).exists() or item.plugin.missing_modules:
            continue
        try:
            data = yaml.safe_load(item.interface_path.read_text(encoding="utf8"))
            if any(t.get("capability") == capability for t in data["tools"]):
                return True
        except (
            OSError,
            ValueError,
            KeyError,
            AttributeError,
            TypeError,
            yaml.YAMLError,
            ConfigError,
        ):
            continue
    return False
