"""Error hierarchy.

Every error carries a stable machine-readable ``code`` so that LLM brains,
audit logs and UIs can react without parsing messages.
"""

from __future__ import annotations

from typing import Any


class SomiError(Exception):
    """Base class for all Somi errors."""

    code: str = "SOMI_ERROR"

    def __init__(self, message: str, **details: Any) -> None:
        super().__init__(message)
        self.message = message
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, "details": self.details}


class ConfigError(SomiError):
    code = "CONFIG_ERROR"


class SchemaError(SomiError):
    code = "SCHEMA_ERROR"


class PluginError(SomiError):
    code = "PLUGIN_ERROR"


class GuardRejectionError(SomiError):
    """Raised when the Guard refuses a command. Never retried automatically."""

    code = "GUARD_REJECTED"

    def __init__(self, message: str, *, rule: str, **details: Any) -> None:
        super().__init__(message, rule=rule, **details)
        self.rule = rule
