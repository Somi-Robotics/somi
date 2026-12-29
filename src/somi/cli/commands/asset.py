"""``somi asset`` — inspect, fetch, and verify pinned Menagerie simulation assets."""

from __future__ import annotations

import json

import typer
from rich.table import Table

from somi.cli.context import cli_errors, complete_asset_id, console
from somi.core.assets.menagerie import fetch_assets, list_assets, verify_assets
from somi.core.extensions.loader import builtin_provider

app = typer.Typer(no_args_is_help=True, help="Simulation assets / 模型资产管理")


@app.command("list", help="List pinned simulation assets / 列出模型资产")
def asset_list() -> None:
    with cli_errors():
        table = Table(title="Somi Assets (MuJoCo Menagerie)")
        table.add_column("ASSET", style="bold cyan")
        table.add_column("LICENSE")
        table.add_column("FILES", justify="right")
        table.add_column("STATUS")
        table.add_column("DESCRIPTION")
        for st in list_assets():
            status = "[green]Ready[/green]" if st.ready else "[yellow]Missing[/yellow]"
            table.add_row(
                st.id, st.license, f"{st.present_count}/{st.file_count}", status, st.title
            )
        console.print(table)


@app.command("info", help="Show details for one asset group / 查看资产详情")
def asset_info(
    model: str = typer.Argument(..., autocompletion=complete_asset_id),
) -> None:
    with cli_errors():
        matches = [st for st in list_assets() if st.id == model]
        if not matches:
            console.print(f"[red]Unknown asset:[/red] {model}")
            raise typer.Exit(code=2)
        st = matches[0]
        table = Table(title=f"Asset: {st.id}", show_header=False)
        table.add_row("title", st.title)
        table.add_row("license", st.license)
        table.add_row("present", f"{st.present_count}/{st.file_count}")
        table.add_row("ready", str(st.ready))
        console.print(table)


@app.command("fetch", help="Download and verify pinned simulation assets / 下载并校验资产")
def asset_fetch(
    model: str = typer.Argument("all", autocompletion=complete_asset_id),
) -> None:
    with cli_errors():
        files = fetch_assets(model)
        console.print(f"[green]Verified {len(files)} asset files for {model}.[/green]")


@app.command("check", help="Verify local asset hashes and MuJoCo compilation / 校验本地资产")
def asset_check(
    model: str = typer.Argument("all", autocompletion=complete_asset_id),
    compile_model: bool = typer.Option(True, "--compile/--no-compile"),
) -> None:
    with cli_errors():
        res = verify_assets(
            model, compile_model=builtin_provider("compile_and_step") if compile_model else None
        )
        console.print(json.dumps(res, ensure_ascii=False, indent=2), markup=False)
        if not res["ok"]:
            raise typer.Exit(code=1)
