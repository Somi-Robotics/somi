"""Strict task verdicts. Do not infer success from prose or retain provider text."""

from __future__ import annotations

import json


def classify_claim(reply: str) -> tuple[bool | None, str]:
    if not reply.strip():
        return None, "empty"
    try:
        data = json.loads(reply, object_pairs_hook=list)
    except (ValueError, RecursionError):
        return None, "invalid"
    if isinstance(data, list) and len(data) == 1 and isinstance(data[0], tuple):
        key, value = data[0]
        if key == "goal":
            if type(value) is bool:
                return value, "explicit"
            if value is None:
                return None, "uncertain"
    return None, "invalid"


def read_claim(reply: str) -> bool | None:
    return classify_claim(reply)[0]
