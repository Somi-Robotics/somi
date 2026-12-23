"""Versioned schema base for every Somi file format.

Every persisted document declares ``schema: somi.<kind>/v<major>`` so that
data written today can still be read and migrated decades later.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import ClassVar

from pydantic import BaseModel, ConfigDict, Field, field_validator

from somi.core.errors import SchemaError

_SCHEMA_RE = re.compile(r"^somi\.(?P<kind>[a-z][a-z0-9_]*)/v(?P<major>[1-9][0-9]*)$")


@dataclass(frozen=True)
class SchemaId:
    """Parsed ``somi.<kind>/v<major>`` identifier."""

    kind: str
    major: int

    @classmethod
    def parse(cls, value: str) -> SchemaId:
        match = _SCHEMA_RE.match(value)
        if match is None:
            raise SchemaError(f"invalid schema id: {value!r}", value=value)
        return cls(kind=match["kind"], major=int(match["major"]))

    def __str__(self) -> str:
        return f"somi.{self.kind}/v{self.major}"


class VersionedModel(BaseModel):
    """Base for persisted documents.

    Subclasses set ``SCHEMA_KIND`` / ``SCHEMA_MAJOR``. Unknown fields are rejected
    so typos never silently disable a safety rule.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)

    SCHEMA_KIND: ClassVar[str] = ""
    SCHEMA_MAJOR: ClassVar[int] = 1

    schema_id: str = Field(alias="schema")

    @field_validator("schema_id")
    @classmethod
    def _check_schema(cls, value: str) -> str:
        sid = SchemaId.parse(value)
        if cls.SCHEMA_KIND and sid.kind != cls.SCHEMA_KIND:
            raise ValueError(f"expected kind {cls.SCHEMA_KIND!r}, got {sid.kind!r}")
        if sid.major != cls.SCHEMA_MAJOR:
            raise ValueError(
                f"unsupported major version v{sid.major} (supported: v{cls.SCHEMA_MAJOR})"
            )
        return value
