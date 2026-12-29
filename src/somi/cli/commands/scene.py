"""``somi scene`` — discover, validate, and launch simulation scenes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer
from rich.table import Table

from somi.cli.context import cli_errors, complete_robot_id, complete_scene_id, console, get_catalog
from somi.core.extensions.loader import builtin_provider

app = typer.Typer(no_args_is_help=True, help="Scene plugins / 场景管理")


@app.command("list", help="List discovered scenes / 列出所有场景")
def list_scenes() -> None:
    with cli_errors():
        cat = get_catalog()
        table = Table(title="Somi Scenes")
        table.add_column("SCENE", style="bold cyan")
        table.add_column("ROBOTS", justify="right")
        table.add_column("ENGINE")
        table.add_column("INTERACTIVE")
        table.add_column("STATUS")
        for scene_id, reg in sorted(cat.scenes.items()):
            table.add_row(
                scene_id,
                str(reg.spec.robots),
                reg.spec.engine,
                "yes" if reg.spec.interactive else "no",
                reg.status,
            )
        console.print(table)


@app.command("info", help="Show scene metadata / 查看场景详情")
def scene_info(
    scene_id: str = typer.Argument(..., autocompletion=complete_scene_id),
) -> None:
    with cli_errors():
        reg = get_catalog().get_scene(scene_id)
        table = Table(title=f"Scene: {reg.id}", show_header=False)
        table.add_row("aliases", ", ".join(reg.spec.aliases) or "-")
        table.add_row("robots", str(reg.spec.robots))
        table.add_row("engine", reg.spec.engine)
        table.add_row("interactive", str(reg.spec.interactive))
        table.add_row("assets", ", ".join(reg.spec.assets) or "-")
        table.add_row("plugin", f"{reg.plugin.id} ({reg.plugin.source})")
        table.add_row("status", reg.status)
        table.add_row("summary", reg.spec.summary or "-")
        console.print(table)


@app.command("check", help="Compile/smoke-check one or all scenes / 校验场景")
def scene_check(
    scene_id: Optional[str] = typer.Argument(None, autocompletion=complete_scene_id),  # noqa: UP045
) -> None:
    with cli_errors():
        cat = get_catalog()
        targets = [cat.get_scene(scene_id)] if scene_id else list(cat.scenes.values())
        failed = False
        for reg in targets:
            if reg.missing_assets:
                if scene_id:
                    failed = True
                console.print(f"[yellow]{reg.id}: skipped ({reg.status})[/yellow]")
                continue
            if not reg.spec.check_entrypoint:
                console.print(f"[dim]{reg.id}: no check entrypoint[/dim]")
                continue
            res = reg.check()
            console.print(f"[green]{reg.id}:[/green] {json.dumps(res, ensure_ascii=False)}")
            if not res.get("ok", True):
                failed = True
        if failed:
            raise typer.Exit(code=1)


@app.command("launch", help="Launch a scene in GUI or headless mode / 启动场景")
def scene_launch(
    scene_id: str = typer.Argument(..., autocompletion=complete_scene_id),
    gui: bool = typer.Option(True, "--gui/--headless", help="Open MuJoCo passive viewer"),
    steps: int = typer.Option(120, "--steps", help="Initial physics ticks to step"),
    parked: bool = typer.Option(False, "--parked", help="Start at the dock"),
    drive: bool = typer.Option(False, "--drive", help="Drive to the dock"),
    quality: str = typer.Option("fast", "--quality", help="fast | balanced | high"),
    body: str = typer.Option("vx300s", "--body", autocompletion=complete_robot_id),
    hold_seconds: Optional[float] = typer.Option(None, "--hold-seconds"),  # noqa: UP045
    space: Optional[Path] = typer.Option(None, "--space"),  # noqa: B008, UP045
) -> None:
    with cli_errors():
        reg = get_catalog().get_scene(scene_id)
        if quality not in ("fast", "balanced", "high"):
            raise typer.BadParameter("Choose fast, balanced or high")
        options = {}
        if drive or parked:
            if not reg.spec.supports_drive or (drive and parked):
                raise typer.BadParameter("Choose one supported driving layout")
            options = {"drive": drive, "parked": parked}

        if gui:
            builtin_provider("maybe_reexec_under_mjpython")(gui=True)
        rc = reg.launch(
            **options,
            gui=gui,
            steps=steps,
            quality=quality,
            body=body,
            hold_seconds=hold_seconds,
            space=space,
        )
        if rc != 0:
            raise typer.Exit(code=rc)
