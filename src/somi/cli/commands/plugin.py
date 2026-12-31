"""``somi plugin`` — discover, inspect, validate, scaffold, install, and remove plugins."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer
from rich.table import Table

from somi.cli.context import cli_errors, complete_plugin_id, console, get_catalog
from somi.core.errors import ConfigError
from somi.core.extensions.catalog import (
    RegisteredPlugin,
    install_plugin,
    remove_plugin,
    validate_plugin_dir,
)
from somi.core.extensions.files import PluginFiles
from somi.core.extensions.scaffold import scaffold_plugin
from somi.core.extensions.services import disabled_marker, set_enabled
from somi.core.workspace.paths import resolve_space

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
                *(m.service.commands if m.service else []),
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
        table.add_row("missing modules", ", ".join(reg.missing_modules) or "-")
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
        if m.service:
            table.add_row("commands", ", ".join(m.service.commands))
            table.add_row("requests", ", ".join(sorted(m.service.permissions)))
            table.add_row("switch", "provider" if m.service.switchable else "host")
            if not m.service.switchable:
                table.add_row("enabled", str(not disabled_marker(reg).exists()))
            if m.service.max_input_bytes:
                table.add_row("input bytes", str(m.service.max_input_bytes))
            if m.service.idle_timeout_s:
                table.add_row("idle timeout (s)", str(m.service.idle_timeout_s))
        table.add_row("summary", m.summary or "-")
        console.print(table)


@app.command("check", help="Validate a plugin directory manifest & entrypoints / 校验插件目录")
def plugin_check(path: Path = typer.Argument(..., help="Plugin directory")) -> None:  # noqa: B008
    with cli_errors():
        manifest = validate_plugin_dir(path)
        console.print(
            f"[green]Checked:[/green] {manifest.id} v{manifest.version} ({manifest.kind})"
        )


@app.command("doctor", help="Inspect files and dependencies without starting / 静态诊断插件")
def plugin_doctor(
    plugin_id: str | None = typer.Argument(None, autocompletion=complete_plugin_id),
) -> None:
    with cli_errors():
        cat = get_catalog()
        if plugin_id:
            cat.get_plugin(plugin_id)
    failed = False
    for key in [plugin_id] if plugin_id else sorted(cat.plugins):
        reg = cat.get_plugin(key)
        try:
            inspect_plugin(reg)
        except ConfigError as exc:
            failed = True
            typer.echo(f"{key}: {exc}", err=True)
    if failed:
        raise typer.Exit(1)


def inspect_plugin(reg: RegisteredPlugin) -> None:
    plugin_id = reg.id
    manifest = validate_plugin_dir(reg.plugin_dir)
    if manifest != reg.manifest:
        raise ConfigError("Plugin changed during discovery")
    if reg.source != "builtin" and manifest.service:
        from somi.core.extensions.services import validate_external

        validate_external(manifest)
    plan = reg.plan()
    plan.check()
    for warning in plan.warnings:
        typer.echo(warning)
    for demo in manifest.demos:
        report = reg.plan(demo)
        for issue in [*report.errors, *report.warnings]:
            typer.echo(f"{demo.id}: {issue}")
    typer.echo(f"{plugin_id} OK · manifest, files, dependencies / 声明、文件、依赖")
    if manifest.service and not manifest.service.switchable and disabled_marker(reg).exists():
        typer.echo("Disabled / 已停用")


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


@app.command("uninstall", help="Uninstall a user plugin / 卸载用户插件")
@app.command("remove", help="Remove a user-installed plugin / 卸载插件")
def plugin_remove(
    plugin_id: str = typer.Argument(..., autocompletion=complete_plugin_id),
) -> None:
    with cli_errors():
        removed = remove_plugin(plugin_id)
        console.print(f"[green]Removed plugin:[/green] {plugin_id} ({removed})")


def toggle(plugin_id: str, enabled: bool) -> None:
    with cli_errors():
        active = set_enabled(get_catalog(), plugin_id, enabled)
        typer.echo(f"{plugin_id} {'ON' if active else 'OFF'}")


@app.command("enable")
def enable(plugin_id: str) -> None:
    """Enable a local service / 启用服务插件。"""
    toggle(plugin_id, True)


@app.command("disable")
def disable(plugin_id: str) -> None:
    """Disable a local service / 停用服务插件。"""
    toggle(plugin_id, False)


@app.command("run", help="Run a local offline or isolated external service / 运行离线或隔离服务")
def run_service(
    plugin_id: str,
    command: str,
    args: str = typer.Option("{}", "--args"),
    space: Path | None = typer.Option(None, "--space"),  # noqa: B008
) -> None:
    import json

    from somi.core.workspace.paths import resolve_space

    with cli_errors():
        try:
            data = json.loads(args)
            if not isinstance(data, dict):
                raise ValueError
            json.dumps(data, allow_nan=False)
        except (ValueError, RecursionError):
            raise typer.BadParameter("Expected JSON object") from None
        with get_catalog().open_service(plugin_id, resolve_space(space)) as session:
            typer.echo(json.dumps(session.call(command, data), ensure_ascii=True, allow_nan=False))


@app.command("deps", help="Check plugin or demo dependencies / 检查插件或演示依赖")
def deps(plugin_id: str) -> None:
    with cli_errors():
        cat = get_catalog()
        demo = None if plugin_id in cat.plugins else cat.get_demo(plugin_id)
        reg = demo.plugin if demo else cat.get_plugin(plugin_id)
        plan = reg.plan(demo.spec if demo else None)
        typer.echo(plugin_id + " · " + reg.id + " " + reg.manifest.version)
        for line in [*plan.lines, *plan.warnings]:
            typer.echo(line)
        if demo:
            for asset in demo.spec.assets:
                typer.echo(f"  asset · {asset}")
            for missing in demo.missing_assets:
                plan.errors.append(f"Missing asset {missing}")
        plan.check()
        typer.echo(" → ".join(plan.order))


@app.command("tree", help="Dependency trees / 插件依赖树")
def tree() -> None:
    with cli_errors():
        for reg in sorted(get_catalog().plugins.values(), key=lambda r: r.id):
            typer.echo(reg.id + " " + reg.manifest.version)
            for line in reg.plan().lines:
                typer.echo(line)
            for demo in reg.manifest.demos:
                if demo.dependencies.plugins or demo.dependencies.optional:
                    typer.echo("  " + demo.id)
                    for line in reg.plan(demo).lines:
                        typer.echo("  " + line)


@app.command("resources", help="List package resources and data locations / 查看资源和数据目录")
def resources(plugin_id: str) -> None:
    with cli_errors():
        files = PluginFiles(get_catalog().get_plugin(plugin_id), resolve_space())
        for name, area in (
            ("resources", files.resources),
            ("config", files.config),
            ("cache", files.cache),
            ("data", files.storage),
        ):
            typer.echo(f"{name} · {area.root}")
        folder = files.resources.root
        for path in sorted(folder.rglob("*")):
            if path.is_file() and not path.is_symlink():
                typer.echo("  " + path.relative_to(folder).as_posix())


@app.command("config", help="Show configuration directory / 查看配置目录")
def config_path(plugin_id: str) -> None:
    with cli_errors():
        typer.echo(PluginFiles(get_catalog().get_plugin(plugin_id), resolve_space()).config.root)


cache_app = typer.Typer(no_args_is_help=True)
app.add_typer(cache_app, name="cache", help="Plugin cache / 插件缓存")


@cache_app.command("clean", help="Clear only this plugin's cache / 仅清空指定插件缓存")
def clean_cache(plugin_id: str) -> None:
    with cli_errors():
        PluginFiles(get_catalog().get_plugin(plugin_id), resolve_space()).clean_cache()
        typer.echo(f"Cache cleared / 缓存已清理 · {plugin_id}")
