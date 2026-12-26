"""Task verdicts from observed evidence, independent of model completion."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal


@dataclass(frozen=True)
class Evaluation:
    status: Literal["passed", "failed", "unverified"]
    reasons: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.status not in ("passed", "failed", "unverified") or (
            self.status == "passed"
        ) == bool(self.reasons):
            raise ValueError("Inconsistent evaluation")
        if not isinstance(self.reasons, tuple) or not all(
            isinstance(r, str) and r.strip() for r in self.reasons
        ):
            raise ValueError("Invalid reasons")


Evaluator = Callable[[Mapping[str, bool]], Evaluation]


def require_all(checks: Mapping[str, bool]) -> Evaluation:
    failed = tuple(k for k, v in checks.items() if not v)
    if not checks:
        return Evaluation("unverified", ("missing_evidence",))
    return Evaluation("failed", failed) if failed else Evaluation("passed")


def evaluate(checks: Mapping[str, bool], evaluator: Evaluator | None = None) -> Evaluation:
    if evaluator is None:
        return Evaluation("unverified", ("missing_evaluator",))
    if not checks or any(type(value) is not bool for value in checks.values()):
        return Evaluation("unverified", ("invalid_evidence",))
    try:
        result = evaluator(MappingProxyType(dict(checks)))
        if isinstance(result, Evaluation):
            return result
    except Exception:
        # Provider errors may contain sensitive information.
        pass
    return Evaluation("unverified", ("evaluator_error",))
