from __future__ import annotations

import os
import sys
from collections.abc import Iterator

import pytest

from somi import i18n

if sys.platform.startswith("linux"):
    os.environ.setdefault("MUJOCO_GL", "egl")


@pytest.fixture(autouse=True)
def _reset_lang() -> Iterator[None]:
    i18n.set_lang("en")
    yield
    i18n.set_lang("en")
