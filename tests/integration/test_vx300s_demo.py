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
from somi.core.runtime import SomiRuntime
from somi.plugins.brains.openai_brain import OpenAIBrain
from somi.plugins.mujoco.vx300s_model import VX300S_VENDOR_XML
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
    from somi.plugins.mujoco.vx300s_model import _build_vx300s_tabletop_xml

    xml = tmp_path / "vx300s.xml"
    if not missing_xml:
        xml.write_text('<mujoco><asset><mesh file="missing.stl"/></asset></mujoco>')
    with pytest.raises(ConfigError, match=r"somi asset fetch vx300s"):
        _build_vx300s_tabletop_xml(xml)


@pytest.mark.parametrize("failure", ["exception", "turn_limit", "reply"])
def test_llm_gui_exit_status(monkeypatch, failure, capsys):
    from contextlib import nullcontext
    from unittest.mock import Mock

    monkeypatch.setattr("somi.plugins.mujoco.viewer_support.maybe_reexec_under_mjpython", Mock())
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
