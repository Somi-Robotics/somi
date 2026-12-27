"""``somi capability`` — inspect discovered capability plugins and tool schemas."""

from __future__ import annotations

import typer
from rich.table import Table

from somi.cli.context import cli_errors, complete_capability_id, console, get_catalog
from somi.core.registry.registry import CapabilityRegistry

app = typer.Typer(no_args_is_help=True, help="Capability plugins / 能力管理")


@app.command("list", help="List discovered capabilities / 列出所有能力")
def capability_list() -> None:
    with cli_errors():
        cat = get_catalog()
        table = Table(title="Somi Capabilities")
        table.add_column("CAPABILITY", style="bold cyan")
        table.add_column("KIND")
        table.add_column("PLUGIN")
        table.add_column("SUMMARY")
        for cid, reg in sorted(cat.capabilities.items()):
            table.add_row(cid, reg.spec.builtin_kind, reg.plugin.id, reg.spec.summary)
        console.print(table)


@app.command("info", help="Show tools exposed by a capability / 查看能力工具")
def capability_info(
    capability_id: str = typer.Argument(..., autocompletion=complete_capability_id),
) -> None:
    with cli_errors():
        reg = get_catalog().get_capability(capability_id)
        cap_reg = CapabilityRegistry()
        cap_reg.load_yaml(reg.interface_path)
        table = Table(title=f"Capability: {capability_id}")
        table.add_column("TOOL", style="bold green")
        table.add_column("RISK")
        table.add_column("SUMMARY")
        for tool in cap_reg.list_tools():
            table.add_row(tool.name, tool.safety.risk, tool.summary)
        console.print(table)
