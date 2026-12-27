"""End the default handover planning loop using only successful tool feedback."""

import math
from typing import Any

Call = dict[str, Any]


def _placed(objects: Call) -> bool:
    block, tray = objects["red_cube"], objects["tray"]
    length, width = block["axis_size_m"]
    x, y = block["axis_center_m"]
    tx, ty = tray["pos_m"][:2]
    yaw_error = math.remainder(block["yaw_rad"] - tray["yaw_rad"], math.pi / 2)
    return (
        0.145 <= length <= 0.17
        and 0.04 <= width <= 0.06
        and math.hypot(x - tx, y - ty) < 0.02
        and abs(yaw_error) < math.radians(4)
        and abs(block["top_z_m"] - tray["top_z_m"] - 0.052) < 0.004
    )


def report_reason(calls: list[Call], last_turn: bool = False) -> str | None:
    """A visual stopping cue only. Support and stability remain unverified."""
    if not calls:
        return None
    left = received = transferred = released = visible = retreated = False
    clear: set[str] = set()
    try:
        for call in calls:
            arm, _, tool = call["tool"].partition("__")
            if arm not in ("arm_left", "arm_right"):
                return None
            payload = call["payload"]
            if not payload["ok"]:
                clear.clear()
                visible = False
                if tool in ("move_to_pose", "set_gripper"):
                    left = received = transferred = released = False
                continue
            result = payload["result"]
            if tool == "set_gripper":
                retreated = False
                visible = False
                clear.clear()
                if call["args"]["state"] == "close":
                    held = (
                        result.get("sustained_contact") is True
                        and result["grasp_state"]["object_id"] == "red_cube"
                    )
                    if arm == "arm_left":
                        left = held
                        received = False
                    else:
                        received = left and held
                    transferred = released = False
                elif call["args"]["state"] == "open":
                    if arm == "arm_left":
                        transferred = left and received
                        left = False
                    else:
                        released = transferred
                        received = False
                        transferred = False
            elif tool == "move_to_pose":
                if released and arm == "arm_right":
                    z = result["reached_pos_m"][2]
                    retreated = (
                        math.isfinite(z)
                        and z >= 0.12
                        and result["estopped"] is False
                        and result["grasp_state"]["object_id"] is None
                    )
                visible = False
                clear.clear()
            elif tool == "get_body_state":
                if result["motion"]["estopped"]:
                    return None
                held_id = result["gripper"]["holding_object"]
                if held_id != "red_cube":
                    if arm == "arm_left":
                        left = False
                    else:
                        received = transferred = False
                if released:
                    if held_id is None:
                        clear.add(arm)
                    else:
                        return None
            elif (
                tool == "detect_objects_vision"
                and released
                and arm == "arm_right"
                and call["args"].get("camera") == "top_cam"
            ):
                objects = result["objects"]
                visible = (
                    not result.get("ambiguous")
                    and "tray" in objects
                    and "red_cube" in objects
                    and _placed(objects)
                )
            elif tool == "stop_motion":
                return None
    except (KeyError, IndexError, TypeError, ValueError, OverflowError, AttributeError):
        return None
    if released and retreated:
        if visible and len(clear) == 2:
            return "observations"
        if last_turn:
            return "budget"
    return None


def confirmation_trace(calls: list[Call]) -> dict[str, Any]:
    """Describe a behavior separately from retrieval, intent and physical success."""
    close = confirmed = None
    for index, call in enumerate(calls, 1):
        name = call["tool"]
        state = call["args"].get("state")
        payload = call["payload"]
        if name == "arm_right__set_gripper":
            close = index if payload["ok"] and state == "close" else None
            confirmed = None
        elif name == "arm_right__move_to_pose":
            confirmed = None
        elif close and name == "arm_right__get_body_state":
            gripper = payload.get("result", {}).get("gripper", {})
            confirmed = (
                index if payload["ok"] and gripper.get("holding_object") == "red_cube" else None
            )
        elif close and name == "arm_left__set_gripper" and state == "open" and payload["ok"]:
            return dict(
                close=close, confirmation=confirmed, release=index, confirmed=confirmed is not None
            )
    return dict(close=close, confirmation=confirmed, release=None, confirmed=None)
