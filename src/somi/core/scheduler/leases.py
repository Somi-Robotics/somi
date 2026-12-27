"""Atomic local reservations. Lost ownership quarantines physical resources."""

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from threading import RLock
from time import monotonic_ns
from typing import Literal

from somi.core.errors import GuardRejectionError

Mode = Literal["shared", "exclusive"]


class Leases:
    def __init__(self, now: Callable[[], int] = monotonic_ns):
        self._now = now
        self._lock = RLock()
        self._held: dict[str, tuple[dict[str, Mode], int]] = {}
        self._blocked: set[str] = set()
        self._inspecting: set[str] = set()

    def _expire(self) -> None:
        for owner, (items, end) in list(self._held.items()):
            if self._now() >= end:
                self._blocked.update(items)
                del self._held[owner]

    def idle(self) -> bool:
        with self._lock:
            self._expire()
            return not (self._held or self._blocked or self._inspecting)

    def acquire(self, owner: str, items: Mapping[str, Mode], ttl_ns: int) -> None:
        needs = dict(sorted(items.items()))
        if (
            not owner
            or not needs
            or type(ttl_ns) is not int
            or ttl_ns <= 0
            or any(not k or v not in ("shared", "exclusive") for k, v in needs.items())
        ):
            raise ValueError("Invalid reservation")
        with self._lock:
            self._expire()
            if owner in self._held:
                raise ValueError("Use renew for active reservations")
            for k, v in needs.items():
                if k in self._blocked or any(
                    k in other and "exclusive" in (v, other[k]) for other, _ in self._held.values()
                ):
                    raise GuardRejectionError("Resource unavailable", rule="lease.busy", resource=k)
            self._held[owner] = needs, self._now() + ttl_ns

    def admit_write(self, key: str, owner: str) -> None:
        """Unreserved bodies keep single-robot behavior. Quarantine always denies autonomy."""
        with self._lock:
            self._expire()
            if key in self._blocked or any(
                key in items and (holder != owner or items[key] != "exclusive")
                for holder, (items, _) in self._held.items()
            ):
                raise GuardRejectionError("Body reserved or unconfirmed", rule="lease.busy")

    def check(self, owner: str) -> None:
        with self._lock:
            self._expire()
            if owner not in self._held or self._blocked.intersection(self._held[owner][0]):
                raise GuardRejectionError("Lease lost", rule="lease.expired")

    def renew(self, owner: str, ttl_ns: int) -> None:
        if type(ttl_ns) is not int or ttl_ns <= 0:
            raise ValueError("Invalid duration")
        with self._lock:
            self.check(owner)
            self._held[owner] = self._held[owner][0], self._now() + ttl_ns

    def confirm_clear(self, key: str, inspect: Callable[[], bool]) -> None:
        with self._lock:
            self._expire()
            if (
                key not in self._blocked
                or key in self._inspecting
                or any(key in items for items, _ in self._held.values())
            ):
                raise ValueError("Resource not ready for inspection")
            self._inspecting.add(key)
        # Keep admission closed but allow the inspector to query a driver on another thread.
        try:
            if inspect() is not True:
                raise ValueError("Physical clearance not confirmed")
            with self._lock:
                self._blocked.remove(key)
        finally:
            with self._lock:
                self._inspecting.remove(key)

    def release(self, owner: str, *, uncertain: bool = False) -> None:
        with self._lock:
            self._expire()
            if owner in self._held:
                items, _ = self._held.pop(owner)
                if uncertain:
                    self._blocked.update(items)

    @contextmanager
    def reserve(self, owner: str, items: Mapping[str, Mode], ttl_ns: int) -> Iterator[None]:
        self.acquire(owner, items, ttl_ns)
        try:
            yield
            self.check(owner)
        except BaseException:
            self.release(owner, uncertain=True)
            raise
        else:
            self.release(owner)
