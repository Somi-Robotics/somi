"""``somi plugin`` — discover, inspect, validate, scaffold, install, and remove plugins."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer
from rich.table import Table

from somi.cli.context import cli_errors, complete_plugin_id, console, get_catalog
from somi.core.extensions.catalog import (
    install_plugin,
    remove_plugin,
    validate_plugin_dir,
)
from somi.core.extensions.scaffold import scaffold_plugin

app = typer.Typer(no_args_is_help=True, help="Plugin management / 插件管理")


@app.command("list", help="List built-in and installed plugins / 列出所有插件")
def list_plugins() -> None:
    with cli_errors():
        cat = get_catalog()
        table = Table(title="Somi Plugins")
        table.add_column("PLUGIN", style="bold cyan")
        table.add_column("KIND")
        table.add_column("VERSION")
        table.add_column("SOURCE")
        table.add_column("PROVIDES")
        for pid, reg in sorted(cat.plugins.items()):
            m = reg.manifest
            provides = [
                *(f"robot:{r.id}" for r in m.robots),
                *(f"cap:{c.id}" for c in m.capabilities),
                *(f"scene:{s.id}" for s in m.scenes),
                *(f"demo:{d.id}" for d in m.demos),
            ]
            table.add_row(pid, m.kind, m.version, reg.source, ", ".join(provides) or "-")
        console.print(table)


@app.command("info", help="Show plugin manifest details / 查看插件详情")
def plugin_info(
    plugin_id: str = typer.Argument(..., autocompletion=complete_plugin_id),
) -> None:
    with cli_errors():
        reg = get_catalog().get_plugin(plugin_id)
        m = reg.manifest
        table = Table(title=f"Plugin: {m.id}", show_header=False)
        table.add_row("name", m.name)
        table.add_row("kind", m.kind)
        table.add_row("version", m.version)
        table.add_row("source", reg.source)
        table.add_row("path", str(reg.plugin_dir))
        table.add_row("robots", ", ".join(r.id for r in m.robots) or "-")
        table.add_row("capabilities", ", ".join(c.id for c in m.capabilities) or "-")
        for cap in m.capabilities:
            if cap.builtin_kind == "custom":
                requested = (
                    "legacy (backend)"
                    if cap.permissions is None
                    else ", ".join(sorted(cap.permissions)) or "none"
                )
                table.add_row(f"{cap.id} requests", requested)
        table.add_row("scenes", ", ".join(s.id for s in m.scenes) or "-")
        table.add_row("demos", ", ".join(d.id for d in m.demos) or "-")
        table.add_row("summary", m.summary or "-")
        console.print(table)


@app.command("check", help="Validate a plugin directory manifest & entrypoints / 校验插件目录")
def plugin_check(path: Path = typer.Argument(..., help="Plugin directory")) -> None:  # noqa: B008
    with cli_errors():
        manifest = validate_plugin_dir(path)
        console.print(
            f"[green]Checked:[/green] {manifest.id} v{manifest.version} ({manifest.kind})"
        )


@app.command("create", help="Scaffold a new external robot plugin / 生成插件模板")
def plugin_create(
    plugin_id: str = typer.Argument(..., help="Lowercase plugin id"),
    target_dir: Optional[Path] = typer.Option(None, "--dir", help="Parent directory"),  # noqa: B008, UP045
) -> None:
    with cli_errors():
        root = target_dir if target_dir is not None else Path.cwd()
        created = scaffold_plugin(root, plugin_id)
        console.print(f"[green]Created plugin template at:[/green] {created.resolve()}")


@app.command("install", help="Validate and install an external plugin / 安装插件")
def plugin_install(
    path: Path = typer.Argument(..., help="Source plugin directory"),  # noqa: B008
    force: bool = typer.Option(False, "--force", help="Overwrite an existing user plugin"),
) -> None:
    with cli_errors():
        reg = install_plugin(path, force=force)
        console.print("Only run trusted plugins. Python code runs with your user permissions.")
        console.print(
            f"[green]Installed plugin:[/green] {reg.id} v{reg.manifest.version} -> {reg.plugin_dir}"
        )


@app.command("remove", help="Remove a user-installed plugin / 卸载插件")
def plugin_remove(
    plugin_id: str = typer.Argument(..., autocompletion=complete_plugin_id),
) -> None:
    with cli_errors():
        removed = remove_plugin(plugin_id)
        console.print(f"[green]Removed plugin:[/green] {plugin_id} ({removed})")
