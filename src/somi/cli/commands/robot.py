"""``somi robot`` — inspect and query discovered robot body plugins."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer
from rich.table import Table

from somi.cli.context import cli_errors, complete_robot_id, console, get_catalog
from somi.contracts.body import BodyProfile
from somi.core.runtime.assembly import SomiRuntime
from somi.core.workspace.paths import resolve_space

app = typer.Typer(no_args_is_help=True, help="Robot body plugins / 机器人管理")


@app.command("list", help="List discovered robot bodies / 列出所有机器人")
def list_robots() -> None:
    with cli_errors():
        cat = get_catalog()
        table = Table(title="Somi Robots")
        table.add_column("ROBOT", style="bold cyan")
        table.add_column("TYPE")
        table.add_column("DOF", justify="right")
        table.add_column("SOURCE")
        table.add_column("STATUS")
        for robot_id, reg in sorted(cat.robots.items()):
            table.add_row(
                robot_id,
                reg.spec.robot_type,
                str(reg.spec.dof),
                reg.plugin.source,
                reg.status,
            )
        console.print(table)


@app.command("info", help="Inspect robot body profile and interfaces / 查看机器人详情")
def robot_info(
    robot_id: str = typer.Argument(..., autocompletion=complete_robot_id),
) -> None:
    with cli_errors():
        reg = get_catalog().get_robot(robot_id)
        profile = BodyProfile.from_yaml(reg.body_path)
        table = Table(title=f"Robot: {robot_id}", show_header=False)
        table.add_row("name", reg.spec.name)
        table.add_row("embodiment_id", reg.spec.embodiment_id)
        table.add_row("type", reg.spec.robot_type)
        table.add_row("dof", str(profile.structure.degrees_of_freedom))
        table.add_row("end_effector", profile.structure.end_effector)
        table.add_row("gripper_max_opening_m", str(profile.structure.gripper_max_opening_m))
        table.add_row("sensors", ", ".join(s.id for s in profile.sensors) or "-")
        table.add_row("capabilities", ", ".join(profile.capabilities) or "-")
        table.add_row("assets", ", ".join(reg.spec.assets) or "-")
        table.add_row("plugin", f"{reg.plugin.id} ({reg.plugin.source})")
        table.add_row("status", reg.status)
        console.print(table)


@app.command("state", help="Read current proprioceptive state of a robot / 读取机器人状态")
def robot_state(
    robot_id: str = typer.Argument(..., autocompletion=complete_robot_id),
    space: Optional[Path] = typer.Option(None, "--space", help="Vault directory"),  # noqa: B008, UP045
) -> None:
    with cli_errors():
        space_dir = resolve_space(space)
        rt = SomiRuntime.build(
            space_dir=space_dir,
            body=robot_id,
            gui=False,
            vision=False,
            brain_mode="disabled",
        )
        try:
            st = rt.arbiter.dispatch("get_body_state", {}, actor="cli")
            console.print(json.dumps(st, ensure_ascii=False, indent=2), markup=False)
        finally:
            rt.close()


@app.command("history", help="Measured motion, grip and peer feedback / 查看身体历史表现")
def history(space: Optional[Path] = typer.Option(None, "--space")) -> None:  # noqa: B008, UP045
    with cli_errors():
        root = resolve_space(space)
        with get_catalog().open_service("body_history", root) as host:
            result = host.provider(root)
        typer.echo(json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False))
