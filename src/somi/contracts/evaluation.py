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


@dataclass(frozen=True)
class TaskOutcome:
    """Independent evidence channels. None means no defensible judgment."""

    protocol: str
    termination: Literal["script", "reply", "empty_reply", "turn_limit", "error"]
    claim: bool | None
    robot: bool | None
    verdict: Evaluation
    robot_reason: str
    action_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if not self.protocol.strip() or not self.robot_reason.strip():
            raise ValueError("Missing protocol or observation provenance")
        if self.termination not in ("script", "reply", "empty_reply", "turn_limit", "error"):
            raise ValueError("Invalid termination")
        if any(v is not None and type(v) is not bool for v in (self.claim, self.robot)):
            raise ValueError("Invalid judgment")
        if self.claim is not None and self.termination != "reply":
            raise ValueError("Claim requires a final response")
        if self.robot is not None and not self.action_ids:
            raise ValueError("Robot judgment requires observations")

    @property
    def goal(self) -> bool | None:
        return None if self.verdict.status == "unverified" else self.verdict.status == "passed"

    @property
    def false_success(self) -> bool | None:
        if self.claim is not True or self.goal is None:
            return None
        return not self.goal

    @property
    def passed(self) -> bool:
        return self.termination in ("script", "reply") and self.goal is True
