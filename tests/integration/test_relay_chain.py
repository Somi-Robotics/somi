"""Exercise the public demo registration and optional large-asset test."""

import os

import pytest

from somi.core.extensions.catalog import PluginCatalog
from somi.core.resources import RELAY_DIR


def test_relay_offline_registration():
    demo = PluginCatalog.discover().get_demo("relay")
    assert demo.spec.robots == 4
    assert not demo.spec.supports_llm
    for name in ("assembly.py", "delivery.py", "guidance.py"):
        assert (RELAY_DIR / name).is_file()


@pytest.mark.skipif(os.getenv("SOMI_TEST_RELAY") != "1", reason="Needs G1, VX300S and offscreen GL")
def test_relay_chain(tmp_path):
    demo = PluginCatalog.discover().get_demo("relay")
    assert demo.run(gui=False, space=tmp_path / "relay") == 0
