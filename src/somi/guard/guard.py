"""Deterministic software safety Guard.

The Guard never calls an LLM. Every tool invocation must pass ``Guard.check``
before reaching the arbiter or any hardware/simulation backend.
"""

from __future__ import annotations

from typing import Any

from somi.audit.logger import AuditEvent, AuditLogger
from somi.core.errors import GuardRejectionError
from somi.guard.charter import Charter
from somi.registry.models import ToolSpec


class Guard:
    """Validates tool calls against a :class:`Charter` and optional :class:`ToolSpec`."""

    def __init__(
        self,
        charter: Charter,
        audit: AuditLogger | None = None,
        *,
        embodiment_id: str | None = None,
    ) -> None:
        self._charter = charter
        self._audit = audit
        self._embodiment_id = embodiment_id

    @property
    def charter(self) -> Charter:
        return self._charter

    def _reject(
        self,
        message: str,
        *,
        rule: str,
        actor: str,
        tool: str,
        args: dict[str, Any],
        **details: Any,
    ) -> None:
        if self._audit is not None:
            self._audit.record(
                AuditEvent(
                    event_type="guard_reject",
                    actor=actor,
                    tool=tool,
                    args=args,
                    outcome="rejected",
                    reason=message,
                    rule=rule,
                    embodiment_id=self._embodiment_id,
                )
            )
        raise GuardRejectionError(message, rule=rule, tool=tool, **details)

    def check(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        tool_spec: ToolSpec | None = None,
        actor: str = "brain",
    ) -> None:
        """Validate ``tool_name(args)``; raise :class:`GuardRejectionError` on violation."""
        # 1. Interface parameter range checks
        if tool_spec is not None:
            for pname, pspec in tool_spec.params.items():
                if pname in args and pspec.range is not None:
                    val = float(args[pname])
                    lo, hi = pspec.range
                    if not (lo <= val <= hi):
                        self._reject(
                            f"parameter '{pname}'={val} out of interface range [{lo}, {hi}]",
                            rule=f"interface.{tool_name}.{pname}.range",
                            actor=actor,
                            tool=tool_name,
                            args=args,
                            value=val,
                            range=[lo, hi],
                        )

        # 2. Workspace bounds (x, y, z in SI meters)
        ws = self._charter.workspace
        for axis_name, axis_limit in (("x", ws.x), ("y", ws.y), ("z", ws.z)):
            if axis_name in args:
                val = float(args[axis_name])
                lo, hi = axis_limit.min_si(), axis_limit.max_si()
                if val < lo:
                    self._reject(
                        f"{axis_name}={val}m below workspace min {lo}m",
                        rule=f"workspace.{axis_name}.min",
                        actor=actor,
                        tool=tool_name,
                        args=args,
                        value=val,
                        limit=lo,
                    )
                if val > hi:
                    self._reject(
                        f"{axis_name}={val}m above workspace max {hi}m",
                        rule=f"workspace.{axis_name}.max",
                        actor=actor,
                        tool=tool_name,
                        args=args,
                        value=val,
                        limit=hi,
                    )

        # 3. Forbidden zones
        if all(k in args for k in ("x", "y", "z")):
            x, y, z = float(args["x"]), float(args["y"]), float(args["z"])
            for zone in self._charter.forbidden_zones:
                if zone.contains(x, y, z):
                    self._reject(
                        f"target ({x}, {y}, {z}) enters forbidden zone '{zone.name}'",
                        rule=f"forbidden_zone.{zone.name}",
                        actor=actor,
                        tool=tool_name,
                        args=args,
                        zone=zone.name,
                    )

        # 4. Speed scale limit
        if "speed_scale" in args:
            speed = float(args["speed_scale"])
            max_speed = self._charter.limits.max_speed_scale
            if speed > max_speed:
                self._reject(
                    f"speed_scale={speed} exceeds charter limit {max_speed}",
                    rule="limits.max_speed_scale",
                    actor=actor,
                    tool=tool_name,
                    args=args,
                    value=speed,
                    limit=max_speed,
                )

        # 5. Gripper force limit
        if "force_limit" in args:
            force = float(args["force_limit"])
            max_force = self._charter.limits.max_gripper_force.to_si().value
            if force > max_force:
                self._reject(
                    f"force_limit={force}N exceeds charter limit {max_force}N",
                    rule="limits.max_gripper_force",
                    actor=actor,
                    tool=tool_name,
                    args=args,
                    value=force,
                    limit=max_force,
                )

        if self._audit is not None:
            self._audit.record(
                AuditEvent(
                    event_type="guard_allow",
                    actor=actor,
                    tool=tool_name,
                    args=args,
                    outcome="ok",
                    embodiment_id=self._embodiment_id,
                )
            )
