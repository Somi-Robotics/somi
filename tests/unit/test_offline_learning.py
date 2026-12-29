import json

import pytest

from somi.core.errors import ConfigError, PluginError
from somi.core.extensions.catalog import PluginCatalog
from somi.core.extensions.services import set_enabled


@pytest.fixture
def catalog(monkeypatch, tmp_path):
    monkeypatch.setenv("SOMI_HOME", str(tmp_path / "home"))
    return PluginCatalog.discover()


def records():
    return {
        "alpha": 1,
        "gamma": 0.9,
        "transitions": [
            {"state": "start", "action": "inspect", "reward": -1, "next_state": "seen"},
            {"state": "start", "action": "stop", "reward": 0, "next_state": None},
            {"state": "seen", "action": "finish", "reward": 4, "next_state": None},
        ],
    }


def test_planning_updates_same_table(catalog, tmp_path):
    with catalog.open_service("rl", tmp_path) as learner:
        trained = learner.call("train", records())
    assert trained["real_updates"] == 3
    assert trained["policy"]["start"] == "stop"
    with catalog.open_service("dream", tmp_path) as planner:
        request = dict(records(), q=trained["q"], steps=64, horizon=2, seed=42)
        planned = planner.call("plan", request)
        assert planned == planner.call("plan", request)
    assert planned["q"]["start"]["inspect"] == pytest.approx(2.6)
    assert trained["q"]["start"]["inspect"] == -1
    assert planned["policy"]["start"] == "inspect"
    assert not planned["activated"] and planned["status"] == "unverified"
    assert planned["virtual_updates"] == 64 and planned["real_updates"] == 0
    with pytest.raises(PluginError):
        planner.call("plan", request)
    audit = (tmp_path / "audit/services.jsonl").read_text()
    assert "inspect" not in audit
    assert [json.loads(line)["actor"] for line in audit.splitlines()] == ["rl", "dream", "dream"]


@pytest.mark.parametrize(
    "patch",
    [
        dict(steps=4097),
        dict(horizon=0),
        dict(seed=-1),
        dict(steps=True),
        dict(gamma=1),
        dict(transitions=[]),
        dict(execute=True),
        dict(q={"fake": {"a": float("nan")}}),
    ],
)
def test_invalid_offline_requests(catalog, tmp_path, patch):
    with catalog.open_service("dream", tmp_path) as planner, pytest.raises(ConfigError):
        planner.call("plan", records() | patch)


def test_offline_service_permissions(catalog, tmp_path):
    with catalog.open_service("dream", tmp_path) as planner:
        with pytest.raises(PluginError):
            planner.call("move_to_pose", {})
        set_enabled(catalog, "dream", False)
        with pytest.raises(ConfigError):
            planner.call("plan", records())
    with catalog.open_service("rl", tmp_path) as learner:
        assert learner.call("train", records())["virtual_updates"] == 0
    with catalog.open_service("sleep", tmp_path) as other, pytest.raises(PluginError):
        other.call("sleep", {})


def test_demo_registration_and_terminal_failures(catalog, tmp_path):
    demo = catalog.get_demo("relay_learning")
    assert demo.spec.robots == 4 and not demo.spec.supports_llm
    with catalog.open_service("dream", tmp_path) as planner:
        request = dict(
            steps=7,
            horizon=4,
            alpha=1.0,
            transitions=[dict(state="seen", action="attempt", reward=-1.0, next_state=None)],
        )
        result = planner.call("plan", request)
        assert result["rollouts"] == 7 and result["q"]["seen"]["attempt"] == -1
        request["transitions"][0]["next_state"] = "unseen"
        with pytest.raises(ConfigError):
            planner.call("plan", request)
