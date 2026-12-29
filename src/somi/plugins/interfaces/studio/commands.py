"""Operator commands use the same action path as the current session."""

from __future__ import annotations

import math
from collections.abc import Callable
from threading import Event
from typing import Any

from somi.core.errors import GuardRejectionError
from somi.core.runtime.session import SomiSession


def tools(session: SomiSession) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {}
    for robot in session.members:
        prefix = robot + "__" if session.router else ""
        result[robot] = {
            spec.name.removeprefix(prefix): spec.name
            for spec in session.registry.list_tools()
            if spec.name.startswith(prefix)
        }
    return result


def position(state: dict[str, Any]) -> str | None:
    ee = state.get("end_effector")
    if isinstance(ee, dict) and ee.get("position_m") is not None:
        return f"{ee.get('frame', '未知参考系')} (m) {ee['position_m']}"
    return None


def execute_local(
    s: SomiSession, text: str, token: Event, post: Callable[[str, str], None]
) -> None:
    available = tools(s)

    def invoke(robot: str, name: str, **kwargs: Any) -> dict[str, Any]:
        s.ensure_active(token)
        tool = available[robot][name]
        if s.router:
            return s.dispatch(tool, kwargs, token=token, actor="operator")
        return s.members[robot].arbiter.dispatch(tool, kwargs, token=token, actor="operator")

    args = text.split()
    if text in s.operator_commands:
        post("reply", s.operator_commands[text](s, token, post))
    elif text == "/state":
        for robot in available:
            try:
                state = invoke(robot, "get_body_state")
                fields = [position(state) or str(state.get("station") or "位置不可用")]
                if not position(state) and not state.get("station"):
                    readings = []
                    for spec in s.members[robot].backend.display_signals():
                        value: Any = state.get(spec.group)
                        if spec.key:
                            value = value.get(spec.key) if isinstance(value, dict) else None
                        values = value if isinstance(value, (tuple, list)) else [value]
                        if 0 < len(values) <= 32 and all(
                            type(v) in (float, int) and math.isfinite(v * spec.scale)
                            for v in values
                        ):
                            text_value = ", ".join(f"{v * spec.scale:g}" for v in values)
                            readings.append(f"{spec.label} {text_value} {spec.unit}")
                    fields = readings or fields
                grip = state.get("gripper")
                if isinstance(grip, dict) and "holding_object" in grip:
                    fields.append("持物 " + str(grip["holding_object"] or "无"))
                if state.get("withheld_signals"):
                    fields.append("权限已屏蔽 " + ", ".join(state["withheld_signals"]))
                post("reply", " · ".join([robot, *fields]))
            except Exception:
                s.ensure_active(token)
                post("error", f"{robot} · 状态不可用")
    elif args[0] == "/move" and len(args) == 5:
        robot = args[1]
        if "move_to_pose" not in available.get(robot, {}):
            post("error", "该设备未提供移动能力")
            return
        x, y, z = map(float, args[2:])
        if not all(map(math.isfinite, (x, y, z))):
            raise ValueError
        try:
            invoke(robot, "move_to_pose", x=x, y=y, z=z, speed_scale=0.25)
        except GuardRejectionError:
            post("error", f"{robot} · 控制被拒绝或中断，请核对状态")
            return
        except Exception:
            post("error", f"{robot} · 动作结果未知，请先核对状态，勿重复执行")
            return
        try:
            measured = position(invoke(robot, "get_body_state"))
        except Exception:
            measured = None
        post(
            "reply",
            f"{robot} · 已执行 · "
            + (f"实测 {measured}" if measured else "位置未验证（权限受限或回读不可用）"),
        )
    else:
        raise ValueError
