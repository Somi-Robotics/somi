"""Process-local clock domain. Never compare monotonic times across incarnations."""

from uuid import uuid4

CLOCK_DOMAIN = uuid4().hex
