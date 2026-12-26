"""Local reviewed revisions. Activation is explicit, independent of experience retrieval."""

from collections.abc import Callable
from math import ceil, dist
from statistics import fmean, median
from threading import RLock

from somi.contracts.evaluation import Evaluation
from somi.contracts.skill import (
    CalibrationCandidate,
    MotionSkill,
    PerformanceKey,
    PerformanceSample,
)


class Skills:
    def __init__(self) -> None:
        self._lock = RLock()
        self._versions: dict[tuple[str, int], tuple[MotionSkill, str]] = {}
        self._active: dict[str, int] = {}
        self._verified: dict[tuple[str, int], str] = {}
        self._revoked: set[tuple[str, int]] = set()
        self._samples: dict[tuple[str, str], PerformanceSample] = {}

    def propose(self, skill: MotionSkill, author: str) -> None:
        key = skill.name, skill.revision
        with self._lock:
            if not author.strip() or key in self._versions:
                raise ValueError("Invalid or duplicate proposal")
            self._versions[key] = skill, author

    def verify(
        self,
        name: str,
        revision: int,
        *,
        reviewer: str,
        validate: Callable[[MotionSkill], tuple[str, Evaluation]],
    ) -> None:
        key = name, revision
        skill, author = self._versions[key]
        if not reviewer.strip() or reviewer.strip() == author.strip():
            raise ValueError("Independent review required")
        run, verdict = validate(skill)
        if not run.strip() or verdict.status != "passed":
            raise ValueError("Verification failed")
        with self._lock:
            self._verified[key] = run

    def activate(self, name: str, revision: int) -> None:
        key = name, revision
        with self._lock:
            if key not in self._verified or key in self._revoked:
                raise ValueError("Revision unavailable")
            self._active[name] = revision

    def revoke(self, name: str, revision: int) -> None:
        with self._lock:
            self._revoked.add((name, revision))
            if self._active.get(name) == revision:
                del self._active[name]

    def current(self, name: str) -> MotionSkill:
        with self._lock:
            if name not in self._active:
                raise ValueError("No active revision")
            return self._versions[name, self._active[name]][0]

    def record(self, sample: PerformanceSample) -> None:
        with self._lock:
            key = sample.run_id, sample.action_id
            if self._samples.setdefault(key, sample) != sample:
                raise ValueError("Conflicting performance sample")

    def samples(self, key: PerformanceKey) -> list[PerformanceSample]:
        with self._lock:
            return [s for s in self._samples.values() if s.profile == key]

    def distribution(self, key: PerformanceKey) -> dict[str, int | float | None]:
        samples = self.samples(key)
        errors = sorted(dist(s.measured, s.target) for s in samples)
        return dict(
            samples=len(samples),
            runs=len({s.run_id for s in samples}),
            median_m=median(errors) if errors else None,
            p95_m=errors[ceil(0.95 * len(errors)) - 1] if errors else None,
            outside_tolerance=sum(dist(s.measured, s.target) > s.tolerance_m for s in samples),
        )

    def candidate(self, key: PerformanceKey) -> CalibrationCandidate:
        """Give each independent run equal weight, including runs with corrections."""
        samples = self.samples(key)
        if not samples:
            raise ValueError("Missing performance evidence")
        groups: dict[str, list[PerformanceSample]] = {}
        for sample in samples:
            groups.setdefault(sample.run_id, []).append(sample)

        def mean_error(i: int) -> float:
            return fmean(
                fmean(s.measured[i] - s.target[i] for s in batch) for batch in groups.values()
            )

        return CalibrationCandidate(
            profile=key,
            source_runs=frozenset(groups),
            measured_minus_target_m=(mean_error(0), mean_error(1), mean_error(2)),
        )

    @staticmethod
    def validate_candidate(
        candidate: CalibrationCandidate, holdout: PerformanceSample
    ) -> Evaluation:
        if holdout.run_id in candidate.source_runs or holdout.profile != candidate.profile:
            return Evaluation("unverified", ("missing_independent_sample",))
        corrected = [
            v - bias
            for v, bias in zip(holdout.measured, candidate.measured_minus_target_m, strict=True)
        ]
        if dist(corrected, holdout.target) >= dist(holdout.measured, holdout.target):
            return Evaluation("failed", ("no_improvement",))
        return Evaluation("passed")
