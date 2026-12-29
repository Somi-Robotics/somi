"""``somi config`` — inspect effective Somi configuration (redacting secrets)."""

from __future__ import annotations

import os

import typer
from rich.table import Table

from somi.cli.context import cli_errors, console
from somi.core.workspace.config import Settings
from somi.core.workspace.models import dotenv_values, effective_model
from somi.core.workspace.paths import env_file

app = typer.Typer(no_args_is_help=True, help="Configuration inspection / 配置管理")


def _effective_config() -> dict[str, str]:
    values = dotenv_values(env_file()) | dict(os.environ)
    s = Settings.from_env()
    api_key = values.get("SOMI_LLM_API_KEY", "").strip()
    return {
        "SOMI_LANG": s.lang,
        "SOMI_LOG_LEVEL": s.log_level,
        "SOMI_HOME": str(s.home),
        "SOMI_PLUGIN_PATH": os.environ.get("SOMI_PLUGIN_PATH", ""),
        "SOMI_LLM_BASE_URL": values.get("SOMI_LLM_BASE_URL", "https://api.deepseek.com"),
        "SOMI_LLM_MODEL": effective_model(),
        "SOMI_LLM_API_KEY": "<configured>" if api_key and api_key != "your-api-key-here" else "",
    }


@app.command("list", help="Show effective settings with secrets redacted / 查看当前配置")
def config_list() -> None:
    with cli_errors():
        table = Table(title="Somi Configuration")
        table.add_column("KEY", style="bold cyan")
        table.add_column("VALUE")
        for key, val in _effective_config().items():
            table.add_row(key, val or "-")
        console.print(table)


@app.command("get", help="Read one effective configuration value / 读取单项配置")
def config_get(key: str = typer.Argument(...)) -> None:
    with cli_errors():
        cfg = _effective_config()
        if key not in cfg:
            console.print(f"[red]Unknown config key:[/red] {key}")
            raise typer.Exit(code=2)
        console.print(cfg[key], markup=False)
