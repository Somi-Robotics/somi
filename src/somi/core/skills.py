"""Local reviewed revisions. Activation is explicit, independent of experience retrieval."""

from collections.abc import Callable
from math import dist
from statistics import fmean
from threading import RLock

from somi.contracts.evaluation import Evaluation
from somi.contracts.skill import CalibrationCandidate, MotionSkill, PerformanceSample


class Skills:
    def __init__(self) -> None:
        self._lock = RLock()
        self._versions: dict[tuple[str, int], tuple[MotionSkill, str]] = {}
        self._active: dict[str, int] = {}
        self._verified: dict[tuple[str, int], str] = {}
        self._revoked: set[tuple[str, int]] = set()
        self._samples: list[PerformanceSample] = []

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
            self._samples.append(sample)

    def errors(self, embodiment: str, payload: str, calibration: str) -> list[float]:
        with self._lock:
            return [
                dist(s.measured, s.target)
                for s in self._samples
                if (s.embodiment, s.payload, s.calibration) == (embodiment, payload, calibration)
            ]

    def candidate(self, embodiment: str, payload: str, calibration: str) -> CalibrationCandidate:
        """Summarize a homogeneous group without rewriting a body or mixing load cases."""
        with self._lock:
            samples = [
                s
                for s in self._samples
                if (s.embodiment, s.payload, s.calibration) == (embodiment, payload, calibration)
            ]
        if not samples:
            raise ValueError("Missing performance evidence")

        def mean_error(i: int) -> float:
            return fmean(s.measured[i] - s.target[i] for s in samples)

        return CalibrationCandidate(
            embodiment=embodiment,
            payload=payload,
            base_version=calibration,
            source_runs=frozenset(s.run_id for s in samples),
            measured_minus_target_m=(mean_error(0), mean_error(1), mean_error(2)),
        )

    @staticmethod
    def validate_candidate(
        candidate: CalibrationCandidate, holdout: PerformanceSample
    ) -> Evaluation:
        key = candidate.embodiment, candidate.payload, candidate.base_version
        if (
            holdout.run_id in candidate.source_runs
            or not holdout.run_id
            or (holdout.embodiment, holdout.payload, holdout.calibration) != key
        ):
            return Evaluation("unverified", ("missing_independent_sample",))
        corrected = [
            v - bias
            for v, bias in zip(holdout.measured, candidate.measured_minus_target_m, strict=True)
        ]
        if dist(corrected, holdout.target) >= dist(holdout.measured, holdout.target):
            return Evaluation("failed", ("no_improvement",))
        return Evaluation("passed")
