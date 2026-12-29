"""Model selection for the configured OpenAI-compatible endpoint."""

from __future__ import annotations

import time

import typer
from rich.table import Table

from somi import i18n
from somi.cli.context import cli_errors, console
from somi.contracts.brain import BrainConfig
from somi.core.workspace.models import (
    aliases,
    complete_model,
    effective_model,
    model_choice,
    preferences,
    resolve,
    save_choice,
    validate_model_id,
)
from somi.core.workspace.paths import env_file

app = typer.Typer(no_args_is_help=True, help="Model selection / 模型选择")


@app.command("list", help="Local aliases and effective model / 本地别名与当前模型")
def list_models() -> None:
    with cli_errors():
        table = Table(title=i18n.t("model.local"))
        table.add_column(i18n.t("model.alias"))
        table.add_column(i18n.t("model.id"))
        for name, mid in sorted(aliases().items()):
            table.add_row(name, mid)
        console.print(table)
        console.print(i18n.t("model.active", model=effective_model()), markup=False)


@app.command("info", help="Resolve a model name offline / 离线查看模型")
def info(name: str | None = typer.Argument(None, autocompletion=complete_model)) -> None:
    with cli_errors():
        console.print(
            i18n.t("model.id") + "  " + (resolve(name) if name else effective_model()), markup=False
        )
        console.print(i18n.t("model.active", model=effective_model()), markup=False)


@app.command("use", help="Save a default, or use --reset / 保存默认模型或用 --reset 清除")
def use(
    name: str | None = typer.Argument(None, autocompletion=complete_model), reset: bool = False
) -> None:
    if bool(name) == reset:
        raise typer.BadParameter(i18n.t("cli.model_use"))
    with cli_errors():
        _, custom = preferences()
        chosen = resolve(name) if name else None
        save_choice(chosen, custom)
        console.print(i18n.t("model.saved", model=chosen or "—"), markup=False)
        console.print(i18n.t("model.active", model=effective_model()), markup=False)


@app.command("alias", help="Map a short name to a model ID / 设置模型别名")
def alias(name: str, model_id: str) -> None:
    with cli_errors():
        default, custom = preferences()
        custom[validate_model_id(name)] = validate_model_id(model_id)
        save_choice(default, custom)
        console.print(f"{name} → {model_id}", markup=False)


@app.command("test", help="Send one short API request (may cost money) / 发送一次可能计费的请求")
def test_model(name: str | None = typer.Argument(None, autocompletion=complete_model)) -> None:
    with cli_errors(), model_choice(name):
        from openai import OpenAI

        cfg = BrainConfig.from_env(env_file())
        started = time.monotonic()
        try:
            with OpenAI(
                api_key=cfg.api_key, base_url=cfg.base_url, timeout=20, max_retries=0
            ) as client:
                res = client.chat.completions.create(
                    model=cfg.model,
                    messages=[{"role": "user", "content": "Reply OK."}],
                    max_tokens=16,
                )
                if not res.choices:
                    raise ValueError("Empty result")
        except Exception as exc:
            console.print(i18n.t("model.failed", error=type(exc).__name__), markup=False)
            raise typer.Exit(1) from None
        console.print(f"{cfg.model} · OK · {time.monotonic() - started:.2f}s", markup=False)
