"""Integration tests for dual ViperX 300S mid-air handover in one MuJoCo world (N04)."""

from __future__ import annotations

import json
import math
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import mujoco
import pytest

from somi.core.errors import GuardRejectionError, PluginError
from somi.plugins.drivers.mujoco_vx300s.model import VX300S_VENDOR_XML
from somi.plugins.scenes.dual_handover.world import (
    LEFT_STATION,
    MIDAIR_HANDOVER_WORLD,
    RED_CUBE_INIT_WORLD,
    RIGHT_STATION,
    TRAY_CENTER_WORLD,
    build_dual_vx300s_runtimes,
)

pytestmark = pytest.mark.skipif(
    not VX300S_VENDOR_XML.exists(),
    reason="VX300S vendor assets not downloaded (run somi asset fetch vx300s)",
)


def _read_audit_events(path: Path) -> list[dict[str, object]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_single_arm_cannot_complete_cross_station_transfer(tmp_path: Path) -> None:
    session = build_dual_vx300s_runtimes(tmp_path / "vault")
    try:
        # No middle handover pad in mid-air relay scene.
        pad_id = mujoco.mj_name2id(session.world.model, mujoco.mjtObj.mjOBJ_BODY, "handover_pad")
        assert pad_id < 0

        tray_in_left = LEFT_STATION.world_to_local_pos(TRAY_CENTER_WORLD).tolist()
        cube_in_right = RIGHT_STATION.world_to_local_pos(RED_CUBE_INIT_WORLD).tolist()
        left_check = session.router.dispatch(
            "arm_left__check_reachability",
            {"x": tray_in_left[0], "y": tray_in_left[1], "z": 0.08},
        )
        right_check = session.router.dispatch(
            "arm_right__check_reachability",
            {"x": cube_in_right[0], "y": cube_in_right[1], "z": 0.08},
        )
        assert left_check["reachable"] is False
        assert right_check["reachable"] is False

        # No God's-eye global camera or ground-truth object listing in shared worlds.
        with pytest.raises(PluginError, match="unauthorized camera"):
            session.arm_left.backend.render_rgbd(camera="overview")  # type: ignore[attr-defined]
        with pytest.raises(PluginError, match="disabled in shared worlds"):
            session.arm_left.backend.execute("get_scene_objects", {})
    finally:
        session.close()


def test_peer_collision_preflight_blocks_same_end_midair_grasp(tmp_path: Path) -> None:
    session = build_dual_vx300s_runtimes(tmp_path / "vault")
    try:
        mid_l = LEFT_STATION.world_to_local_pos(
            (MIDAIR_HANDOVER_WORLD[0] - 0.048, MIDAIR_HANDOVER_WORLD[1], MIDAIR_HANDOVER_WORLD[2])
        ).tolist()
        same_end_r = RIGHT_STATION.world_to_local_pos(
            (MIDAIR_HANDOVER_WORLD[0] - 0.048, MIDAIR_HANDOVER_WORLD[1], MIDAIR_HANDOVER_WORLD[2])
        ).tolist()
        free_end_r = RIGHT_STATION.world_to_local_pos(
            (MIDAIR_HANDOVER_WORLD[0] + 0.048, MIDAIR_HANDOVER_WORLD[1], MIDAIR_HANDOVER_WORLD[2])
        ).tolist()

        session.router.dispatch(
            "arm_left__move_to_pose",
            {
                "x": mid_l[0],
                "y": mid_l[1],
                "z": mid_l[2],
                "speed_scale": 0.45,
                "yaw_rad": math.pi / 2,
            },
            task_id="task_peer_col",
        )
        # Targeting the exact same spot as arm_left's gripper must be rejected before motion.
        with pytest.raises(GuardRejectionError) as exc_info:
            session.router.dispatch(
                "arm_right__move_to_pose",
                {
                    "x": same_end_r[0],
                    "y": same_end_r[1],
                    "z": same_end_r[2],
                    "speed_scale": 0.45,
                    "yaw_rad": math.pi / 2,
                },
                task_id="task_peer_col",
            )
        assert exc_info.value.rule == "coordination.peer_collision_risk"
        details = exc_info.value.details
        assert details["own_link"].startswith("arm_right__")
        assert details["peer_link"].startswith("arm_left__")
        assert details["frame"] == "base_link" and len(details["contact_m"]) == 3

        # Targeting the free opposite end of the 160 mm block is allowed.
        res = session.router.dispatch(
            "arm_right__move_to_pose",
            {
                "x": free_end_r[0],
                "y": free_end_r[1],
                "z": free_end_r[2],
                "speed_scale": 0.45,
                "yaw_rad": math.pi / 2,
            },
            task_id="task_peer_col",
        )
        assert res["estopped"] is False
    finally:
        session.close()


def test_shared_zone_mutex_blocks_peer_when_zone_registered(tmp_path: Path) -> None:
    session = build_dual_vx300s_runtimes(tmp_path / "vault")
    try:
        zone_id = "explicit_zone"
        session.world.zones.register(zone_id, (-0.13, 0.05, 0.0), (0.13, 0.32, 0.45))
        hl = LEFT_STATION.world_to_local_pos(MIDAIR_HANDOVER_WORLD).tolist()
        hr = RIGHT_STATION.world_to_local_pos(MIDAIR_HANDOVER_WORLD).tolist()

        session.router.dispatch(
            "arm_left__move_to_pose",
            {"x": hl[0], "y": hl[1], "z": 0.16, "speed_scale": 0.45},
            task_id="task_mutex",
        )
        assert session.world.zones.owner(zone_id) == "arm_left"

        with pytest.raises(GuardRejectionError) as exc_info:
            session.router.dispatch(
                "arm_right__move_to_pose",
                {"x": hr[0], "y": hr[1], "z": 0.16, "speed_scale": 0.45},
                task_id="task_mutex",
            )
        assert exc_info.value.rule == "coordination.shared_zone_conflict"

        session.router.dispatch(
            "arm_left__move_to_pose",
            {"x": -0.10, "y": 0.12, "z": 0.24, "speed_scale": 0.45},
            task_id="task_mutex",
        )
        assert session.world.zones.owner(zone_id) is None

        session.router.dispatch(
            "arm_right__move_to_pose",
            {"x": hr[0], "y": hr[1], "z": 0.16, "speed_scale": 0.45},
            task_id="task_mutex",
        )
        assert session.world.zones.owner(zone_id) == "arm_right"
    finally:
        session.close()


def test_dual_vx300s_midair_physical_handover_end_to_end(
    tmp_path: Path, require_offscreen_gl: None
) -> None:
    examples_dir = str(Path(__file__).resolve().parents[2] / "examples")
    if examples_dir not in sys.path:
        sys.path.insert(0, examples_dir)
    from dual_vx300s_handover import run_scripted_handover

    from somi.plugins.demos.handover_score import HandoverJudge

    session = build_dual_vx300s_runtimes(tmp_path / "vault")
    try:
        judge = HandoverJudge(session.world)
        session.world.tick_observer = judge.observe
        res = run_scripted_handover(session, task_id="task_handover_midair_e2e")
        score = judge.score()
        assert score["physical_pass"], score
        assert list(score["grip_ticks"]) == ["left", "both", "right"]
        assert res["min_handover_z_m"] > 0.13
        assert res["xy_err_m"] < 0.025
        assert abs(res["final_yaw_err_deg"]) < 5.0
        assert 0.025 <= res["final_world_pos"][2] <= 0.045
    finally:
        session.close()


def test_concurrent_shared_world_motion_and_takeover_chained_pause(tmp_path: Path) -> None:
    session = build_dual_vx300s_runtimes(tmp_path / "vault")
    try:
        task_id = "task_shared_01"
        started_left = Event()
        started_right = Event()

        def move_left() -> None:
            started_left.set()
            session.router.dispatch(
                "arm_left__move_to_pose",
                {"x": -0.24, "y": 0.16, "z": 0.10, "speed_scale": 0.1},
                task_id=task_id,
            )

        def move_right() -> None:
            started_right.set()
            session.router.dispatch(
                "arm_right__move_to_pose",
                {"x": 0.24, "y": 0.16, "z": 0.10, "speed_scale": 0.1},
                task_id=task_id,
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f_left = pool.submit(move_left)
            f_right = pool.submit(move_right)
            assert started_left.wait(timeout=2.0)
            assert started_right.wait(timeout=2.0)
            tick_before = session.world.tick
            deadline = time.monotonic() + 2.0
            while session.world.tick < tick_before + 10 and time.monotonic() < deadline:
                time.sleep(0.005)
            session.arm_left.arbiter.takeover("operator estop")

            with pytest.raises((GuardRejectionError, PluginError), match=r"(?i)cancel|preempt"):
                f_left.result(timeout=5.0)
            with pytest.raises((GuardRejectionError, PluginError), match=r"(?i)cancel|preempt"):
                f_right.result(timeout=5.0)

        assert session.arm_left.arbiter.human_active is True
        events_right = _read_audit_events(
            tmp_path / "vault" / "arm_right" / "audit" / "session.jsonl"
        )
        assert any(
            ev.get("event_type") == "peer_pause" and ev.get("task_id") == task_id
            for ev in events_right
        )

        with pytest.raises(GuardRejectionError) as exc_info:
            session.router.resume_task(task_id)
        assert exc_info.value.rule == "bus.peer_human_active"

        session.arm_left.arbiter.release()
        with pytest.raises(GuardRejectionError):
            session.router.dispatch("arm_right__get_body_state", {}, task_id=task_id)
        resumed = session.router.resume_task(task_id)
        assert resumed["arm_right"] is True
        st = session.router.dispatch("arm_right__get_body_state", {}, task_id=task_id)
        assert st["robot_id"] == "arm_right"
    finally:
        session.close()


def test_shared_session_prompt_tools_and_run_binding(tmp_path: Path, monkeypatch) -> None:
    from types import SimpleNamespace
    from unittest.mock import Mock

    from somi.contracts.brain import BrainConfig
    from somi.plugins.scenes.dual_handover.world import handover_session

    monkeypatch.setenv("SOMI_LLM_API_KEY", "")
    pair = build_dual_vx300s_runtimes(tmp_path / "pair")
    client = Mock()
    calls = [
        SimpleNamespace(
            id=name, function=SimpleNamespace(name=name + "__get_body_state", arguments="{}")
        )
        for name in ("arm_left", "arm_right")
    ]
    client.chat.completions.create.side_effect = [
        SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="", tool_calls=calls))]
        ),
        SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="ok", tool_calls=[]))]
        ),
    ]
    session = handover_session(pair, BrainConfig(api_key="mock"), client=client)
    try:
        prompt = session.brain.build_system_prompt()
        assert (
            "Task hint" not in prompt and "left releases" not in prompt and "divider" not in prompt
        )
        assert "arm_left" in prompt and "arm_right" in prompt
        ids = session.identity.new_run()
        with session.task(ids, session.token):
            result = session.brain.run("inspect")
        assert len(result.tool_calls) == 2 and all(t["payload"]["ok"] for t in result.tool_calls)
        for rt in (pair.arm_left, pair.arm_right):
            assert rt.arbiter.active_task_id is None
            assert any(
                (e.task_id, e.run_id, e.robot_id)
                == (ids.task_id, ids.run_id, rt.identity.robot.robot_id)
                for e in rt.audit.read_all()
            )
        with pytest.raises(GuardRejectionError, match="Expired"):
            pair.router.dispatch(
                "arm_left__get_body_state", {}, task_id=ids.task_id, bound_run_id=ids.run_id
            )
    finally:
        session.close()


def test_dual_tui_preempts_delayed_reply(tmp_path: Path, monkeypatch) -> None:
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import Mock

    from somi.contracts.brain import BrainConfig
    from somi.plugins.interfaces.tui.app import SomiTUI
    from somi.plugins.scenes.dual_handover.world import handover_session

    monkeypatch.setenv("SOMI_LLM_API_KEY", "")
    pair = build_dual_vx300s_runtimes(tmp_path / "pair")
    started, release = Event(), Event()
    client = Mock()

    def delayed_reply(**kwargs):
        started.set()
        assert release.wait(8)
        call = SimpleNamespace(
            id="stale", function=SimpleNamespace(name="arm_left__get_body_state", arguments="{}")
        )
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="", tool_calls=[call]))]
        )

    client.chat.completions.create.side_effect = delayed_reply
    session = handover_session(pair, BrainConfig(api_key="mock"), client=client)
    app = SomiTUI.from_session(session, model_name="mock")

    async def run():
        async with app.run_test(size=(125, 42)) as pilot:
            for command in (
                "/scene",
                "/robots",
                "/sensors arm_right",
                "/body arm_left",
                "/focus arm_right",
            ):
                app._execute_command(command)
            assert session.focus == "arm_right"
            app._execute_command("/model provider/fast")
            token = session.token
            app._execute_command("inspect")
            assert await asyncio.to_thread(started.wait, 4)
            assert client.chat.completions.create.call_args.kwargs["model"] == "provider/fast"
            await pilot.press("f6", "f6")
            assert session.focus == "arm_right" and session.token is token
            task_id = pair.arm_left.arbiter.active_task_id
            assert task_id and task_id == pair.arm_right.arbiter.active_task_id
            await pilot.press("f2")
            assert pair.arm_right.arbiter.human_active and not pair.arm_left.arbiter.human_active
            assert token.is_set() and session.paused == task_id
            assert any(
                e.event_type == "peer_pause" and e.task_id == task_id
                for e in pair.arm_left.audit.read_all()
            )
            await pilot.press("f3")
            assert not session.human_active and session.paused == task_id
            release.set()
            await asyncio.wait_for(app.workers.wait_for_complete(), timeout=4)
            assert not any(e.event_type == "tool_call" for e in pair.arm_left.audit.read_all())
            app._execute_command("/resume")
            assert not session.paused and not session.token.is_set()
            with pytest.raises(GuardRejectionError):
                session.ensure_active(token)
            app._execute_command("/takeover all")
            assert all(m.arbiter.human_active for m in session.members.values())
            await pilot.press("f3")
            assert not session.human_active

    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(asyncio.wait_for(run(), timeout=15))
    finally:
        release.set()
        loop.close()
        session.close()


@pytest.mark.parametrize("force_loss", [True, False])
def test_contact_depth_and_loss_during_peer_motion(tmp_path: Path, force_loss: bool) -> None:
    pair = build_dual_vx300s_runtimes(tmp_path)

    def move(side: str, x: float, y: float, z: float, speed: float = 0.3):
        return pair.router.dispatch(
            f"arm_{side}__move_to_pose",
            dict(x=x, y=y, z=z, yaw_rad=1.5708, speed_scale=speed),
            task_id="contact",
        )

    def grip(side: str, state: str):
        return pair.router.dispatch(
            f"arm_{side}__set_gripper",
            dict(state=state, force_limit=25 if state == "close" else 20),
            task_id="contact",
        )

    try:
        g = pair.arm_left.backend.get_body_state()["gripper"]
        assert g["collision_bounds_pinch"]["left_finger_link"]["max_m"][0] == pytest.approx(
            0.03638, abs=0.0001
        )
        grip("left", "open")
        move("left", -0.325, 0.199, 0.12)
        move("left", -0.325, 0.199, 0.026, 0.2)
        grip("left", "close")
        move("left", -0.325, 0.199, 0.2)
        move("left", 0.235, 0.2, 0.2)
        grip("right", "open")
        move("right", -0.22, 0.2, 0.3)
        move("right", -0.22, 0.199, 0.162, 0.2)
        grasp = grip("right", "close")["grasp_state"]
        assert grasp["contact"] == "bilateral"
        assert grasp["contact_shift_m"] == {"left": 0, "right": 0}
        assert set(grasp["pad_x_range_m"]) == {"left", "right"}
        if force_loss:
            # Place the block at the distal pad in pinch coordinates without
            # stepping time. Restore the physical grasp before testing loss.
            world = pair.world
            saved = world.data.qpos.copy()
            pinch = world.data.site("arm_right__pinch")
            joint = world.data.joint("red_cube_joint")
            joint.qpos[:3] = pinch.xpos + pinch.xmat.reshape(3, 3)[:, 0] * 0.060
            joint.qpos[3:] = [1, 0, 0, 0]
            for side in ("left", "right"):
                world.data.joint(f"arm_right__{side}_finger").qpos[:] *= 0.9
            mujoco.mj_forward(world.model, world.data)
            tip = pair.arm_right.backend.get_body_state()["gripper"]["grasp_state"]
            assert tip["contact"] == "bilateral" and tip["stability"] == "tip_only", tip
            world.data.qpos[:] = saved
            mujoco.mj_forward(world.model, world.data)
        grip("left", "open")
        if force_loss:
            # Inject a dropped block during peer motion. Natural slip timing varies
            # across solvers, so hold the grip and disturb only the free object.
            world = pair.world
            start = world.tick

            def dislodge(tick: int) -> None:
                if tick == start + 10:
                    world.data.joint("red_cube_joint").qpos[2] = 0.03
                    world.data.joint("red_cube_joint").qvel[:] = 0

            world.tick_observer = dislodge
            with pytest.raises(PluginError) as exc:
                move("left", -0.3, 0.2, 0.3)
            assert exc.value.details["failure_kind"] == "grasp_lost"
            assert exc.value.details["robot_id"] == "arm_right"
            assert pair.arm_left.backend.get_body_state()["motion"]["estopped"]
        else:
            assert grasp["stability"] == "unknown"
            move("left", -0.3, 0.2, 0.3)
            carried = move("right", 0.333, 0.2, 0.25)
            assert any(carried["grasp_state"]["contact_shift_m"].values())
            assert (
                pair.arm_right.backend.get_body_state()["gripper"]["holding_object"] == "red_cube"
            )
            assert pair.world.body_world_pos("red_cube")[2] > 0.15
    finally:
        pair.close()


def test_paired_benchmark_rejects_false_completion(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import MagicMock

    from typer.testing import CliRunner

    from somi.cli.main import app
    from somi.contracts.knowledge import KnowledgeEntry, TopicDocument

    monkeypatch.setenv("SOMI_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("SOMI_LLM_API_KEY", "fake-key")
    monkeypatch.delenv("SOMI_ENV_FILE", raising=False)
    client = MagicMock()
    monkeypatch.setattr("openai.OpenAI", client)
    create = client.return_value.__enter__.return_value.chat.completions.create
    create.side_effect = lambda **kwargs: iter(
        [
            SimpleNamespace(choices=[SimpleNamespace(delta=SimpleNamespace(content="完成"))]),
            SimpleNamespace(
                choices=[],
                usage=SimpleNamespace(total_tokens=27, prompt_tokens=20, completion_tokens=7),
            ),
        ]
    )
    space = tmp_path / "source"
    args = [
        "demo",
        "test",
        "dual_handover",
        "--compact-history",
        "--compare",
        "--space",
        str(space),
        "--model",
        "flash",
    ]
    runner = CliRunner()
    assert runner.invoke(app, args).exit_code == 2
    assert not create.called
    rel = Path("arm_left/experience/grasping.md")
    source = space / "scenes/dual_handover" / rel
    source.parent.mkdir(parents=True)
    content = TopicDocument(
        "grasping",
        "grasping",
        [
            KnowledgeEntry("a", "approved-tip", status="reviewed", human_approved=True),
            KnowledgeEntry("b", "pending-tip"),
        ],
    ).to_markdown()
    source.write_text(content, encoding="utf-8")
    result = runner.invoke(app, args)
    assert result.exit_code == 1 and create.call_count == 2, result.output
    path = next((tmp_path / "home").rglob("report.json"))
    assert "fake-key" not in path.read_text(encoding="utf-8")
    a, b = json.loads(path.read_text(encoding="utf-8"))["trials"]
    assert a["layout"] == b["layout"]
    for row in (a, b):
        assert row["model_completed"] and not row["passed"]
        assert "midair" in row["failed"] and row["tokens"] == 27
        metrics = row["context_by_turn"]["1"]
        assert metrics["prompt_tokens"] == 20 and metrics["tools_bytes"] > 0
        assert metrics["tool_results_bytes"] == 0 and "prompt_cache_hit_tokens" not in metrics
    assert not (path.parent / a["case"] / rel).exists()
    notes = (path.parent / b["case"] / rel).read_text(encoding="utf-8")
    assert "approved-tip" in notes and "pending-tip" not in notes
    assert source.read_text(encoding="utf-8") == content


def test_unverified_excluded_from_benchmark_rates_and_pairs(tmp_path, monkeypatch):
    from somi.plugins.demos import benchmark

    monkeypatch.setattr(benchmark, "run_scripted_handover", lambda pair: None)
    row = benchmark.trial(tmp_path / "case", benchmark.HandoverLayout(), None, {}, evaluator=None)
    assert row["status"] == "unverified" and row["physical_pass"] is None and not row["passed"]
    stats = benchmark.summary(
        [dict(row, seed=1, group="blank"), dict(row, seed=1, group="reviewed")]
    )
    assert stats["blank"]["physical_rate"] is None
    assert stats["blank"]["unverified"] == 1 and stats["paired"]["count"] == 0


@pytest.mark.parametrize("operation", ["close", "release"])
@pytest.mark.usefixtures("require_offscreen_gl")
def test_lost_receipt_never_replays_gripper(tmp_path: Path, operation: str) -> None:
    from somi.core.runtime.tasks import Task
    from somi.plugins.demos.handover import run_scripted_handover

    pair = build_dual_vx300s_runtimes(tmp_path)
    ids = pair.arm_left.identity.new_run()
    task = Task(tmp_path / "audit", ids)
    key = ids.run_id + "-" + operation
    arrived, deliver = Event(), Event()

    def delay(message):
        if message.payload.get("action_id") == key:
            arrived.set()
            deliver.wait(5)

    pair.bus.subscribe("*tool_call", delay)
    try:
        with pytest.raises(PluginError, match="outcome unknown"):
            run_scripted_handover(pair, task_id=ids.task_id, journal=task, receipt_timeout_s=0.5)
        assert arrived.wait(2)
        assert pair.bus.action_status(key)["status"] == "pending"
        assert task.state == "interrupted"
        restarted = Task(tmp_path / "audit", ids, recover=True)
        assert restarted.pending()["action_id"] == key
        assert restarted.completed_steps() == ({"dual"} if operation == "release" else set())
        before = pair.world.tick
        with pytest.raises(ValueError, match="fresh"):
            run_scripted_handover(pair, task_id=ids.task_id, journal=restarted)
        assert before == pair.world.tick
        for arm in (pair.arm_left, pair.arm_right):
            state = arm.arbiter.dispatch("get_body_state", {})
            expected = None if operation == "release" and arm is pair.arm_left else "red_cube"
            assert state["gripper"]["holding_object"] == expected
        with pytest.raises(GuardRejectionError):
            pair.bus.leases.acquire("next", {"zone/handover": "exclusive"}, 10000)
        deliver.set()
        for _ in range(100):
            if pair.bus.action_status(key)["status"] == "received":
                break
            time.sleep(0.01)
        assert pair.bus.action_status(key)["response"]["ok"]
        assert task.state == "interrupted"
    finally:
        deliver.set()
        pair.close()


@pytest.mark.usefixtures("require_offscreen_gl")
def test_peer_wrist_measurement_and_negative_controls(tmp_path: Path) -> None:
    from somi.plugins.demos.peer_observation import run
    from somi.plugins.demos.peer_score import REQUIRED_CONTROLS, summarize

    assert run(output=tmp_path, fixed=True) == 0
    report = json.loads(next(tmp_path.glob("peer-*/report.json")).read_text())
    from somi.plugins.services.body_history.service import history

    profiles = history(tmp_path)["profiles"]
    right = next(r for r in profiles if r["robot_id"] == "arm_right")
    assert right["peers"][0]["samples"] == 3
    assert right["peers"][0]["observer"] == "arm_left"
    assert report["summary"]["valid"] == 3
    assert not report["summary"]["false_accepts"]
    rows = report["rows"]
    for row in rows:
        assert set(row["controls"]) == REQUIRED_CONTROLS
        assert row["measurement"]["sensor"] == "wrist_cam"
        assert row["measurement"]["tick"] == row["body"]["tick"]
        assert row["measurement"]["run_id"] == row["ids"]["run_id"]
        assert row["errors"]["biased_fused"]["mm"] < row["errors"]["biased"]["mm"]
        assert row["errors"]["peer"]["mm"] < 10
        assert row["errors"]["peer"]["deg"] < 5
    assert not summarize(rows, 15)["passed"]
    rows[0]["controls"]["expired"] = "accepted"
    assert not summarize(rows, 3)["passed"]
    del rows[0]["controls"]["expired"]
    assert not summarize(rows, 3)["passed"]
    for arm in ("arm_left", "arm_right"):
        audit = next(tmp_path.glob(f"peer-*/0/{arm}/audit/*.jsonl"))
        log = _read_audit_events(audit)
        assert not any(e.get("tool") == "get_scene_objects" for e in log)
        if arm == "arm_right":
            assert not any(e.get("tool") == "detect_objects_vision" for e in log)


def test_independent_benchmark_rates():
    from somi.plugins.demos.benchmark import read_claim, summary

    assert read_claim('{"goal": true}') is True
    assert read_claim('{"goal": false}') is False
    for raw in ('{"goal":false,"goal":true}', '{"goal":1}', "done", "[]", "{}"):
        assert read_claim(raw) is None

    def row(goal, passed, claim):
        return dict(
            group="test",
            physical_pass=goal,
            passed=passed,
            model_claim=claim,
            false_success=not goal if claim and goal is not None else None,
            failed=[],
            checks={"on_tray": False},
            elapsed_s=0,
            turns=1,
            tokens=None,
            xy_mm=None,
            yaw_deg=None,
            experience_queries=0,
        )

    stats = summary(
        [
            row(True, True, True),
            row(True, False, None),
            row(False, False, True),
            row(None, False, True),
        ]
    )["test"]
    assert stats["goal_rate"] == 0.5 and stats["process_rate"] == 0.25
    assert stats["unknown_rate"] == 0.25 and stats["verified_runs"] == 3
    assert stats["false_success_rate"] == 0.5 and stats["judged_success_claims"] == 2
    assert stats["unjudged_success_claims"] == 1


def test_restart_after_operator_moves_cube_requires_new_observation(tmp_path, require_offscreen_gl):
    from somi.contracts import RecoverySnapshot, Subgoal, TaskPlan
    from somi.core.events.timeline import CLOCK_DOMAIN
    from somi.core.runtime.tasks import Task

    pair = build_dual_vx300s_runtimes(tmp_path / "lab")
    try:
        arm = pair.arm_left
        ids = arm.identity.new_run()
        journal = Task(tmp_path, ids)
        journal.propose(
            TaskPlan(
                version="pick1",
                objective="pick",
                steps=(Subgoal(key="pick", owner="arm_left", target="hold block"),),
            )
        )

        def scan():
            return arm.arbiter.dispatch("detect_objects_vision", {"camera": "top_cam"})["objects"][
                "red_cube"
            ]["pos_m"]

        initial = scan()
        journal.checkpoint("target", xyz=initial)
        journal.interrupt("operator")
        arm.arbiter.takeover("relocate")
        # Test fixture alone writes the simulation state. Recovery sees RGB-D only.
        pair.world.data.joint("red_cube_joint").qpos[0] += 0.08
        mujoco.mj_forward(pair.world.model, pair.world.data)
        arm.arbiter.release()
        restored = Task(tmp_path, ids, recover=True)
        positions = {}

        def observe():
            pos = scan()
            state = arm.arbiter.dispatch("get_body_state", {})
            assert not state["gripper"]["holding_object"]
            positions[state["action_id"]] = pos
            return RecoverySnapshot(
                task_id=ids.task_id,
                run_id=ids.run_id,
                world_id=ids.world_id,
                version="pick1",
                domain=CLOCK_DOMAIN,
                sampled_ns=state["sampled_ns"],
                held_by=(),
                reserved_by=(),
                observation_ids=(state["action_id"],),
            )

        tick = pair.world.tick
        with pytest.raises(ValueError, match="rejected"):
            restored.inspect_restart(
                observe,
                lambda s: math.dist(positions[s.observation_ids[0]], initial) < 0.01,
                max_age_ns=10**9,
            )
        assert math.dist(next(iter(positions.values())), initial) > 0.06
        assert restored.state == "interrupted" and pair.world.tick == tick
    finally:
        pair.close()


def test_wrist_survey_rendering(tmp_path, require_offscreen_gl):
    from somi.plugins.scenes.dual_handover.world import HandoverLayout, handover_session

    pair = build_dual_vx300s_runtimes(tmp_path, layout=HandoverLayout(wrist_only=True))
    session = handover_session(pair, None)
    try:
        token = session.token
        with session.task(session.identity.new_run(), token):
            for camera in ("wrist_cam", "top_cam"):
                if camera == "top_cam":
                    session.configure_cameras(["arm_left=top_cam"])
                result = session.dispatch(
                    "arm_left__detect_objects_vision", {"camera": camera}, token=token
                )
                assert result["camera"] == camera
    finally:
        session.close()


def test_wrist_survey_camera_grants(tmp_path):
    from somi.core.errors import ConfigError
    from somi.plugins.scenes.dual_handover.world import HandoverLayout, handover_session

    pair = build_dual_vx300s_runtimes(tmp_path, layout=HandoverLayout(wrist_only=True))
    session = handover_session(pair, None)
    try:
        left = pair.arm_left
        assert left.cameras.allowed == ("wrist_cam",)
        with pytest.raises(ConfigError):
            session.configure_cameras(["arm_left=overview"])
        with pytest.raises(GuardRejectionError):
            left.backend.render_rgbd("top_cam")
        token = session.token
        with session.task(session.identity.new_run(), token):

            def read(camera):
                return session.dispatch(
                    "arm_left__detect_objects_vision", {"camera": camera}, token=token
                )

            with pytest.raises(GuardRejectionError):
                read("top_cam")
            session.configure_cameras(["arm_left=top_cam"])
            version = left.cameras.require("top_cam")
            session.configure_cameras(["arm_left=none"])
            with pytest.raises(GuardRejectionError):
                read("top_cam")
            assert session.dispatch("arm_left__get_body_state", {}, token=token)["cameras"] == []
            assert pair.arm_right.cameras.allowed == ("wrist_cam",)
            session.configure_cameras(["arm_left=all"])
            with pytest.raises(GuardRejectionError):
                left.cameras.require("top_cam", version)
        assert any(e.event_type == "camera_access" for e in left.audit.read_all())
    finally:
        session.close()


@pytest.mark.parametrize("interrupt", [False, True])
def test_concurrent_observation_during_dual_motion(tmp_path, interrupt):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from somi.contracts.brain import BrainConfig
    from somi.plugins.scenes.dual_handover.world import handover_session

    client = Mock()
    pair = build_dual_vx300s_runtimes(tmp_path / "dual")
    started = Event()
    release = Event()
    motion = Event()

    def at_tick(tick):
        if not motion.is_set():
            motion.set()
            assert started.wait(2)

    pair.world.tick_observer = at_tick

    def response(name=None, **args):
        calls = []
        if name:
            calls.append(
                SimpleNamespace(
                    id=name, function=SimpleNamespace(name=name, arguments=json.dumps(args))
                )
            )
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content="" if name else "ok", tool_calls=calls)
                )
            ]
        )

    def complete(**kwargs):
        n = client.chat.completions.create.call_count
        if n == 1:
            return response("arm_left__move_to_pose", x=-0.24, y=0.16, z=0.1)
        if n == 2:
            assert motion.wait(2)
            started.set()
            if interrupt:
                assert release.wait(6)
            return response("arm_right__get_body_state")
        return response()

    client.chat.completions.create.side_effect = complete
    session = handover_session(
        pair, BrainConfig(api_key="mock", max_turns=3, overlap_observation=True), client=client
    )
    ids = session.identity.new_run()

    def task():
        with session.task(ids, session.token):
            return session.brain.run("move")

    try:
        with ThreadPoolExecutor(1) as pool:
            work = pool.submit(task)
            try:
                assert started.wait(3)
                if interrupt:
                    session.takeover(ids, everyone=True)
                    with pytest.raises((GuardRejectionError, PluginError)):
                        work.result(timeout=2)
                    assert client.chat.completions.create.call_count == 2
                else:
                    result = work.result(timeout=5)
                    assert result.completed
                    assert [c["tool"] for c in result.tool_calls] == [
                        "arm_left__move_to_pose",
                        "arm_right__get_body_state",
                    ]
                    assert result.tool_calls[-1]["payload"]["result"]["tick"] == pair.world.tick
            finally:
                release.set()
    finally:
        session.close()
