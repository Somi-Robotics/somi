"""Multi-robot namespaced tool aggregator and router over SomiBus (ADR-06)."""

from __future__ import annotations

from typing import Any

from somi.contracts.capability import InterfaceSpec, PluginMeta
from somi.contracts.control import Priority
from somi.core.bus.base import SomiBus
from somi.core.errors import GuardRejectionError, PluginError, SomiError
from somi.core.registry.registry import CapabilityRegistry


def parse_namespaced_tool(namespaced: str) -> tuple[str, str]:
    """Split ``<robot_id>__<tool_name>`` into ``(robot_id, tool_name)``."""
    parts = namespaced.split("__")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise PluginError(
            f"invalid namespaced tool name: {namespaced!r} (expected '<robot_id>__<tool_name>')",
            tool=namespaced,
        )
    return parts[0], parts[1]


class BusToolRouter:
    """Aggregates tools from nodes in one world under ``<robot_id>__<tool_name>``."""

    def __init__(
        self,
        bus: SomiBus,
        *,
        world_id: str = "local",
        caller_id: str = "coordinator",
    ) -> None:
        self._bus = bus
        self._world_id = world_id
        self._caller_id = caller_id

    @property
    def world_id(self) -> str:
        return self._world_id

    def build_registry(self) -> CapabilityRegistry:
        """Discover nodes in ``world_id`` and return a fresh aggregated registry."""
        registry = CapabilityRegistry()
        for node in self._bus.discover_nodes(world_id=self._world_id):
            if "__" in node.robot_id:
                raise PluginError(
                    f"robot_id must not contain '__': {node.robot_id!r}",
                    robot_id=node.robot_id,
                )
            renamed_tools = []
            for tool in node.tools:
                if "__" in tool.name:
                    raise PluginError(
                        f"tool name must not contain '__': {tool.name!r}",
                        robot_id=node.robot_id,
                        tool=tool.name,
                    )
                prefix = f"[robot_id={node.robot_id}, body={node.embodiment_id}] "
                renamed_tools.append(
                    tool.model_copy(
                        update={
                            "name": f"{node.robot_id}__{tool.name}",
                            "summary": prefix + tool.summary,
                        }
                    )
                )
            spec = InterfaceSpec(
                schema_id="somi.interface/v1",
                plugin=PluginMeta(
                    id=f"bus_{node.robot_id}",
                    kind="driver",
                    version="0.1.0",
                    embodiment_id=node.embodiment_id,
                ),
                tools=renamed_tools,
            )
            registry.register(spec)
        return registry

    def refresh(self) -> CapabilityRegistry:
        """Alias for :meth:`build_registry`."""
        return self.build_registry()

    def to_openai_tools(self) -> list[dict[str, Any]]:
        return self.build_registry().to_openai_tools()

    def to_mcp_tools(self) -> list[dict[str, Any]]:
        return self.build_registry().to_mcp_tools()

    def dispatch(
        self,
        namespaced_tool: str,
        args: dict[str, Any],
        *,
        task_id: str | None = None,
        bound_run_id: str | None = None,
        actor: str | None = None,
        priority: Priority = Priority.BRAIN,
    ) -> dict[str, Any]:
        """Route a namespaced tool call to the owning robot node over the bus."""
        robot_id, tool_name = parse_namespaced_tool(namespaced_tool)
        node = self._bus.get_node(robot_id)
        if node.world_id != self._world_id:
            raise PluginError(
                f"robot {robot_id!r} belongs to world {node.world_id!r}, not {self._world_id!r}",
                robot_id=robot_id,
                world_id=node.world_id,
            )
        resp = self._bus.call_service(
            f"robots/{robot_id}/call",
            {
                "tool": tool_name,
                "args": args,
                "actor": actor if actor is not None else self._caller_id,
                "caller_id": self._caller_id,
                "priority": int(priority),
                "task_id": task_id,
                "bound_run_id": bound_run_id,
            },
        )
        if resp.get("ok"):
            result: dict[str, Any] = resp["result"]
            return result

        error = resp.get("error", {})
        code = str(resp.get("code") or error.get("code") or "SOMI_ERROR")
        message = str(error.get("message") or "remote call failed")
        details = dict(error.get("details") or {})
        if code == "GUARD_REJECTED":
            detail_rule = details.pop("rule", None)
            rule = str(resp.get("rule") or detail_rule or "guard.rejected")
            raise GuardRejectionError(message, rule=rule, **details)
        if code == "PLUGIN_ERROR":
            raise PluginError(message, **details)
        raise SomiError(message, **details)

    def resume_task(self, task_id: str) -> dict[str, bool]:
        """Explicitly resume ``task_id`` across nodes in this world after takeover release."""
        results: dict[str, bool] = {}
        for node in self._bus.discover_nodes(world_id=self._world_id):
            resp = self._bus.call_service(
                f"robots/{node.robot_id}/resume_task",
                {"task_id": task_id},
            )
            if not resp.get("ok"):
                error = resp.get("error", {})
                message = str(error.get("message") or resp.get("reason") or "resume failed")
                details = dict(error.get("details") or {})
                detail_rule = details.pop("rule", None)
                rule = str(resp.get("rule") or detail_rule or "bus.resume_rejected")
                raise GuardRejectionError(message, rule=rule, **details)
            results[node.robot_id] = bool(resp.get("resumed"))
        return results

    def finish_task(self, task_id: str) -> list[str]:
        """Detach a completed ``task_id`` from every node in this world."""
        nodes = self._bus.discover_nodes(world_id=self._world_id)
        for node in nodes:
            self._bus.call_service(
                f"robots/{node.robot_id}/finish_task",
                {"task_id": task_id},
            )
        return [n.robot_id for n in nodes]
