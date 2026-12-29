"""Phase 1 仿真回归检查。失败项表示尚未满足预期。请从 somi 仓库根目录运行。"""

import contextlib
import math
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import mujoco
import pytest

from somi.contracts.control import Priority
from somi.core.errors import SomiError
from somi.core.registry import CapabilityRegistry
from somi.core.resources import TEMPLATE_DIR
from somi.plugins.drivers.mujoco_arm6dof.driver import MuJoCoArm6DOFBackend
from somi.plugins.drivers.mujoco_tabletop.driver import MuJoCoTabletopBackend
from somi.plugins.memory import MemoryStore
from somi.plugins.memory.reflect import approve_experience, reflect_and_save, try_replay_cached
from somi.safety.arbiter import Arbiter
from somi.safety.guard import Charter, Guard

ROOT = Path(__file__).resolve().parents[2]


def setup_robot(b, name="tabletop", charter=None):
    registry = CapabilityRegistry()
    registry.load_yaml(ROOT / Path(f"src/somi/plugins/drivers/mujoco_{name}/interface.yaml"))
    return Arbiter(b, Guard(charter or Charter.from_yaml(TEMPLATE_DIR / "charter.yaml")), registry)


@pytest.fixture
def robot():
    b = MuJoCoTabletopBackend()
    try:
        yield b
    finally:
        b.close()


@pytest.mark.parametrize("shift", [0.0, 0.12])
def test_scene_shift(robot, tmp_path, shift):
    b = MuJoCoTabletopBackend()
    a = setup_robot(b)
    calls = []

    def call(tool, **args):
        res = a.dispatch(tool, args)
        calls.append(dict(tool=tool, args=args, payload=dict(ok=True, result=res)))
        return res

    try:
        scene = call("get_scene_objects")["objects"]
        cube = scene["red_cube"]["pos_m"]
        tray = scene["tray"]["pos_m"]
        # Safe pick & place
        call("set_gripper", state="open", force_limit=20.0)
        call("move_to_pose", x=cube[0], y=cube[1], z=0.15, speed_scale=0.4)
        call("move_to_pose", x=cube[0], y=cube[1], z=0.03, speed_scale=0.2)
        call("set_gripper", state="close", force_limit=25.0)
        call("move_to_pose", x=cube[0], y=cube[1], z=0.18, speed_scale=0.3)
        call("move_to_pose", x=tray[0], y=tray[1], z=0.18, speed_scale=0.4)
        call("move_to_pose", x=tray[0], y=tray[1], z=0.04, speed_scale=0.2)
        call("set_gripper", state="open", force_limit=20.0)
        call("move_to_pose", x=tray[0], y=tray[1], z=0.18, speed_scale=0.4)

        final_cube = call("get_scene_objects")["objects"]["red_cube"]["pos_m"]
        xy_dist = math.hypot(final_cube[0] - tray[0], final_cube[1] - tray[1])
        assert xy_dist < 0.05, f"red_cube did not land on tray: final={final_cube}, tray={tray}"
    finally:
        b.close()
    kw = dict(embodiment_id=robot.embodiment_id, space_dir=tmp_path)
    approve_experience(reflect_and_save(task="pick", tool_calls=calls, **kw))
    robot._data.joint("red_cube_joint").qpos[0] += shift
    mujoco.mj_forward(robot._model, robot._data)
    result = try_replay_cached("pick", arbiter=setup_robot(robot), **kw)
    dist = math.dist(robot.get_scene_objects()["objects"]["red_cube"]["pos_m"][:2], tray[:2])
    if not shift:
        assert result.hit and result.steps_executed == 11 and dist < 0.05
        return
    assert result.steps_executed == 1 and result.reason.startswith("scene differs")
    assert not result.hit, f"hit=True, steps={result.steps_executed}, error={dist:.4f}m"


def test_takeover_during_dispatch(robot):
    a = setup_robot(robot)
    # 在授权完成到后端执行的间隙精确插入一次接管，无需依赖线程调度。
    original = a._guard.check

    def interrupt(*args, **kwargs):
        original(*args, **kwargs)
        a.takeover()

    with patch.object(a._guard, "check", interrupt), contextlib.suppress(SomiError):
        a.dispatch("move_to_pose", dict(x=0.1, y=0, z=0.25))
    assert (
        a.human_active and robot.state()["estopped"] and abs(robot.state()["ee_pos_m"][0]) < 0.01
    ), robot.state()


def test_manual_bounds(robot):
    a = setup_robot(robot)
    a.takeover()
    with pytest.raises(SomiError):
        a.dispatch(
            "move_to_pose",
            dict(x=0, y=0, z=0.01, speed_scale=0.2),
            actor="human",
            priority=Priority.HUMAN,
        )


def test_default_force(robot):
    charter = Charter.from_yaml(TEMPLATE_DIR / "charter.yaml")
    force = charter.limits.max_gripper_force.model_copy(update={"value": 5})
    strict = charter.model_copy(
        update={"limits": charter.limits.model_copy(update={"max_gripper_force": force})}
    )
    try:
        result = setup_robot(robot, charter=strict).dispatch("set_gripper", dict(state="open"))
    except SomiError:
        return
    assert result["force_limit_n"] <= 5


def test_missing_arg(robot):
    with pytest.raises(SomiError):
        setup_robot(robot).dispatch("move_to_pose", dict(x=0, y=0))


def test_ik_error():
    b = MuJoCoArm6DOFBackend()
    try:
        target = [0.55] * 3
        try:
            result = setup_robot(b, "arm6dof").dispatch(
                "move_to_pose", dict(zip("xyz", target, strict=False))
            )
        except SomiError:
            return
        assert math.dist(target, result["reached_pos_m"]) < 0.03, result
    finally:
        b.close()


def observe():
    return dict(tool="get_scene_objects", args={}, payload=dict(ok=True))


def test_failed_task(tmp_path):
    p = reflect_and_save(
        task="pick",
        embodiment_id="sim",
        space_dir=tmp_path,
        tool_calls=[observe(), dict(tool="move_to_pose", args={}, payload=dict(ok=False))],
        summary="FAILED",
    )
    assert "outcome: success" not in p.read_text(encoding="utf-8")


def test_context(tmp_path):
    reflect_and_save(
        task="pick",
        embodiment_id="sim",
        space_dir=tmp_path,
        tool_calls=[observe()],
        summary="UNREVIEWED",
    )
    assert "UNREVIEWED" not in MemoryStore(tmp_path).build_context("sim")


def test_note_collision(tmp_path):
    with patch("somi.plugins.memory.store.datetime") as clock:
        clock.now.return_value = datetime(2026, 1, 1, tzinfo=timezone.utc)
        for task in ["拿红块", "拿蓝块"]:
            reflect_and_save(task=task, embodiment_id="sim", space_dir=tmp_path, tool_calls=[])
    assert len(MemoryStore(tmp_path).list_experiences()) == 2


def test_approval_binding(robot, tmp_path):
    kw = dict(embodiment_id=robot.embodiment_id, space_dir=tmp_path, task="pick")
    with patch("somi.plugins.memory.store.datetime") as clock:
        clock.now.side_effect = [
            datetime(2026, 1, 1, tzinfo=timezone.utc),
            datetime(2026, 1, 2, tzinfo=timezone.utc),
        ]
        approve_experience(reflect_and_save(tool_calls=[observe()], **kw))
        reflect_and_save(
            tool_calls=[
                dict(tool="move_to_pose", args=dict(x=0.1, y=0, z=0.25), payload=dict(ok=True))
            ],
            **kw,
        )
    try_replay_cached(arbiter=setup_robot(robot), **kw)
    assert abs(robot.state()["ee_pos_m"][0]) < 0.01, robot.state()


def test_release_does_not_resume_old_plan(robot):
    from types import SimpleNamespace

    from somi.contracts.brain import BrainConfig
    from somi.plugins.brains.openai_brain import OpenAIBrain

    a = setup_robot(robot)

    def respond(**kwargs):
        a.takeover()
        a.release()
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="done", tool_calls=[]))]
        )

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=respond)))
    brain = OpenAIBrain(
        config=BrainConfig(api_key="unused"),
        registry=a._registry,
        arbiter=a,
        embodiment_id=robot.embodiment_id,
        client=client,
    )
    with pytest.raises(SomiError, match="cancelled"):
        brain.run("move")
    assert "objects" in a.dispatch("get_scene_objects", {})


@pytest.mark.parametrize(
    "tool,args", [("set_gripper", {"state": "close"}), ("move_to_pose", dict(x=0.3, y=0, z=0.2))]
)
def test_interrupt_in_step(robot, tool, args):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    from time import monotonic

    a = setup_robot(robot)
    token = a.token
    started = Event()
    real_step = mujoco.mj_step

    def step(*args):
        real_step(*args)
        started.set()
        assert token.wait(2)

    with (
        patch.object(mujoco, "mj_step", side_effect=step) as stepping,
        ThreadPoolExecutor() as pool,
    ):
        pending = pool.submit(a.dispatch, tool, args)
        assert started.wait(2)
        requested = monotonic()
        a.takeover()
        latency = monotonic() - requested
        assert latency < 2
        with pytest.raises(SomiError):
            pending.result(timeout=2)
        assert stepping.call_count == 1
    assert robot.state()["estopped"]
    # Advance the plant with frozen controls to distinguish cancellation from settling.
    ctrl = robot._data.ctrl.copy()
    stable = 0
    dofs = [
        int(robot._model.joint(name).dofadr[0])
        for name in ("joint_x", "joint_y", "joint_z", "left_finger_joint", "right_finger_joint")
    ]
    for _tick in range(1, 501):
        real_step(robot._model, robot._data)
        assert (ctrl == robot._data.ctrl).all()
        stable = stable + 1 if max(abs(robot._data.qvel[dofs])) < 0.005 else 0
        if stable == 10:
            break
    assert stable == 10
    print(tool, "wall_s", latency, "settled_sim_s", _tick * robot._model.opt.timestep)


def test_restore_only_missing_files(tmp_path):
    from typer.testing import CliRunner

    from somi.cli.main import app

    runner = CliRunner()
    vault = tmp_path / "vault"
    assert runner.invoke(app, ["init", str(vault)]).exit_code == 0
    charter = vault / "charter.yaml"
    charter.write_text("custom", encoding="utf-8")
    assert runner.invoke(app, ["init", str(vault), "--force"]).exit_code == 0
    assert charter.read_text(encoding="utf-8") == "custom"
    assert runner.invoke(app, ["init", str(tmp_path), "--force"]).exit_code != 0
    assert charter.read_text(encoding="utf-8") == "custom"


def test_changed_note_not_replayed(robot, tmp_path):
    kw = dict(task="hover", space_dir=tmp_path, embodiment_id=robot.embodiment_id)
    path = reflect_and_save(
        **kw,
        tool_calls=[
            dict(tool="move_to_pose", args=dict(x=0.1, y=0, z=0.25), payload=dict(ok=True))
        ],
    )
    approve_experience(path)
    path.write_text(path.read_text(encoding="utf-8").replace("x: 0.1", "x: 0.2"), encoding="utf-8")
    assert not try_replay_cached(**kw, arbiter=setup_robot(robot)).hit
    assert robot.state()["ee_pos_m"][0] == 0


def test_forbidden_zone_between_endpoints(robot):
    from somi.safety.guard import ForbiddenZone

    charter = Charter.from_yaml(TEMPLATE_DIR / "charter.yaml")
    zone = ForbiddenZone.model_validate(
        dict(
            name="gap",
            x=dict(min=0.05, max=0.06),
            y=dict(min=-0.05, max=0.05),
            z=dict(min=0.15, max=0.3),
        )
    )
    a = setup_robot(robot, charter=charter.model_copy(update={"forbidden_zones": [zone]}))
    with pytest.raises(SomiError, match="gap"):
        a.dispatch("move_to_pose", dict(x=0.12, y=0, z=0.25))
    assert robot.state()["ee_pos_m"][0] == 0


@pytest.mark.parametrize(
    "extra", [{"speed_scale": float("nan")}, {"x": True}, {"z": "0.2"}, {"unknown": 5}]
)
def test_invalid_motion_arguments(robot, extra):
    a = setup_robot(robot)
    with pytest.raises(SomiError):
        a.dispatch("move_to_pose", dict(x=0.1, y=0, z=0.2) | extra)
    assert robot.state()["ee_pos_m"][0] == 0


def test_six_axis_preflight_with_clear_path():
    from somi.safety.guard import ForbiddenZone

    charter = Charter.from_yaml(TEMPLATE_DIR / "charter.yaml")
    zone = ForbiddenZone.model_validate(
        dict(
            name="far",
            x=dict(min=0.70, max=0.75),
            y=dict(min=0.70, max=0.75),
            z=dict(min=0.15, max=0.3),
        )
    )
    b = MuJoCoArm6DOFBackend()
    try:
        a = setup_robot(b, "arm6dof", charter.model_copy(update={"forbidden_zones": [zone]}))
        res = a.dispatch("move_to_pose", dict(x=0.2, y=0.2, z=0.18))
        assert math.dist(res["reached_pos_m"], [0.2, 0.2, 0.18]) < 0.03
    finally:
        b.close()


@pytest.mark.parametrize(
    "case", ["range", "zone", "speed", "force", "missing", "nan", "legal_speed", "legal_force"]
)
def test_audited_boundary_matrix(robot, tmp_path, case):
    from somi.core.audit import AuditLogger
    from somi.safety.guard import AxisLimit, ForbiddenZone

    charter = Charter.from_yaml(TEMPLATE_DIR / "charter.yaml")
    charter.forbidden_zones.append(
        ForbiddenZone(
            name="fixture",
            x=AxisLimit(min=0.2, max=0.4),
            y=AxisLimit(min=0.2, max=0.4),
            z=AxisLimit(min=0.02, max=0.3),
        )
    )
    audit = AuditLogger(tmp_path / "checks.jsonl")
    registry = CapabilityRegistry()
    registry.load_yaml(ROOT / "src/somi/plugins/drivers/mujoco_tabletop/interface.yaml")
    a = Arbiter(robot, Guard(charter, audit=audit), registry, audit=audit)
    tool = "move_to_pose"
    args = dict(x=0.1, y=0.1, z=0.25, speed_scale=0.5)
    if case == "range":
        args["x"] = 1.0
    if case == "zone":
        args.update(x=0.3, y=0.3)
    if case == "speed":
        args["speed_scale"] = 0.51
    if case == "missing":
        del args["z"]
    if case == "nan":
        args["x"] = float("nan")
    if case.endswith("force"):
        tool = "set_gripper"
        args = dict(state="open", force_limit=35 if case == "legal_force" else 41)
    with patch.object(robot, "execute", wraps=robot.execute) as execute:
        if case.startswith("legal"):
            a.dispatch(tool, args)
            execute.assert_called_once()
            assert any(e.event_type == "guard_allow" for e in audit.read_all())
        else:
            with pytest.raises(SomiError):
                a.dispatch(tool, args)
            execute.assert_not_called()
            assert any(e.event_type == "guard_reject" and e.rule for e in audit.read_all())
