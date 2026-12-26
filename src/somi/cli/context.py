"""Shared CLI console, error handling, catalog access, and dynamic tab completions."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import typer
from rich.console import Console

from somi import i18n
from somi.core.assets.menagerie import list_asset_ids
from somi.core.errors import SomiError
from somi.core.extensions.catalog import PluginCatalog

console = Console()


def get_catalog() -> PluginCatalog:
    return PluginCatalog.discover()


@contextmanager
def cli_errors() -> Iterator[None]:
    """Render ``SomiError`` consistently across every ``somi`` subcommand."""
    try:
        yield
    except ModuleNotFoundError as exc:
        extras = {"mujoco": "mujoco", "textual": "tui", "openai": "llm"}
        extra = extras.get(exc.name or "")
        if extra is None:
            raise
        console.print(f'Missing / 缺少 {exc.name}: pip install "somi[{extra}]"', markup=False)
        raise typer.Exit(code=2) from exc
    except OSError as exc:
        console.print(str(exc), style="red", markup=False)
        raise typer.Exit(code=2) from exc
    except SomiError as exc:
        console.print(f"[red]{i18n.t('error.prefix')}:[/red] {exc.message}")
        raise typer.Exit(code=2) from exc


def complete_robot_id(incomplete: str) -> list[str]:
    try:
        return [r for r in sorted(get_catalog().robots) if r.startswith(incomplete)]
    except SomiError:
        return []


def complete_scene_id(incomplete: str) -> list[str]:
    try:
        return [
            s for s in get_catalog().list_scene_names_with_aliases() if s.startswith(incomplete)
        ]
    except SomiError:
        return []


def complete_demo_id(incomplete: str) -> list[str]:
    try:
        return [d for d in sorted(get_catalog().demos) if d.startswith(incomplete)]
    except SomiError:
        return []


def complete_plugin_id(incomplete: str) -> list[str]:
    try:
        return [p for p in sorted(get_catalog().plugins) if p.startswith(incomplete)]
    except SomiError:
        return []


def complete_capability_id(incomplete: str) -> list[str]:
    try:
        return [c for c in sorted(get_catalog().capabilities) if c.startswith(incomplete)]
    except SomiError:
        return []


def complete_asset_id(incomplete: str) -> list[str]:
    try:
        return [a for a in list_asset_ids() if a.startswith(incomplete)]
    except SomiError:
        return []


class WorkspaceCommand(typer.core.TyperCommand):
    """Resolve localized parameter help when the CLI context has its language."""

    def format_help(self, ctx: Any, formatter: Any) -> None:
        name = {"tui": "workspace", "run": "run" if ctx.parent.info_name != "demo" else "demo"}
        self.help = i18n.t("cli." + name[self.name or "run"])
        for param in self.params:
            if hasattr(param, "rich_help_panel") and param.name != "demo_id":
                if param.name in ("body", "scene", "vision"):
                    panel = "selection"
                elif param.name in ("model", "task", "task_hints", "llm", "max_turns"):
                    panel = "inference"
                else:
                    panel = "interface"
                param.rich_help_panel = i18n.t("cli." + panel)
            key = f"opt.{param.name}"
            description = i18n.t(key)
            if description != key:
                param.help = description  # type: ignore[attr-defined]
        super().format_help(ctx, formatter)
