"""Integration tests for the Somi Relay-aligned ViperX 300S backend and upgraded demos."""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from somi.contracts.brain import BrainConfig
from somi.core.audit import AuditLogger
from somi.core.errors import GuardRejectionError
from somi.core.runtime.assembly import SomiRuntime
from somi.plugins.brains.openai_brain import OpenAIBrain
from somi.plugins.drivers.mujoco_vx300s.model import VX300S_VENDOR_XML
from somi.safety.guard import AxisLimit, ForbiddenZone

ROOT = Path(__file__).resolve().parents[2]
PICK_PLACE_DEMO = ROOT / "examples" / "pick_place_demo.py"


def _load_demo_module():
    spec = importlib.util.spec_from_file_location("pick_place_demo", PICK_PLACE_DEMO)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_pick_place_demo_cartesian_uses_arbiter_and_audits(tmp_path: Path) -> None:
    demo = _load_demo_module()
    audit_path = tmp_path / "cart.jsonl"
    final_scene = demo.run_demo(body="cartesian", gui=False, audit_path=audit_path)
    cube = final_scene["red_cube"]["pos_m"]
    tray = final_scene["tray"]["pos_m"]
    assert math.hypot(cube[0] - tray[0], cube[1] - tray[1]) < 0.05

    events = AuditLogger(audit_path).read_all()
    assert any(e.event_type == "guard_reject" for e in events)
    assert any(e.event_type == "tool_call" and e.action_id is not None for e in events)


@pytest.mark.skipif(
    not VX300S_VENDOR_XML.exists(),
    reason="Menagerie vx300s vendor assets not fetched locally",
)
def test_vx300s_yaw_wrist_cam_and_guard_preflight(
    tmp_path: Path, require_offscreen_gl: None
) -> None:
    rt = SomiRuntime.build(
        space_dir=tmp_path / "space",
        body="vx300s",
        vision=True,
        include_task_hints=False,
        require_brain=False,
    )
    try:
        assert rt.backend.embodiment_id == "sim_vx300s_v1"

        # Verify pure-vision cameras: top_cam, side_cam, and first-person wrist_cam
        top = rt.arbiter.dispatch("detect_objects_vision", {"camera": "top_cam"})["objects"]
        side = rt.arbiter.dispatch("detect_objects_vision", {"camera": "side_cam"})["objects"]
        assert {"red_cube", "blue_cube", "yellow_cup", "tray"}.issubset(top.keys())
        assert "red_cube" in side

        # Move above red_cube with yaw_rad=0.0, verify wrist_cam & orientation
        ok_yaw0 = rt.arbiter.dispatch(
            "move_to_pose", {"x": 0.25, "y": 0.20, "z": 0.16, "yaw_rad": 0.0, "speed_scale": 0.5}
        )
        assert math.dist(ok_yaw0["reached_pos_m"], [0.25, 0.20, 0.16]) < 0.03
        assert abs(math.sin(ok_yaw0["gripper_yaw_rad"])) < 0.15

        wrist = rt.arbiter.dispatch("detect_objects_vision", {"camera": "wrist_cam"})["objects"]
        assert "red_cube" in wrist

        # Rotate gripper by +90 deg (yaw_rad=pi/2) and confirm finger axis rotates cleanly
        ok_yaw90 = rt.arbiter.dispatch(
            "move_to_pose",
            {"x": 0.25, "y": 0.20, "z": 0.16, "yaw_rad": math.pi / 2, "speed_scale": 0.5},
        )
        assert abs(math.cos(ok_yaw90["gripper_yaw_rad"])) < 0.15

        # Explicit null optional yaw_rad must normalize cleanly
        reach_null = rt.arbiter.dispatch(
            "check_reachability", {"x": 0.20, "y": 0.20, "z": 0.18, "yaw_rad": None}
        )
        assert reach_null["reachable"] is True
        assert reach_null["failure_kind"] is None

        # Experiment E regression: position reachable, yaw=0 orientation unreachable
        ori_bad = rt.arbiter.dispatch(
            "check_reachability", {"x": -0.05, "y": 0.25, "z": 0.14, "yaw_rad": 0.0}
        )
        assert ori_bad["reachable"] is False
        assert ori_bad["failure_kind"] == "orientation_unreachable"
        assert ori_bad["orientation_error_rad"] > 0.02
        assert "yaw" in ori_bad["reason"]

        ori_ok = rt.arbiter.dispatch(
            "check_reachability", {"x": -0.05, "y": 0.25, "z": 0.14, "yaw_rad": math.pi / 2}
        )
        assert ori_ok["reachable"] is True
        assert ori_ok["failure_kind"] is None

        # Unreachable pose returns position_unreachable cleanly without throwing
        far = rt.arbiter.dispatch("check_reachability", {"x": 0.55, "y": 0.55, "z": 0.55})
        assert far["reachable"] is False
        assert far["failure_kind"] == "position_unreachable"
        assert far["estimated_error_m"] > 0.1

        # Experiment G regression: closing fingers against static table must NOT report 'world'
        rt.arbiter.dispatch(
            "move_to_pose", {"x": 0.0, "y": 0.10, "z": 0.12, "yaw_rad": 0.0, "speed_scale": 0.4}
        )
        rt.arbiter.dispatch(
            "move_to_pose", {"x": 0.0, "y": 0.10, "z": 0.03, "yaw_rad": 0.0, "speed_scale": 0.3}
        )
        rt.arbiter.dispatch("set_gripper", {"state": "close", "force_limit": 20.0})
        empty_state = rt.arbiter.dispatch("get_body_state", {})
        assert empty_state["gripper"]["holding_object"] is None
        rt.arbiter.dispatch("set_gripper", {"state": "open", "force_limit": 20.0})

        # Swept-link forbidden zone around elevated upper_forearm_link blocks move
        elbow_pos = rt.backend._body_pos("upper_forearm_link")  # type: ignore[attr-defined]
        zone = ForbiddenZone(
            name="overhead_pipe",
            x=AxisLimit(min=elbow_pos[0] - 0.05, max=elbow_pos[0] + 0.05),
            y=AxisLimit(min=elbow_pos[1] - 0.05, max=elbow_pos[1] + 0.05),
            z=AxisLimit(min=elbow_pos[2] - 0.05, max=elbow_pos[2] + 0.05),
        )
        rt.guard._charter = rt.charter.model_copy(update={"forbidden_zones": [zone]})
        with pytest.raises(GuardRejectionError, match="overhead_pipe"):
            rt.arbiter.dispatch("move_to_pose", {"x": 0.20, "y": 0.20, "z": 0.18})

        # Verify BodyProfile summary in prompt mentions orientation_control and wrist_cam
        brain = OpenAIBrain(
            config=BrainConfig(api_key="test"),
            registry=rt.registry,
            arbiter=rt.arbiter,
            embodiment_id=rt.backend.embodiment_id,
            body_profile=rt.body_profile,
            charter=rt.charter,
            include_task_hints=False,
            client=SimpleNamespace(),
        )
        prompt = brain.build_system_prompt()
        assert "wrist_cam" in prompt
        assert "sim_vx300s_v1" in prompt
        assert "Task hint — for pick-and-place" not in prompt
    finally:
        rt.close()


@pytest.mark.skipif(
    not VX300S_VENDOR_XML.exists(),
    reason="Menagerie vx300s vendor assets not fetched locally",
)
def test_pick_place_demo_vx300s_end_to_end(tmp_path: Path) -> None:
    demo = _load_demo_module()
    audit_path = tmp_path / "vx300s.jsonl"
    final_scene = demo.run_demo(body="vx300s", gui=False, audit_path=audit_path)
    cube = final_scene["red_cube"]["pos_m"]
    tray = final_scene["tray"]["pos_m"]
    assert math.hypot(cube[0] - tray[0], cube[1] - tray[1]) < 0.05

    events = AuditLogger(audit_path).read_all()
    assert any(e.event_type == "guard_reject" for e in events)
    assert any(e.embodiment_id == "sim_vx300s_v1" and e.event_type == "tool_call" for e in events)


@pytest.mark.parametrize("missing_xml", [True, False])
def test_vx300s_missing_assets_give_download_command(tmp_path, missing_xml):
    from somi.core.errors import ConfigError
    from somi.plugins.drivers.mujoco_vx300s.model import _build_vx300s_tabletop_xml

    xml = tmp_path / "vx300s.xml"
    if not missing_xml:
        xml.write_text('<mujoco><asset><mesh file="missing.stl"/></asset></mujoco>')
    with pytest.raises(ConfigError, match=r"somi asset fetch vx300s"):
        _build_vx300s_tabletop_xml(xml)


@pytest.mark.parametrize("failure", ["exception", "turn_limit", "reply"])
def test_llm_gui_exit_status(monkeypatch, failure, capsys):
    from contextlib import nullcontext
    from unittest.mock import Mock

    monkeypatch.setattr(
        "somi.plugins.simulators.mujoco.viewer_support.maybe_reexec_under_mjpython", Mock()
    )
    spec = importlib.util.spec_from_file_location("llm_demo", ROOT / "examples/llm_pick_place.py")
    assert spec and spec.loader
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    rt = Mock()
    rt.body_profile.sensors = []
    rt.identity.run.return_value = nullcontext(SimpleNamespace(task_id="task", run_id="run"))
    rt.arbiter.task_context.return_value = nullcontext()
    rt.brain.run.return_value = SimpleNamespace(completed=failure == "reply", turns=1, reply="test")
    monkeypatch.setattr(demo.SomiRuntime, "build", Mock(return_value=rt))
    monkeypatch.setattr("sys.argv", ["llm_pick_place.py", "--gui"])
    monkeypatch.setattr(demo, "time", Mock())
    # Keep the test runner alive even if a hard exit is reintroduced.
    monkeypatch.setattr("os._exit", lambda code: pytest.fail(f"hard exit {code}"))
    if failure == "exception":
        rt.brain.run.side_effect = RuntimeError("model unavailable")
        with pytest.raises(RuntimeError, match="model unavailable"):
            demo.main()
    elif failure == "turn_limit":
        with pytest.raises(SystemExit) as exc:
            demo.main()
        assert exc.value.code == 1
    else:
        demo.main()
        assert "outcome unverified" in capsys.readouterr().out
    rt.close.assert_called_once_with()


@pytest.mark.skipif(not VX300S_VENDOR_XML.exists(), reason="Requires VX300S assets")
def test_snapshot_tool_axis_vs_base_axis(tmp_path):
    from contextlib import closing

    from somi.contracts.evaluation import Evaluation
    from somi.contracts.skill import MotionSkill
    from somi.core.errors import PluginError

    with closing(
        SomiRuntime.build(space_dir=tmp_path / "v", body="vx300s", brain_mode="disabled")
    ) as rt:
        for axes in ("tool_link", "base_link"):
            rt.arbiter.dispatch("move_to_pose", dict(x=0.16, y=0.18, z=0.21, yaw_rad=math.pi / 2))
            start = rt.backend.state()["ee_pos_m"]
            skill = MotionSkill(
                name=axes,
                revision=1,
                embodiment=rt.backend.embodiment_id,
                payload="empty",
                calibration="sim",
                axes=axes,
                max_distance_m=0.05,
                step_m=0.03,
                tolerance_m=0.004,
                free_space_corrections=4,
                timeout_s=5,
                uncertainty_m=0.001,
                requires_grasp=False,
            )
            rt.skills.propose(skill, "demo")
            rt.skills.verify(
                axes, 1, reviewer="test", validate=lambda s: (s.name, Evaluation("passed"))
            )
            rt.skills.activate(axes, 1)
            ids = rt.identity.new_run()
            end = rt.controller.move(
                axes, (0.03, 0, 0), ids=ids, payload="empty", calibration="sim"
            )
            expected = (0, 0, -0.03) if axes == "tool_link" else (0.03, 0, 0)
            assert [b - a for a, b in zip(start, end, strict=True)] == pytest.approx(
                expected, abs=0.004
            )
            with pytest.raises(PluginError, match="Existing run"):
                rt.controller.move(axes, (0.03, 0, 0), ids=ids, payload="empty", calibration="sim")


def test_generalization_layout_is_reproducible():
    from somi.plugins.demos.generalization import layout_for

    cases = [layout_for(i) for i in range(32)]
    assert cases == [layout_for(i) for i in range(32)]
    assert {case.edge for case in cases} == {0.044, 0.05, 0.056}
    assert len({case.tray_yaw for case in cases}) == 32


@pytest.mark.skipif(not VX300S_VENDOR_XML.exists(), reason="VX300S assets required")
def test_generalization_vision_and_false_claim(tmp_path, monkeypatch, require_offscreen_gl):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from somi.plugins.demos.generalization import layout_for, trial

    layout = layout_for(330)
    positive = trial(tmp_path / "control", layout, llm=False, max_turns=1)
    assert positive["passed"] and positive["evidence"]["supported"]
    assert positive["evidence"]["margin_mm"] > 0

    monkeypatch.setenv("SOMI_LLM_API_KEY", "offline-test")
    client = MagicMock()
    monkeypatch.setattr("openai.OpenAI", client)
    create = client.return_value.chat.completions.create
    create.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content='{"goal":true}'))]
    )
    negative = trial(tmp_path / "empty", layout, llm=True, max_turns=1)
    assert negative["completed"] and negative["false_success"] and not negative["passed"]
    assert negative["layout"] == positive["layout"]
    names = {item["function"]["name"] for item in create.call_args.kwargs["tools"]}
    assert "detect_objects_vision" in names and "get_scene_objects" not in names
    create.side_effect = RuntimeError("private text")
    interrupted = trial(tmp_path / "error", layout, llm=True, max_turns=1)
    assert interrupted["physical_pass"] is None and interrupted["status"] == "unverified"
    assert "private text" not in str(interrupted)


def test_generalization_claim_counts_exclude_unmeasured_and_inconclusive():
    from somi.plugins.demos.generalization import summarize

    rows = [
        dict(passed=False, physical_pass=False, claim=True, termination="reply", completed=True),
        dict(passed=True, physical_pass=True, claim=False, termination="reply", completed=True),
        dict(passed=False, physical_pass=True, claim=None, termination="turn_limit"),
        dict(passed=False, physical_pass=None, claim=True, termination="interrupted"),
    ]
    stats = summarize(rows, llm=True)
    assert stats["physical_passes"] == 2 and stats["passes"] == 1
    assert stats["physical_failures"] == stats["unknown"] == 1
    assert stats["verified_claims"] == 2 and stats["success_claims_measured"] == 1
    assert stats["false_successes"] == stats["false_failures"] == 1
    assert stats["measured_without_claim"] == 1
    assert stats["terminations"] == {"reply": 2, "turn_limit": 1, "interrupted": 1}
    assert "verified_claims" not in summarize([], llm=False)


@pytest.mark.skipif(not VX300S_VENDOR_XML.exists(), reason="VX300S assets required")
def test_generalization_paired_retrieval(tmp_path, monkeypatch):
    import json
    from unittest.mock import MagicMock

    from somi.contracts.knowledge import KnowledgeEntry, TopicDocument
    from somi.core.errors import ConfigError
    from somi.plugins.demos.generalization import run

    source = tmp_path / "experience" / "grasping.md"
    source.parent.mkdir()
    doc = TopicDocument(
        "grasping",
        "test",
        [
            KnowledgeEntry("legacy", "old", status="reviewed", human_approved=True),
            KnowledgeEntry(
                "handoff",
                "dual",
                status="reviewed",
                human_approved=True,
                task_kind="handover",
                object_shape="cube",
            ),
            KnowledgeEntry(
                "peg",
                "round",
                status="reviewed",
                human_approved=True,
                task_kind="pick_place",
                object_shape="cylinder",
            ),
            KnowledgeEntry("pending", "private", lessons=["unapproved"]),
            KnowledgeEntry(
                "other", "other", status="reviewed", human_approved=True, scope="other_body"
            ),
        ],
    )
    source.write_text(doc.to_markdown(), encoding="utf-8")
    monkeypatch.setenv("SOMI_LLM_API_KEY", "offline-test")
    client = MagicMock()
    monkeypatch.setattr("openai.OpenAI", client)
    create = client.return_value.chat.completions.create

    def compare():
        return run(
            output=tmp_path / "out",
            space=tmp_path,
            runs=2,
            seed=500,
            fixed=False,
            llm=True,
            compare=True,
            max_turns=3,
        )

    with pytest.raises(ConfigError):
        compare()
    client.assert_not_called()
    doc.entries.append(
        KnowledgeEntry(
            "approved",
            "demo",
            status="reviewed",
            human_approved=True,
            task_kind="pick_place",
            object_shape="cube",
            lessons=["sample-only"],
        )
    )
    original = doc.to_markdown()
    source.write_text(original, encoding="utf-8")
    call = SimpleNamespace(
        id="query",
        function=SimpleNamespace(name="read_experience", arguments='{"topic":"grasping"}'),
    )
    create.side_effect = [
        SimpleNamespace(choices=[SimpleNamespace(message=message)])
        for _ in range(4)
        for message in (
            SimpleNamespace(content="", tool_calls=[call]),
            SimpleNamespace(content='{"goal":false}'),
        )
    ]
    assert compare() == 1
    report = json.loads(next(tmp_path.rglob("report.json")).read_text())
    rows = report["rows"]
    assert [r["group"] for r in rows] == ["blank", "reviewed", "reviewed", "blank"]
    assert rows[0]["layout"] == rows[1]["layout"] != rows[2]["layout"] == rows[3]["layout"]
    hit = [{"entry_id": "approved", "revision": 1}]
    assert [r["retrieved"] for r in rows] == [[], hit, hit, []]
    schedule = json.loads(next(tmp_path.rglob("schedule.json")).read_text())
    assert schedule == [{k: r[k] for k in ("seed", "group", "layout")} for r in rows]
    assert report["summary"]["physical_pairs"]["both_fail"] == 2
    assert report["summary"]["failed_checks"]["containment"] == 4
    assert source.read_text() == original
    assert "sample-only" not in str(report)


def test_review_candidates_are_grouped_and_ignore_unverified():
    from somi.plugins.demos.generalization import grasp_signals, review_candidates

    calls = [
        dict(
            tool="set_gripper",
            payload=dict(ok=True, result=dict(state="close", sustained_contact=False)),
        ),
        dict(tool="set_gripper", payload=dict(ok=False, error="private")),
    ]
    signals = grasp_signals(calls)
    assert signals["close_attempts"] == 1 and signals["confirmed_grasps"] == 0
    failed = dict(
        physical_pass=False,
        signals=signals,
        evidence=dict(failures=["containment"]),
        false_success=True,
        seed=8,
        group="blank",
    )
    rows = [
        failed,
        dict(failed, seed=9, group="reviewed"),
        dict(physical_pass=None),
        dict(failed, physical_pass=True),
    ]
    candidates = review_candidates(rows)
    assert [item["reason"] for item in candidates] == ["grasp", "claim"]
    assert all(item["status"] == "hypothesis" and len(item["cases"]) == 2 for item in candidates)
    assert "private" not in str(candidates)
    calls[0]["payload"]["result"].update(
        sustained_contact=True, grasp_state={"object_id": "red_cube"}
    )
    held = dict(
        failed,
        signals=grasp_signals(calls),
        false_success=False,
        evidence=dict(failures=["containment", "linear_stability"]),
    )
    assert [item["reason"] for item in review_candidates([held])] == ["containment", "stability"]


@pytest.mark.skipif(not VX300S_VENDOR_XML.exists(), reason="VX300S assets required")
@pytest.mark.parametrize("unexpected_tool", [False, True])
def test_generalization_reply_review_cannot_move(tmp_path, monkeypatch, unexpected_tool):
    from unittest.mock import MagicMock

    from somi.plugins.demos.generalization import layout_for, trial

    monkeypatch.setenv("SOMI_LLM_API_KEY", "offline-test")
    client = MagicMock()
    monkeypatch.setattr("openai.OpenAI", client)
    create = client.return_value.chat.completions.create
    close = SimpleNamespace(
        id="close", function=SimpleNamespace(name="set_gripper", arguments='{"state":"close"}')
    )
    create.side_effect = [
        SimpleNamespace(choices=[SimpleNamespace(message=msg)])
        for msg in [
            SimpleNamespace(content='{"goal":true}'),
            SimpleNamespace(content='{"goal":null}', tool_calls=[close] if unexpected_tool else []),
        ]
    ]
    row = trial(tmp_path / "case", layout_for(7314), llm=True, max_turns=3)
    assert create.call_count == 2 and "tools" not in create.call_args.kwargs
    assert row["initial_claim"] is True and row["claim"] is None
    assert row["tool_calls"] == 0 and not row["physical_pass"]
    assert row["completed"] == (not unexpected_tool)


def test_single_arm_review_reminders_and_freshness(monkeypatch):
    from somi.plugins.demos import generalization as g

    monkeypatch.setenv("SOMI_LLM_API_KEY", "offline-test")
    monkeypatch.setattr(g, "build_brain", lambda ctx: ctx.config)
    from somi.contracts.brain import BrainContext

    config = g.review_factory({}, 10)(
        BrainContext(registry=None, arbiter=None, embodiment_id="test")
    )

    def call(name, **out):
        return dict(tool=name, payload=dict(ok=True, result=out))

    close = call(
        "set_gripper", state="close", sustained_contact=True, grasp_state={"object_id": "red_cube"}
    )
    assert config.action_review([close]) is None
    assert config.action_review([close, close])
    assert config.action_review([close, close]) is None
    calls = [
        call("set_gripper", state="open"),
        call("get_body_state", gripper={"holding_object": None}),
        call(
            "detect_objects_vision",
            objects={"red_cube": {"pos_m": [0.01, 0]}, "tray": {"pos_m": [0, 0]}},
        ),
    ]
    assert config.reply_review(calls, '{"goal":true}') is None
    far = call(
        "detect_objects_vision",
        objects={"red_cube": {"pos_m": [0.25, 0]}, "tray": {"pos_m": [-0.25, 0]}},
    )
    assert config.reply_review([*calls, far], '{"goal":true}')
    assert config.reply_review([*calls, call("move_to_pose")], '{"goal":true}')
