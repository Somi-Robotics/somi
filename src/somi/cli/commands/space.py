"""Manage named Somi vaults without moving existing project data."""

import os
from typing import Optional

import typer

from somi.cli.context import cli_errors
from somi.core.workspace.models import dotenv_values
from somi.core.workspace.paths import (
    ensure_vault,
    env_file,
    home,
    is_vault,
    named_space,
    resolve_space,
    select_space,
)

app = typer.Typer(no_args_is_help=True, help="Workspaces / 工作空间")


@app.command("path", help="Print active path / 输出当前路径")
def space_path() -> None:
    with cli_errors():
        typer.echo(str(resolve_space()))


@app.command("info", help="Show paths and key status / 查看路径和密钥配置状态")
def info() -> None:
    with cli_errors():
        path = resolve_space()
        env = env_file()
        key = os.environ.get(
            "SOMI_LLM_API_KEY", dotenv_values(env).get("SOMI_LLM_API_KEY", "")
        ).strip()
        typer.echo(f"Space / 当前空间   {path}")
        typer.echo(f"Config / 配置      {home() / 'config.yaml'}")
        typer.echo(f"Env / 模型配置     {env}")
        typer.echo(
            "SOMI_LLM_API_KEY   "
            + ("configured / 已配置" if key and key != "your-api-key-here" else "missing / 未配置")
        )


@app.command("list", help="List spaces / 列出工作空间")
def list_spaces() -> None:
    with cli_errors():
        active = resolve_space()
        typer.echo(f"* {active.name}  {active}")
        parent = home() / "spaces"
        if parent.is_dir() and not parent.is_symlink():
            for path in sorted(parent.iterdir()):
                if path != active and not path.is_symlink() and is_vault(path):
                    typer.echo(f"  {path.name}  {path}")


@app.command(help="Create a named space / 创建工作空间")
def create(name: str) -> None:
    with cli_errors():
        path = named_space(name)
        if not ensure_vault(path):
            raise typer.BadParameter(f"Already exists / 已存在: {path}")
        typer.echo(str(path))


@app.command("use", help="Select a space or reset automatic selection / 选择空间或恢复自动选择")
def use(
    name: Optional[str] = typer.Argument(None),  # noqa: UP045
    reset: bool = typer.Option(False, "--reset"),
) -> None:
    if (name is None) != reset:
        raise typer.BadParameter("somi space use NAME | --reset")
    with cli_errors():
        select_space(name)
        if os.getenv("SOMI_SPACE"):
            typer.echo("SOMI_SPACE overrides saved selection / 环境变量优先于保存的选择")
        typer.echo(str(resolve_space()))
