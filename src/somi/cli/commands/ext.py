"""Discover extension metadata and run explicitly granted, stateless commands."""

from __future__ import annotations

import json
from pathlib import Path
from threading import Event
from typing import Annotated

import typer

from somi.cli.context import cli_errors, get_catalog
from somi.core.access.permissions import CapabilityGrant
from somi.core.audit import AuditEvent, AuditLogger
from somi.core.errors import ConfigError, SomiError
from somi.core.extensions.permissions import authorize, load_grants
from somi.core.extensions.process import process_handlers
from somi.core.registry import CapabilityRegistry
from somi.core.workspace.paths import resolve_space
from somi.i18n import get_lang
from somi.safety.guard import Charter, Guard


def candidates(plugin: str | None = None) -> list[str]:
    cat = get_catalog()
    if plugin:
        return [c.id for c in cat.get_plugin(plugin).manifest.commands]
    return ["list", *(p.id for p in cat.plugins.values() if p.manifest.commands)]


def complete(ctx: typer.Context, incomplete: str) -> list[str]:
    try:
        return [s for s in candidates(ctx.params.get("plugin")) if s.startswith(incomplete)]
    except SomiError:
        return []


def dispatch(
    space: Path,
    plugin: str = "list",
    operation: str | None = None,
    raw: str = "{}",
    *,
    help_only: bool = False,
    token: Event | None = None,
) -> str:
    cat = get_catalog()
    lines = []
    if plugin == "list" and operation:
        raise ConfigError("Usage: somi ext list")
    if plugin != "list":
        cat.get_plugin(plugin)
    for reg in cat.plugins.values():
        if plugin not in ("list", reg.id):
            continue
        for cmd in reg.manifest.commands:
            if operation and operation != cmd.id:
                continue
            cap = cat.get_capability(cmd.capability)
            registry = CapabilityRegistry()
            interface = registry.load_yaml(cap.interface_path)
            tool = registry.get_tool(cmd.tool)
            if interface.plugin.kind != "capability" or not tool.safety.read_only:
                raise ConfigError("Command requires read-only capability")
            if not operation or help_only:
                desc = cmd.zh if get_lang() == "zh-CN" else cmd.en
                lines.append(f"{reg.id} {cmd.id}  {desc}  [{reg.manifest.version}, permissions=[]]")
                if operation:
                    lines.append(
                        "--args JSON  "
                        + json.dumps(
                            next(
                                t["inputSchema"]
                                for t in registry.to_mcp_tools()
                                if t["name"] == tool.name
                            ),
                            ensure_ascii=False,
                        )
                    )
                continue
            try:
                args = json.loads(raw)
            except (ValueError, RecursionError) as exc:
                raise ConfigError("Invalid JSON / JSON 格式错误") from exc
            if not isinstance(args, dict):
                raise ConfigError("Expected a JSON object / 参数应为 JSON 对象")
            charter = Charter.from_yaml(space / "charter.yaml")
            audit = AuditLogger(space / "audit" / "extensions.jsonl")
            grant = load_grants(space).get(cap.id)
            authorize(cap, charter.plugin_policy, grant, audit)
            if not grant or grant.execution not in ("process", "isolated"):
                raise ConfigError("Extension requires process or isolated grant")
            params = Guard(charter, audit=audit).check(
                tool.name, args, tool_spec=tool, actor="extension"
            )

            def check(
                cid: str = cap.id, expected: CapabilityGrant = grant, root: Path = reg.plugin_dir
            ) -> None:
                if token is not None and token.is_set():
                    raise ConfigError("Command cancelled / 命令已取消")
                if load_grants(space).get(cid) != expected or not (root / "plugin.yaml").is_file():
                    raise ConfigError("Command grant revoked")

            handler = process_handlers(
                cap,
                {t.name for t in interface.tools},
                check,
                isolated=grant.execution == "isolated",
            )[tool.name]
            ok = False
            try:
                output = handler(params)
                ok = True
                return json.dumps(output, ensure_ascii=False, allow_nan=False)
            finally:
                audit.record(
                    AuditEvent(
                        event_type="tool_call",
                        actor=reg.id,
                        tool=tool.name,
                        outcome="ok" if ok else "error",
                    )
                )
    if operation and not lines:
        raise ConfigError("Unknown extension operation")
    return "\n".join(lines) or "No extension commands / 暂无扩展命令"


def ext(
    plugin: str = typer.Argument("list", autocompletion=complete),
    operation: str | None = typer.Argument(None, autocompletion=complete),
    args: str = typer.Option("{}", "--args"),
    space: Annotated[Path | None, typer.Option("--space")] = None,
    help_only: bool = typer.Option(False, "--help", "-h"),
) -> None:
    """Discover commands or execute with --args JSON / 发现或运行插件命令。"""
    with cli_errors():
        if help_only:
            typer.echo("somi ext list | somi ext PLUGIN COMMAND --args JSON [--space PATH]")
        typer.echo(dispatch(resolve_space(space), plugin, operation, args, help_only=help_only))
