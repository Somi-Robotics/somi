"""Bounded fan-out. Readers pull snapshots; control never calls subscriber code."""

from __future__ import annotations

from collections import deque
from threading import Condition, Lock
from time import monotonic_ns

from somi.contracts.event import RuntimeEvent
from somi.core.events.timeline import CLOCK_DOMAIN


class EventStream:
    def __init__(self, capacity: int = 512):
        if capacity < 1:
            raise ValueError("Positive capacity required")
        self._buffer: deque[RuntimeEvent] = deque(maxlen=capacity)
        self._seq = 0
        self._lock = Lock()
        self._changed = Condition(self._lock)

    def emit(
        self,
        name: str,
        *,
        robot_id: str | None,
        world_id: str | None,
        task_id: str | None,
        run_id: str | None,
        action_id: str | None = None,
        tool: str | None = None,
    ) -> None:
        with self._lock:
            self._seq += 1
            self._buffer.append(
                RuntimeEvent(
                    name,
                    self._seq,
                    CLOCK_DOMAIN,
                    monotonic_ns(),
                    robot_id,
                    world_id,
                    task_id,
                    run_id,
                    action_id,
                    tool,
                )
            )
            self._changed.notify_all()

    def subscribe(self, *names: str, replay: bool = False) -> Subscription:
        with self._lock:
            return Subscription(self, frozenset(names), 0 if replay else self._seq)


class Subscription:
    """Single reader. dropped counts events evicted before filtering."""

    def __init__(self, stream: EventStream, names: frozenset[str], cursor: int):
        self._stream = stream
        self._names = names
        self._cursor = cursor
        self.dropped = 0
        self._closed = False

    def close(self) -> None:
        with self._stream._changed:
            self._closed = True
            self._stream._changed.notify_all()

    def wait(self, timeout: float | None = None) -> bool:
        """Wake on any new stream activity or close. Filter on poll."""
        with self._stream._changed:
            self._stream._changed.wait_for(
                lambda: self._closed or self._stream._seq > self._cursor, timeout
            )
            return not self._closed and self._stream._seq > self._cursor

    def poll(self) -> list[RuntimeEvent]:
        with self._stream._lock:
            if self._closed:
                return []
            snapshot = tuple(self._stream._buffer)
        if not snapshot:
            return []
        self.dropped += max(0, snapshot[0].sequence - self._cursor - 1)
        start = self._cursor
        self._cursor = snapshot[-1].sequence
        return [
            e for e in snapshot if e.sequence > start and (not self._names or e.name in self._names)
        ]
