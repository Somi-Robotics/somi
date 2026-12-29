"""``somi audit`` — list and inspect local JSONL audit trails."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import typer
from rich.table import Table

from somi.cli.context import cli_errors, console
from somi.core.workspace.paths import resolve_space

app = typer.Typer(no_args_is_help=True, help="Audit logs / 审计记录")


@app.command("list", help="List audit log files in a vault / 列出审计文件")
def audit_list(
    space: Optional[Path] = typer.Option(None, "--space"),  # noqa: B008, UP045
) -> None:
    with cli_errors():
        space = resolve_space(space)
        files = sorted(space.rglob("audit/*.jsonl")) if space.exists() else []
        table = Table(title=f"Audit Logs ({space})")
        table.add_column("FILE", style="bold cyan")
        table.add_column("EVENTS", justify="right")
        for f in files:
            count = sum(1 for line in f.read_text(encoding="utf-8").splitlines() if line.strip())
            table.add_row(str(f.relative_to(space)), str(count))
        console.print(table)


@app.command("show", help="Print recent audit events / 查看最近审计事件")
def audit_show(
    file: Optional[Path] = typer.Option(None, "--file", help="Explicit JSONL path"),  # noqa: B008, UP045
    last: int = typer.Option(20, "--last", help="Number of trailing events"),
    space: Optional[Path] = typer.Option(None, "--space"),  # noqa: B008, UP045
) -> None:
    with cli_errors():
        space = resolve_space(space)
        target = file
        if target is None:
            files = (
                sorted(space.rglob("audit/*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
                if space.exists()
                else []
            )
            if not files:
                console.print("[dim]No audit files found.[/dim]")
                return
            target = files[0]
        if not target.is_file():
            console.print(f"[red]Audit file not found:[/red] {target}")
            raise typer.Exit(code=2)
        lines = [ln for ln in target.read_text(encoding="utf-8").splitlines() if ln.strip()]
        for ln in lines[-max(1, last) :]:
            ev = json.loads(ln)
            console.print(
                f"{ev.get('timestamp', '')} [{ev.get('robot_id', '-')}] "
                f"{ev.get('event_type', '')} {ev.get('tool') or ''} -> {ev.get('outcome', '')}",
                markup=False,
            )
