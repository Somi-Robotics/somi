"""Capability registry: loads ``interface.yaml`` specs and exports LLM tool schemas."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from somi.contracts.capability import InterfaceSpec, ParamSpec, ToolSpec
from somi.core.errors import PluginError

_JSON_TYPE: dict[str, str] = {
    "float": "number",
    "int": "integer",
    "str": "string",
    "bool": "boolean",
}


def _param_to_json_schema(param: ParamSpec) -> dict[str, Any]:
    schema: dict[str, Any] = {"type": _JSON_TYPE[param.type]}
    parts: list[str] = []
    if param.description:
        parts.append(param.description)
    if param.unit is not None:
        parts.append(f"unit={param.unit.value}")
    if param.frame is not None:
        parts.append(f"frame={param.frame}")
    if param.range is not None:
        schema["minimum"] = param.range[0]
        schema["maximum"] = param.range[1]
        parts.append(f"range=[{param.range[0]}, {param.range[1]}]")
    if param.default is not None:
        schema["default"] = param.default
    if parts:
        schema["description"] = "; ".join(parts)
    return schema


def _tool_description(tool: ToolSpec) -> str:
    lines = [tool.summary]
    if tool.preconditions:
        lines.append("Preconditions: " + "; ".join(tool.preconditions))
    if tool.side_effects:
        lines.append("Side effects: " + "; ".join(tool.side_effects))
    if tool.failure_modes:
        modes = ", ".join(f"{m.code} ({m.hint})" for m in tool.failure_modes)
        lines.append(f"Failure modes: {modes}")
    return "\n".join(lines)


def _tool_input_schema(tool: ToolSpec) -> dict[str, Any]:
    properties = {name: _param_to_json_schema(spec) for name, spec in tool.params.items()}
    required = [
        name for name, spec in tool.params.items() if spec.required and spec.default is None
    ]
    return {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }


class CapabilityRegistry:
    """In-memory registry of loaded plugin interfaces and their tools."""

    def __init__(self) -> None:
        self._specs: dict[str, InterfaceSpec] = {}
        self._tools: dict[str, tuple[str, ToolSpec]] = {}

    def register(self, spec: InterfaceSpec, *, exclude_tools: set[str] | None = None) -> None:
        plugin_id = spec.plugin.id
        if plugin_id in self._specs:
            raise PluginError(f"plugin already registered: {plugin_id!r}", plugin_id=plugin_id)
        excluded = exclude_tools or set()
        tools = [t for t in spec.tools if t.name not in excluded]
        for tool in tools:
            if tool.name in self._tools:
                owner = self._tools[tool.name][0]
                raise PluginError(
                    f"duplicate tool {tool.name!r} (already owned by {owner!r})",
                    tool=tool.name,
                    owner=owner,
                )
        self._specs[plugin_id] = spec.model_copy(update={"tools": tools}) if excluded else spec
        for tool in tools:
            self._tools[tool.name] = (plugin_id, tool)

    def load_yaml(self, path: Path, *, exclude_tools: set[str] | None = None) -> InterfaceSpec:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        spec = InterfaceSpec.model_validate(raw)
        self.register(spec, exclude_tools=exclude_tools)
        return spec

    def unregister(self, plugin_id: str) -> None:
        """Withdraw one interface from future discovery."""
        self._specs = {k: v for k, v in self._specs.items() if k != plugin_id}
        self._tools = {k: v for k, v in self._tools.items() if v[0] != plugin_id}

    def get_tool(self, name: str) -> ToolSpec:
        if name not in self._tools:
            raise PluginError(f"unknown tool: {name!r}", tool=name)
        return self._tools[name][1]

    def list_specs(self) -> list[InterfaceSpec]:
        return list(self._specs.values())

    def list_tools(self) -> list[ToolSpec]:
        return [tool for _, tool in self._tools.values()]

    def to_mcp_tools(self) -> list[dict[str, Any]]:
        """Export tools in MCP ``Tool`` dictionary format."""
        return [
            {
                "name": tool.name,
                "description": _tool_description(tool),
                "inputSchema": _tool_input_schema(tool),
            }
            for tool in self.list_tools()
        ]

    def to_openai_tools(self) -> list[dict[str, Any]]:
        """Export tools in OpenAI-compatible function-calling format."""
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": _tool_description(tool),
                    "parameters": _tool_input_schema(tool),
                },
            }
            for tool in self.list_tools()
        ]
