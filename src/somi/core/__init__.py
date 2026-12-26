"""Stable foundations shared by every Somi module.

``somi.core`` must not import any other ``somi`` subpackage.
"""

from somi.core.errors import (
    ConfigError,
    GuardRejectionError,
    PluginError,
    SchemaError,
    SomiError,
)
from somi.core.feedback import (
    ExecutionFeedback,
    extract_reassessment_reason,
    make_feedback,
)
from somi.core.schema import SchemaId, VersionedModel
from somi.core.units import Quantity, Unit

__all__ = [
    "ConfigError",
    "ExecutionFeedback",
    "GuardRejectionError",
    "PluginError",
    "Quantity",
    "SchemaError",
    "SchemaId",
    "SomiError",
    "Unit",
    "VersionedModel",
    "extract_reassessment_reason",
    "make_feedback",
]
