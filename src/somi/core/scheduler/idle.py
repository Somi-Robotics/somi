"""Cooperative, single-flight idle work. Only the foreground can publish results."""

from __future__ import annotations

from collections.abc import Callable
from threading import Event, Thread
from time import monotonic


class IdleJob:
    def __init__(self, clock: Callable[[], float] = monotonic, *, timeout_s: int = 10) -> None:
        self.clock = clock
        self.timeout_s = timeout_s
        self.state = "off"
        self._since: float | None = None
        self._last = clock()
        self._stop = Event()
        self._worker: Thread | None = None
        self._work: Callable[[Callable[[], bool]], str] | None = None
        self._result: str | None = None
        self._deadline = 0.0

    def cancel(self) -> None:
        self._stop.set()
        self._work = None
        self._since = None
        self.state = "off"

    def arm(self, work: Callable[[Callable[[], bool]], str]) -> None:
        self.cancel()
        self._work = work
        self.state = "waiting"

    def poll(self, *, safe: bool, delay: int) -> str | None:
        """Require successive fresh observations, including before publication."""
        if self._work is None:
            return None
        now = self.clock()
        stale = now - self._last > 2
        self._last = now
        if safe is not True or stale or delay <= 0:
            if self.state == "running" or delay <= 0:
                self.cancel()
            self._since = None
            return None
        if self.state == "running":
            if now >= self._deadline:
                self.cancel()
            elif self._worker and not self._worker.is_alive():
                self._work = None
                self.state = "ready" if self._result else "skipped"
                return self._result
            return None
        if self._since is None:
            self._since = now
        if now - self._since < delay or (self._worker and self._worker.is_alive()):
            return None
        self._stop = stop = Event()
        self._deadline = deadline = now + self.timeout_s
        self.state = "running"
        self._result = None
        work = self._work

        def execute() -> None:
            def cancelled() -> bool:
                return stop.is_set() or self.clock() >= deadline

            try:
                result = work(cancelled)
                if not cancelled():
                    self._result = result
            except Exception:
                # Background failures never propagate into the control session.
                self._result = None

        self._worker = Thread(target=execute, daemon=True, name="somi-idle")
        self._worker.start()
        return None
