"""Rollback partially assembled resources without hiding the startup failure."""

import logging
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager


@contextmanager
def startup() -> Iterator[ExitStack]:
    """On success the caller owns the resources. On failure unwind in reverse order."""
    stack = ExitStack()
    try:
        yield stack
    except BaseException:
        try:
            stack.close()
        except Exception:
            logging.getLogger(__name__).exception("Resource cleanup failed during startup rollback")
        raise
