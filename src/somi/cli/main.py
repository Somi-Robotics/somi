"""Somi command-line entry point."""

from __future__ import annotations

import platform
import sys
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from somi import __version__, i18n
from somi.core import logging as somi_logging
from somi.core.config import Settings
from somi.core.errors import SomiError

console = Console()
app = typer.Typer(no_args_is_help=True, add_completion=False)


@app.callback(help="Somi Robotics CLI")
def main(
    ctx: typer.Context,
    lang: Optional[str] = typer.Option(None, "--lang", help="en | zh-CN (env: SOMI_LANG)"),  # noqa: UP045
    log_level: Optional[str] = typer.Option(None, "--log-level", help="env: SOMI_LOG_LEVEL"),  # noqa: UP045
) -> None:
    try:
        settings = Settings.from_env()
        if lang:
            settings = settings.with_lang(lang)
        if log_level:
            settings = settings.with_log_level(log_level)
    except SomiError as exc:
        console.print(f"[red]{i18n.t('error.prefix')}:[/red] {exc.message}")
        raise typer.Exit(code=2) from exc
    i18n.set_lang(settings.lang)
    somi_logging.setup(settings.log_level)
    ctx.obj = settings


@app.command(help="Show version / 显示版本")
def version() -> None:
    console.print(i18n.t("cli.version.output", version=__version__))


@app.command(help="Show environment info / 显示环境信息")
def info(ctx: typer.Context) -> None:
    settings: Settings = ctx.obj
    table = Table(title=i18n.t("cli.info.title"), show_header=False)
    table.add_row("somi", __version__)
    table.add_row("python", sys.version.split()[0])
    table.add_row("platform", platform.platform())
    try:
        import mujoco

        table.add_row("mujoco", str(mujoco.__version__))
    except ImportError:
        table.add_row("mujoco", "-")
    table.add_row("lang", settings.lang)
    table.add_row("home", str(settings.home))
    console.print(table)


if __name__ == "__main__":
    app()
