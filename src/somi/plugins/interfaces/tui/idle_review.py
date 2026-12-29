"""Bridge a single TUI session to the optional local review plugin."""

from __future__ import annotations

from contextlib import ExitStack
from pathlib import Path
from threading import Event
from typing import Any

from somi.cli.context import get_catalog
from somi.core.errors import SomiError
from somi.core.identity import RunIds
from somi.core.runtime.session import SomiSession
from somi.core.scheduler.idle import IdleJob
from somi.core.workspace.files import atomic_write


class IdleReview:
    def __init__(self, session: SomiSession):
        self.session = session
        self._lifetime = ExitStack()
        self._service: Any = None
        self.job = IdleJob()
        self._source: tuple[Path, int, tuple[int, int]] | None = None
        self._token: Event | None = None
        self._ids: RunIds | None = None
        self._limit = 0

    def _notify(self, name: str) -> None:
        if self._ids is not None:
            self.session.current.arbiter.events.emit(name, **self._ids.model_dump())

    def cancel(self) -> None:
        if self.job.state in ("running", "waiting"):
            self._notify("sleep.interrupted")
        self._ids = None
        self.job.cancel()
        self._source = None

    def close(self) -> None:
        self.cancel()
        self._lifetime.close()
        self._service = None

    def begin(self, token: Event) -> None:
        self.cancel()
        if self.session.router or len(self.session.members) != 1:
            return
        try:
            catalog = get_catalog()
            spec = catalog.get_plugin("sleep").manifest.service
            if not spec or not spec.idle_timeout_s or not spec.max_input_bytes:
                return
            self.job.timeout_s = min(10, spec.idle_timeout_s)
            self._limit = min(16 * 1024 * 1024, spec.max_input_bytes)
            if self._service is None:
                self._service = self._lifetime.enter_context(
                    catalog.open_service("sleep", self.session.current.space_dir)
                ).provider
            if self._service.idle_delay():
                path = self.session.current.arbiter.audit_path
                if path and not path.is_symlink():
                    self._source = (
                        path,
                        path.stat().st_size if path.exists() else 0,
                        self._service.generation(),
                    )
                    self._token = token
        except (OSError, SomiError):
            self.cancel()

    def finish(self, ids: RunIds) -> None:
        if not self._source:
            return
        path, start, _ = self._source
        try:
            end = path.stat().st_size
        except (OSError, SomiError):
            self.cancel()
            return
        if 0 < end - start <= self._limit:
            self._ids = ids
            self.job.arm(
                lambda cancelled: self._service.review_slice(
                    path, start, end, (ids.task_id, ids.run_id), cancelled
                )
            )

    def poll(self, busy: bool) -> None:
        if not self._source or self.job.state not in ("waiting", "running"):
            return
        try:
            session = self.session
            member = session.current
            delay = self._service.idle_delay()
            if (
                not delay
                or self._token is None
                or self._token.is_set()
                or session.human_active
                or session.paused
                or self._service.generation() != self._source[2]
            ):
                self.cancel()
                return
            probe = getattr(member.backend, "idle_for_review", None)
            safe = bool(not busy and member.arbiter.idle() and probe and probe() is True)
            before = self.job.state
            result = self.job.poll(safe=safe, delay=delay)
            if before != self.job.state:
                if self.job.state == "running":
                    self._notify("sleep.started")
                elif self.job.state in ("off", "skipped"):
                    self._notify("sleep.interrupted")
            if (
                result
                and self._service.enabled()
                and self._service.generation() == self._source[2]
                and not self._token.is_set()
            ):
                atomic_write(self._service.latest(), result)
                self._notify("sleep.completed")
        except Exception:
            self.cancel()
