"""Deterministic software safety Guard.

The Guard never calls an LLM. Every tool invocation must pass ``Guard.check``
before reaching the arbiter or any hardware/simulation backend.
"""

from __future__ import annotations

import math
from typing import Any

from somi.contracts.capability import ToolSpec
from somi.core.audit.logger import AuditEvent, AuditLogger
from somi.core.errors import GuardRejectionError
from somi.safety.guard.charter import Charter
from somi.safety.guard.geometry import segment_intersects_box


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

    def normalize(self, spec: ToolSpec, args: dict[str, Any], actor: str) -> dict[str, Any]:
        values = dict(args)

        def reject(param: str) -> None:
            self._reject(
                f"Invalid or missing parameter: {param}",
                rule="interface.invalid_argument",
                actor=actor,
                tool=spec.name,
                args=args,
            )

        for extra in values.keys() - spec.params.keys():
            reject(extra)
        for key, param in spec.params.items():
            if key not in values:
                if param.default is not None:
                    values[key] = param.default
                elif not param.required:
                    continue
                else:
                    reject(key)
            value = values[key]
            if value is None and not param.required:
                values.pop(key, None)
                continue
            allowed = {"float": (float, int), "int": (int,), "bool": (bool,), "str": (str,)}
            if type(value) not in allowed[param.type]:
                reject(key)
            if param.type in ("float", "int"):
                try:
                    if not math.isfinite(value):
                        reject(key)
                except OverflowError:
                    reject(key)
            if spec.name == "set_gripper" and key == "state" and value not in ("open", "close"):
                reject(key)
        return values

    def check_path(
        self,
        start: list[float],
        args: dict[str, Any],
        actor: str,
        *,
        margin: float = 0,
        workspace: bool = True,
    ) -> None:
        if not math.isfinite(margin) or margin < 0:
            raise ValueError("Invalid path uncertainty")
        if margin and workspace:
            ws = self._charter.workspace
            for i, k in enumerate("xyz"):
                bound = getattr(ws, k)
                if (
                    min(start[i], args[k]) - margin < bound.min_si()
                    or max(start[i], args[k]) + margin > bound.max_si()
                ):
                    self._reject(
                        "Uncertain workspace boundary",
                        rule="workspace.uncertainty",
                        actor=actor,
                        tool="move_to_pose",
                        args=args,
                    )
        # 线段与轴对齐禁区的相交区间，边界接触也拒绝。
        for zone in self._charter.forbidden_zones:
            bounds = (zone.x, zone.y, zone.z)
            if zone.frame != self._charter.workspace.frame or segment_intersects_box(
                start,
                [args["x"], args["y"], args["z"]],
                [bound.min_si() - margin for bound in bounds],
                [bound.max_si() + margin for bound in bounds],
            ):
                self._reject(
                    f"Path may enter {zone.name}",
                    rule=f"forbidden_zone.{zone.name}",
                    actor=actor,
                    tool="move_to_pose",
                    args=args,
                )

    def evaluate_pose(self, x: float, y: float, z: float) -> tuple[bool, str]:
        """Non-throwing check whether ``(x, y, z)`` satisfies workspace & forbidden zones."""
        ws = self._charter.workspace
        for axis_name, val, axis_limit in (("x", x, ws.x), ("y", y, ws.y), ("z", z, ws.z)):
            lo, hi = axis_limit.min_si(), axis_limit.max_si()
            if val < lo:
                return False, f"{axis_name}={val}m below charter workspace min {lo}m"
            if val > hi:
                return False, f"{axis_name}={val}m above charter workspace max {hi}m"
        for zone in self._charter.forbidden_zones:
            if zone.contains(x, y, z):
                return False, f"target ({x}, {y}, {z}) enters charter forbidden zone '{zone.name}'"
        return True, "allowed by charter"

    def check_point(self, point: list[float], actor: str, tool: str = "move_to_pose") -> None:
        """Reject if a 3D point (e.g. an intermediate arm link) enters a forbidden zone."""
        x, y, z = float(point[0]), float(point[1]), float(point[2])
        for zone in self._charter.forbidden_zones:
            if zone.contains(x, y, z):
                self._reject(
                    f"Arm link at ({x:.3f}, {y:.3f}, {z:.3f}) enters forbidden zone '{zone.name}'",
                    rule=f"forbidden_zone.{zone.name}",
                    actor=actor,
                    tool=tool,
                    args={"x": x, "y": y, "z": z},
                    zone=zone.name,
                )

    def check(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        tool_spec: ToolSpec | None = None,
        actor: str = "brain",
    ) -> dict[str, Any]:
        """Validate ``tool_name(args)``; raise :class:`GuardRejectionError` on violation."""
        read_only = tool_spec.safety.read_only if tool_spec is not None else False

        # 1. Interface parameter range checks
        if tool_spec is not None:
            args = self.normalize(tool_spec, args, actor)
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

        if not read_only:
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
        return args
