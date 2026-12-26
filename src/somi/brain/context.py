"""Model-facing tool results. Never mutate the underlying audit or replay record."""

from __future__ import annotations

import json
from typing import Any


def encode(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class ObservationHistory:
    """Keep the two newest observation turns for each robot, tool and camera."""

    def __init__(self) -> None:
        self._groups: dict[tuple[str, str], list[tuple[int, int, str]]] = {}

    def track(
        self, messages: list[dict[str, Any]], turn: int, name: str, payload: dict[str, Any]
    ) -> None:
        result = payload.get("result")
        if not payload.get("ok") or not isinstance(result, dict) or "execution_feedback" in result:
            return
        tool = name.rsplit("__", 1)[-1]
        summary: dict[str, Any]
        camera = ""
        if tool == "detect_objects_vision":
            objects = result.get("objects")
            camera = result.get("camera", "")
            if not camera or not isinstance(camera, str) or not isinstance(objects, dict):
                return
            # Retain object identities, never stale coordinates.
            summary = {"camera": camera, "detected": list(objects)}
        elif tool == "get_body_state":
            if (
                not isinstance(result.get("motion"), dict)
                or result["motion"].get("estopped")
                or not isinstance(result.get("gripper"), dict)
            ):
                return
            summary = {k: result[k] for k in ("end_effector", "gripper", "motion") if k in result}
            summary["gripper"] = {
                k: v for k, v in result["gripper"].items() if k != "collision_bounds_pinch"
            }
        else:
            return
        short = encode({"ok": True, "historical_summary": summary})
        group = self._groups.setdefault((name, camera), [])
        group.append((turn, len(messages) - 1, short))
        while group[0][0] < turn and len({t for t, _, _ in group}) > 2:
            _, idx, content = group.pop(0)
            original = messages[idx]
            if len(content) < len(original["content"]):
                messages[idx] = {**original, "content": content}


def request_sizes(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, int]:
    """UTF-8 content sizes, not billed tokens or HTTP transfer sizes."""
    sizes = {
        "tools_bytes": len(encode(tools).encode()),
        "tool_results_bytes": 0,
        "assistant_bytes": 0,
        "instructions_bytes": 0,
    }
    for message in messages:
        key = {"tool": "tool_results_bytes", "assistant": "assistant_bytes"}.get(
            message["role"], "instructions_bytes"
        )
        sizes[key] += len(encode(message).encode())
    return sizes


def provider_usage(item: Any) -> dict[str, int]:
    usage = getattr(item, "usage", None)
    fields = {
        key: value
        for key in (
            "total_tokens",
            "prompt_tokens",
            "completion_tokens",
            "prompt_cache_hit_tokens",
            "prompt_cache_miss_tokens",
        )
        if isinstance(value := getattr(usage, key, None), int) and value >= 0
    }
    cached = getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", None)
    if isinstance(cached, int) and cached >= 0:
        fields.setdefault("prompt_cache_hit_tokens", cached)
    return fields
