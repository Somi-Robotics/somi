import sys
from unittest.mock import Mock, patch

import pytest

from somi.contracts.brain import BrainConfig, BrainContext
from somi.core.errors import ConfigError, GuardRejectionError
from somi.core.runtime.assembly import SomiRuntime
from somi.plugins.brains.factory import build_brain, resolve_brain_config
from somi.plugins.brains.openai_brain import OpenAIBrain


def test_modes_and_absent_sdk(monkeypatch):
    monkeypatch.setitem(sys.modules, "openai", None)
    with patch.object(BrainConfig, "from_env", return_value=BrainConfig("dummy")) as read:
        assert resolve_brain_config("disabled", None, 5) is None
        read.assert_not_called()
        assert resolve_brain_config("auto", None, 5) is None
        config = resolve_brain_config("required", None, 5)
        assert config.max_turns == 5
        with pytest.raises(ConfigError, match="openai"):
            build_brain(BrainContext(Mock(), Mock(), "fake", config))
    with patch.object(BrainConfig, "from_env", side_effect=ConfigError("missing")):
        assert resolve_brain_config("auto", None, 5) is None
        with pytest.raises(ConfigError, match="missing"):
            resolve_brain_config("required", None, 5)


def test_client_ownership():
    client = Mock()
    ctx = BrainContext(Mock(), Mock(), "test", BrainConfig("dummy"), client=client)
    brain = build_brain(ctx)
    assert isinstance(brain, OpenAIBrain)
    brain.close()
    client.close.assert_not_called()
    with patch("openai.OpenAI", return_value=client):
        owned = build_brain(BrainContext(Mock(), Mock(), "test", BrainConfig("dummy")))
        owned.close()
        owned.close()
    client.close.assert_called_once_with()


@pytest.mark.parametrize("mode", ["disabled", "required"])
def test_injected_brain_and_shutdown(tmp_path, mode):
    brain = Mock()
    factory = Mock(return_value=brain)
    backend = Mock(embodiment_id="sim_arm6dof_v1")
    with patch.object(BrainConfig, "from_env", side_effect=AssertionError):
        rt = SomiRuntime.build(
            space_dir=tmp_path / "vault",
            brain_mode=mode,
            brain_factory=factory,
            backend_override=backend,
        )
    rt.close()
    rt.close()
    if mode == "required":
        assert factory.call_args.args[0].arbiter is rt.arbiter
        brain.close.assert_called_once_with()
    else:
        factory.assert_not_called()
        brain.close.assert_not_called()
    backend.close.assert_called_once_with()
    with pytest.raises(GuardRejectionError):
        rt.arbiter.dispatch("get_body_state", {})
