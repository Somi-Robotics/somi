"""Read-only comparisons and source-backed relations. One store per consumer."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from math import dist, isfinite
from threading import RLock
from time import monotonic_ns

from somi.common.station import StationPose
from somi.contracts.observation import XYZ, Evidence, Observation, Relation
from somi.core.events.timeline import CLOCK_DOMAIN


@dataclass(frozen=True)
class Anchor:
    source: str
    target: str
    transform: StationPose
    calibration: str
    expires_ns: int
    error_m: float
    body_seq: int | None = None

    def resolve(self, o: Observation, target: str, now: int, *, vector: bool = False) -> XYZ:
        if (
            o.error_m is None
            or o.domain != CLOCK_DOMAIN
            or self.source != o.frame
            or self.target != target
            or self.calibration != o.calibration
            or now >= self.expires_ns
            or not o.sampled_ns <= now < o.sampled_ns + o.ttl_ns
            or (self.body_seq is not None and self.body_seq != o.body_seq)
            or not isfinite(self.error_m)
            or self.error_m < 0
        ):
            raise ValueError("Unverified transform")
        p = self.transform.local_to_world_pos(o.point)
        if vector:
            p -= self.transform.origin_xyz
        if not all(map(isfinite, p)):
            raise ValueError("Invalid transform")
        return float(p[0]), float(p[1]), float(p[2])


class EvidenceStore:
    def __init__(
        self,
        world: str,
        consumer: str,
        now: Callable[[], int] = monotonic_ns,
        *,
        run_id: str | None = None,
    ):
        self.run_id = run_id
        self.world, self.consumer, self.now = world, consumer, now
        self._lock = RLock()
        self._permissions: dict[tuple[str, str, str], int] = {}
        self._latest: dict[tuple[str, str, str], Evidence] = {}

    def share(self, observer: str, sensor: str, subject: str, *, allow: bool) -> None:
        with self._lock:
            key = observer, sensor, subject
            self._permissions[key] = (abs(self._permissions.get(key, 0)) + 1) * (1 if allow else -1)

    def _grant(self, o: Observation) -> int:
        if o.observer == self.consumer:
            return 1
        return self._permissions.get((o.observer, o.sensor, o.subject), 0)

    def receive(self, o: Observation, *, sender: str) -> Evidence:
        with self._lock:
            key = o.observer, o.sensor, o.subject
            old = self._latest.get(key)
            e = Evidence(observation=o, received_ns=self.now(), grant=self._grant(o))
            if (
                sender != o.observer
                or not self._valid(e, e.received_ns)
                or (
                    old
                    and (
                        old.observation.sequence >= o.sequence
                        or old.observation.sampled_ns > o.sampled_ns
                    )
                )
            ):
                raise ValueError("Untrusted, stale or reordered observation")
            self._latest[key] = e
            return e

    def _valid(self, e: Evidence, now: int) -> bool:
        o = e.observation
        return (
            (self.run_id is None or self.run_id == o.run_id)
            and o.world == self.world
            and o.domain == CLOCK_DOMAIN
            and e.grant > 0
            and self._grant(o) == e.grant
            and o.sampled_ns <= e.received_ns <= now < o.sampled_ns + o.ttl_ns - o.clock_error_ns
        )

    def is_current(self, e: Evidence) -> bool:
        with self._lock:
            o = e.observation
            return self._latest.get((o.observer, o.sensor, o.subject)) == e and self._valid(
                e, self.now()
            )

    def relations(self, subject: str, kind: Relation) -> dict[str, list[Evidence]]:
        with self._lock:
            now = self.now()
            result: dict[str, list[Evidence]] = {}
            negatives = set()
            for e in self._latest.values():
                o = e.observation
                if o.subject != subject or not self._valid(e, now):
                    continue
                if kind == "observed_by":
                    result.setdefault(o.observer, []).append(e)
                elif o.relation and o.relation[0] == kind:
                    _, target, present = o.relation
                    if present:
                        result.setdefault(target, []).append(e)
                    else:
                        negatives.add(target)
            if negatives.intersection(result):
                raise ValueError("Conflicting relation evidence")
            return result

    def compare(self, own: Evidence, peer: Evidence, anchor: Anchor, *, skew_ns: int) -> XYZ:
        with self._lock:
            now = self.now()
            for e in (own, peer):
                o = e.observation
                if self._latest.get((o.observer, o.sensor, o.subject)) != e or not self._valid(
                    e, now
                ):
                    raise ValueError("Expired evidence")
            a, b = own.observation, peer.observation
            if (
                a.observer != self.consumer
                or b.observer == self.consumer
                or a.run_id != b.run_id
                or a.task_id != b.task_id
                or a.subject != b.subject
                or a.body_seq != b.body_seq
                or a.tick != b.tick
                or abs(a.sampled_ns - b.sampled_ns) + a.clock_error_ns + b.clock_error_ns > skew_ns
            ):
                raise ValueError("Mismatched body snapshots")
            p = anchor.resolve(b, a.frame, now)
            if a.error_m is None or b.error_m is None:
                raise ValueError("Unknown uncertainty")
            if dist(p, a.point) > a.error_m + b.error_m + anchor.error_m:
                raise ValueError("Conflicting observations")
            return p[0] - a.point[0], p[1] - a.point[1], p[2] - a.point[2]


class ObjectRelations:
    """Bind local detections to task objects using host-provided candidate sets.

    A newer ambiguous observation supersedes the prior association. Only explicit
    negative evidence can establish absence. Leases never count as observations.
    """

    def __init__(self, store: EvidenceStore, task_id: str):
        if not store.run_id or not task_id:
            raise ValueError("Object association requires a run and task")
        self.store = store
        self.task_id = task_id
        self._bindings: dict[tuple[str, str, str], tuple[Evidence, frozenset[str]]] = {}
        self._lock = RLock()

    def observe(self, o: Observation, *, sender: str, candidates: frozenset[str]) -> Evidence:
        if (
            not o.observation_id
            or o.task_id != self.task_id
            or not o.relation
            or not isinstance(candidates, frozenset)
            or any(not isinstance(c, str) or not c.strip() for c in candidates)
        ):
            raise ValueError("Missing observation identity or invalid candidates")
        with self._lock:
            e = self.store.receive(o, sender=sender)
            self._bindings[o.observer, o.sensor, o.subject] = (e, candidates)
            return e

    def status(self, object_id: str, kind: Relation, target: str) -> bool | None:
        with self._lock:
            values = set()
            for e, candidates in self._bindings.values():
                o = e.observation
                if (
                    object_id not in candidates
                    or not o.relation
                    or o.relation[:2] != (kind, target)
                ):
                    continue
                if not self.store.is_current(e):
                    continue
                if len(candidates) != 1:
                    return None
                values.add(o.relation[2])
            if len(values) > 1:
                raise ValueError("Conflicting object evidence")
            return next(iter(values), None)
