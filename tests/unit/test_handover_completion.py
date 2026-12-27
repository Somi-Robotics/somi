import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from somi.contracts.brain import BrainConfig
from somi.plugins.brains.openai_brain import OpenAIBrain
from somi.plugins.demos.completion import confirmation_trace, report_reason


def call(arm, name, result, **args):
    return dict(tool=f"arm_{arm}__{name}", args=args, payload=dict(ok=True, result=result))


def trace():
    def grip(arm, state):
        return call(
            arm,
            "set_gripper",
            dict(
                sustained_contact=True,
                grasp_state=dict(object_id="red_cube" if state == "close" else None),
            ),
            state=state,
        )

    def body(arm, obj):
        return call(
            arm,
            "get_body_state",
            dict(gripper=dict(holding_object=obj), motion=dict(estopped=False)),
        )

    return [
        grip("left", "close"),
        grip("right", "close"),
        body("right", "red_cube"),
        grip("left", "open"),
        grip("right", "open"),
        call(
            "right",
            "move_to_pose",
            dict(reached_pos_m=[0.2, 0.2, 0.21], estopped=False, grasp_state=dict(object_id=None)),
        ),
        body("left", None),
        body("right", None),
        call(
            "right",
            "detect_objects_vision",
            dict(
                objects=dict(
                    red_cube=dict(
                        axis_size_m=[0.151, 0.054],
                        axis_center_m=[0.2, 0.2],
                        top_z_m=0.0615,
                        yaw_rad=-0.005,
                    ),
                    tray=dict(pos_m=[0.2, 0.2, 0.01], top_z_m=0.01, yaw_rad=-0.069),
                )
            ),
            camera="top_cam",
        ),
    ]


def test_only_after_release_retreat_and_fresh_evidence():
    calls = trace()
    for i in range(6):
        assert report_reason(calls[:i], True) is None
    assert report_reason(calls[:6], True) == "budget"
    assert report_reason(calls[:-1]) is None
    assert report_reason(calls) == "observations"
    assert report_reason([*calls, calls[5]]) is None
    assert confirmation_trace(calls) == dict(close=2, confirmation=3, release=4, confirmed=True)
    assert confirmation_trace(calls[:2] + calls[3:])["confirmed"] is False
    assert confirmation_trace(calls[:3])["confirmed"] is None
    calls[1]["payload"]["result"]["sustained_contact"] = False
    assert report_reason(calls, True) is None


@pytest.mark.parametrize(
    "change",
    [
        dict(top_z_m=0.12),
        dict(yaw_rad=0.5),
        dict(axis_center_m=[0.3, 0.2]),
        dict(axis_size_m=[0.07, 0.05]),
    ],
)
def test_bad_pose_not_early_stop(change):
    calls = trace()
    calls[-1]["payload"]["result"]["objects"]["red_cube"].update(change)
    assert report_reason(calls) is None


@pytest.mark.parametrize("count,limit,reason", [(9, 4, "observations"), (6, 2, "budget")])
@pytest.mark.parametrize("unexpected", [True, False])
def test_final_response_cannot_dispatch(unexpected, count, limit, reason):
    calls = trace()[:count]
    ctl = MagicMock()
    ctl.dispatch.side_effect = [c["payload"]["result"] for c in calls]
    client = MagicMock()
    create = client.chat.completions.create

    def reply(batch):
        tools = [
            SimpleNamespace(
                id=str(i), function=SimpleNamespace(name=c["tool"], arguments=json.dumps(c["args"]))
            )
            for i, c in enumerate(batch)
        ]
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content="" if tools else '{"goal":null}', tool_calls=tools
                    )
                )
            ]
        )

    create.side_effect = [reply(calls), reply(calls[:1] if unexpected else [])]
    registry = MagicMock()
    registry.to_openai_tools.return_value = [{"type": "function"}]
    brain = OpenAIBrain(
        BrainConfig(api_key="test", max_turns=limit, report_policy=report_reason),
        registry,
        ctl,
        embodiment_id="dual",
        client=client,
    )
    events = []
    result = brain.run("test", on_event=lambda kind, data: events.append((kind, data)))
    assert ("finalize", dict(turn=2, reason=reason)) in events
    assert result.completed is not unexpected
    assert ctl.dispatch.call_count == len(calls)
    assert create.call_count == 2 and "tools" not in create.call_args.kwargs


def test_paired_evidence_distinguishes_behavior_and_goal():
    from somi.plugins.demos.benchmark import summary

    def row(seed, group, **updates):
        reviewed = group == "reviewed"
        return (
            dict(
                seed=seed,
                group=group,
                layout={"x": 0},
                termination="reply",
                physical_pass=True,
                passed=True,
                failed=[],
                checks={"on_tray": True},
                xy_mm=3,
                turns=3,
                tokens=None,
                elapsed_s=1,
                yaw_deg=0,
                experience_queries=1,
                retrieved_before_close=[{"revision": 1}] if reviewed else [],
                handover_confirmation={"confirmed": reviewed},
            )
            | updates
        )

    stats = summary(
        [
            row(1, "blank", physical_pass=False, passed=False),
            row(1, "reviewed"),
            row(2, "blank", termination="error"),
            row(2, "reviewed"),
            row(3, "blank", physical_pass=None),
            row(3, "reviewed"),
            row(4, "blank"),
            row(4, "reviewed", layout={"x": 1}),
            row(5, "blank"),
            row(5, "reviewed", retrieved_before_close=[]),
            row(6, "blank"),
        ]
    )
    pairs = stats["paired"]
    assert pairs["count"] == 2 and pairs["excluded"] == 4
    assert pairs["new_confirmation_after_retrieval"] == [1]
    assert pairs["physical_improved"] == 1 and pairs["regressed"] == 0
