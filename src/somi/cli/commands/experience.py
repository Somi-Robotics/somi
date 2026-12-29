"""``somi experience`` — inspect, search, approve, and reject vault experience notes."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import typer
from rich.table import Table

from somi.cli.context import cli_errors, console
from somi.cli.review import handle_review_command
from somi.contracts.memory import Experience
from somi.core.extensions.loader import builtin_provider
from somi.core.workspace.paths import resolve_space

app = typer.Typer(no_args_is_help=True, help="Experience knowledge / 经验管理")


def _engine(space: Path) -> Experience:
    engine: Experience = builtin_provider("experience")(space, embodiment_id="cli")
    return engine


@app.command("list", help="List topic experience entries / 列出经验条目")
def exp_list(
    space: Optional[Path] = typer.Option(None, "--space"),  # noqa: B008, UP045
) -> None:
    with cli_errors():
        space = resolve_space(space)
        entries = _engine(space).list_all_entries()
        table = Table(title=f"Experiences ({space})")
        table.add_column("TOPIC", style="bold cyan")
        table.add_column("ID")
        table.add_column("STATUS")
        table.add_column("TITLE")
        for topic, ent in entries:
            table.add_row(topic, ent.entry_id, ent.status, ent.title)
        console.print(table)


@app.command("search", help="Search experience topics / 搜索经验")
def exp_search(
    query: str = typer.Argument(...),
    limit: int = typer.Option(6, "--limit"),
    space: Optional[Path] = typer.Option(None, "--space"),  # noqa: B008, UP045
) -> None:
    with cli_errors():
        space = resolve_space(space)
        res = _engine(space).search(query=query, limit=limit)
        matches = res.get("matches", [])
        if not matches:
            console.print("[dim]No matching experience entries.[/dim]")
            return
        for item in matches:
            console.print(
                f"[cyan]{item['topic']}[/cyan]/{item['entry_id']} — {item['title']} "
                f"[dim]({item['status']})[/dim]"
            )


@app.command("show", help="Read one experience topic / 查看经验主题")
def exp_show(
    topic: str = typer.Argument(...),
    include_unreviewed: bool = typer.Option(False, "--all", help="Include unreviewed entries"),
    space: Optional[Path] = typer.Option(None, "--space"),  # noqa: B008, UP045
) -> None:
    with cli_errors():
        space = resolve_space(space)
        res = _engine(space).read_topic(topic=topic, include_unreviewed=include_unreviewed)
        if not res.get("exists"):
            console.print(f"[dim]Topic {topic!r} not found.[/dim]")
            return
        entries = res.get("entries", [])
        if not entries:
            console.print("[dim]No entries in this topic.[/dim]")
            return
        for ent in entries:
            console.print(f"[cyan]{ent['entry_id']}[/cyan] ({ent['status']}) — {ent['title']}")
            for lesson in ent.get("lessons", []):
                console.print(f"  - {lesson}", markup=False)


@app.command("approve", help="Approve pending experience or cache / 批准待审经验")
def exp_approve(
    target: str = typer.Argument(""),
    space: Optional[Path] = typer.Option(None, "--space"),  # noqa: B008, UP045
) -> None:
    with cli_errors():
        space = resolve_space(space)
        cmd = f"/approve {target}".strip()
        lines, _ = handle_review_command(cmd, _engine(space), None)
        for line in lines:
            console.print(line, markup=False)


@app.command("reject", help="Reject pending experience or cache / 拒绝待审经验")
def exp_reject(
    target: str = typer.Argument(...),
    space: Optional[Path] = typer.Option(None, "--space"),  # noqa: B008, UP045
) -> None:
    with cli_errors():
        space = resolve_space(space)
        lines, _ = handle_review_command(f"/reject {target}", _engine(space), None)
        for line in lines:
            console.print(line, markup=False)
