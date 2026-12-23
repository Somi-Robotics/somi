from __future__ import annotations

from collections.abc import Iterator

import pytest

from somi import i18n


@pytest.fixture(autouse=True)
def _reset_lang() -> Iterator[None]:
    i18n.set_lang("en")
    yield
    i18n.set_lang("en")
