"""Hardware-agnostic execution feedback protocol shared across plugins and Brain."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict


class ExecutionFeedback(BaseModel):
    """Standardized post-action or error feedback emitted by drivers and capabilities.

    The Brain reads only ``requires_reassessment`` and ``message``; hardware-specific
    diagnostics live in ``code`` and the tool's own domain payload.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    severity: Literal["info", "warning", "error"] = "warning"
    code: str
    requires_reassessment: bool = False
    message: str


def make_feedback(
    *,
    code: str,
    message: str,
    severity: Literal["info", "warning", "error"] = "warning",
    requires_reassessment: bool = False,
) -> dict[str, Any]:
    """Build a validated, JSON-serializable ``execution_feedback`` mapping."""
    return ExecutionFeedback(
        severity=severity,
        code=code,
        requires_reassessment=requires_reassessment,
        message=message,
    ).model_dump()


def extract_reassessment_reason(payload: Mapping[str, Any]) -> str | None:
    """Return reassessment message if ``payload`` carries a reassessment feedback flag."""
    raw = payload.get("execution_feedback")
    if not isinstance(raw, Mapping):
        return None
    if not raw.get("requires_reassessment"):
        return None
    msg = raw.get("message") or raw.get("code")
    return str(msg) if msg else "execution feedback requires reassessment"
