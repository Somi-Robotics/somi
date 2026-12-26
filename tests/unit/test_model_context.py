import json
from types import SimpleNamespace

from somi.plugins.brains.context import ObservationHistory, encode, provider_usage


def test_observation_windows_are_independent():
    history = ObservationHistory()
    messages = []

    def observe(turn, arm="left", camera="top", **extra):
        payload = {
            "ok": True,
            "result": {"camera": camera, "objects": {"杯子": {"bbox": list(range(40))}}, **extra},
        }
        msg = dict(role="tool", tool_call_id=str(len(messages)), content=encode(payload))
        messages.append(msg)
        history.track(messages, turn, arm + "__detect_objects_vision", payload)
        return msg

    old = observe(1)
    observe(1)
    observe(1, "right")
    observe(1, camera="side")
    observe(1, execution_feedback={})
    observe(2)
    assert messages[0] is old
    observe(3)
    for i, msg in enumerate(messages):
        assert msg["tool_call_id"] == str(i)
        assert ("historical_summary" in json.loads(msg["content"])) == (i < 2)
    assert "bbox" in old["content"]


def test_body_history_preserves_failures_and_stops():
    messages = []
    history = ObservationHistory()
    for turn in range(5):
        payload = {
            "ok": turn != 0,
            "result": {
                "motion": {"estopped": turn == 1},
                "gripper": {"holding_object": "cube", "collision_bounds_pinch": list(range(50))},
            },
        }
        messages.append({"content": encode(payload)})
        history.track(messages, turn, "get_body_state", payload)
    assert ["collision_bounds_pinch" in m["content"] for m in messages] == [
        True,
        True,
        False,
        True,
        True,
    ]
    assert "cube" in messages[2]["content"]


def test_cache_usage_only_reports_known_counts():
    assert provider_usage(None) == {}
    usage = SimpleNamespace(prompt_tokens_details=SimpleNamespace(cached_tokens=24))
    assert provider_usage(SimpleNamespace(usage=usage)) == {"prompt_cache_hit_tokens": 24}
    usage.prompt_cache_hit_tokens = 0
    assert provider_usage(SimpleNamespace(usage=usage)) == {"prompt_cache_hit_tokens": 0}
