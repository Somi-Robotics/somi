"""Seeded VX300S visual pick and place. Only the fixture and judge access simulation state."""

from __future__ import annotations

import json
import math
import random
import xml.etree.ElementTree as ET
from contextlib import ExitStack, closing
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import mkdtemp
from typing import Any

import mujoco

from somi.core.errors import ConfigError, PluginError, SomiError
from somi.core.files import atomic_write
from somi.core.runtime import SomiRuntime, ensure_vault
from somi.core.workspace import env_file
from somi.plugins.demos.benchmark import read_claim
from somi.plugins.demos.manipulation import measure
from somi.plugins.mujoco.vx300s import MuJoCoVX300SBackend
from somi.plugins.mujoco.vx300s_model import VX300S_VENDOR_XML, _build_vx300s_tabletop_xml
from somi.plugins.mujoco.world import SharedMuJoCoWorld

TASK = (
    "把红色方块完整放到绿色托盘上。终答请仅输出 JSON，goal 的值为 true、false 或 null（无法确认）。"
)
Row = dict[str, Any]


@dataclass(frozen=True)
class Layout:
    edge: float = 0.05
    x: float = 0.25
    y: float = 0.20
    yaw: float = 0.0
    tray_x: float = -0.25
    tray_y: float = 0.22
    tray_yaw: float = 0.0


def layout_for(seed: int) -> Layout:
    rng = random.Random(seed)
    return Layout(
        rng.choice([0.044, 0.05, 0.056]),
        rng.uniform(0.23, 0.27),
        rng.uniform(0.18, 0.22),
        rng.uniform(-0.35, 0.35),
        rng.uniform(-0.27, -0.23),
        rng.uniform(0.2, 0.24),
        rng.uniform(-0.45, 0.45),
    )


def scene(layout: Layout) -> str:
    root = ET.fromstring(_build_vx300s_tabletop_xml(VX300S_VENDOR_XML))
    for obj, x, y, z, yaw in (
        ("red_cube", layout.x, layout.y, layout.edge / 2, layout.yaw),
        ("tray", layout.tray_x, layout.tray_y, 0.005, layout.tray_yaw),
    ):
        body = root.find(f"./worldbody/body[@name='{obj}']")
        if body is None:
            raise ConfigError(f"Missing fixture {obj}")
        body.set("pos", f"{x} {y} {z}")
        body.set("quat", f"{math.cos(yaw / 2)} 0 0 {math.sin(yaw / 2)}")
        if obj == "red_cube":
            geom = body.find("geom")
            if geom is None:
                raise ConfigError("Missing block geometry")
            geom.set("size", " ".join([str(z)] * 3))
    return ET.tostring(root, encoding="unicode")


def visual_control(rt: SomiRuntime) -> None:
    def call(tool: str, **args: Any) -> Row:
        return rt.arbiter.dispatch(tool, args, actor="demo")

    def move(x: float, y: float, z: float) -> None:
        call("move_to_pose", x=x, y=y, z=z, yaw_rad=0.0, speed_scale=0.25)

    objects = call("detect_objects_vision", camera="top_cam")["objects"]
    if not {"red_cube", "tray"} <= objects.keys():
        raise PluginError("Missing visual target")
    block = objects["red_cube"]
    x, y = block["pos_m"][:2]
    tx, ty = objects["tray"]["pos_m"][:2]
    move(x, y, 0.16)
    move(x, y, block["top_z_m"] * 0.8)
    grip = call("set_gripper", state="close", force_limit=20.0)
    if not grip.get("sustained_contact") or grip["grasp_state"]["object_id"] != "red_cube":
        raise PluginError("Unconfirmed grasp")
    move(x, y, 0.18)
    move(tx, ty, 0.18)
    move(tx, ty, block["top_z_m"] * 0.8 + objects["tray"]["top_z_m"] + 0.01)
    call("set_gripper", state="open", force_limit=20.0)
    move(tx, ty, 0.18)


def trial(root: Path, layout: Layout, *, llm: bool, max_turns: int) -> Row:
    if not ensure_vault(root):
        raise ConfigError("Fresh trial space required")
    for group in ("experience", "memory"):
        for note in (root / group).rglob("*.md"):
            note.unlink()
    row: Row = dict(layout=asdict(layout), physical_pass=None, passed=False, status="unverified")
    with ExitStack() as stack:
        world = stack.enter_context(closing(SharedMuJoCoWorld.from_xml_string(scene(layout))))
        b = MuJoCoVX300SBackend(shared_world=world)
        try:
            rt = SomiRuntime.build(
                space_dir=root,
                body="vx300s",
                backend_override=b,
                vision=True,
                brain_mode="required" if llm else "disabled",
                include_task_hints=False,
                max_turns=max_turns,
                dotenv_path=env_file(),
            )
        except BaseException:
            b.close()
            raise
        stack.callback(rt.close)
        if "get_scene_objects" in {tool.name for tool in rt.registry.list_tools()}:
            raise ConfigError("Simulation state exposed")
        with rt.identity.run() as ids, rt.arbiter.task_context(ids.task_id, ids.run_id):
            row["ids"] = ids.model_dump()
            try:
                if llm:
                    assert rt.brain is not None
                    row["model"] = rt.brain_config.model if rt.brain_config else None
                    result = rt.brain.run(TASK, save_experience=False)
                    row.update(
                        claim=read_claim(result.reply) if result.completed else None,
                        termination="turn_limit"
                        if not result.completed
                        else ("reply" if result.reply.strip() else "empty_reply"),
                        turns=result.turns,
                        tool_calls=len(result.tool_calls),
                        completed=result.completed and bool(result.reply.strip()),
                    )
                else:
                    visual_control(rt)
                    row.update(completed=True, termination="script")
            except Exception as exc:
                if llm:
                    row.update(error=type(exc).__name__, termination="error")
                    return row
                if not isinstance(exc, SomiError):
                    raise
                row.update(error=type(exc).__name__, completed=False, termination="error")
            if rt.arbiter.human_active:
                row.update(error="takeover", termination="interrupted")
                return row
            try:
                evidence = measure(b)
            except SomiError as exc:
                row["error"] = type(exc).__name__
                return row
            row["evidence"] = evidence
            row["physical_pass"] = evidence["passed"]
            row["false_success"] = not row["physical_pass"] if row.get("claim") is True else None
            row["passed"] = row["completed"] and row["physical_pass"]
            row["status"] = "passed" if row["passed"] else "failed"
    return row


def run(
    *,
    output: Path,
    runs: int,
    seed: int,
    fixed: bool,
    llm: bool,
    compare: bool,
    max_turns: int,
    compact_history: bool = False,
    **_: Any,
) -> int:
    if compare or compact_history:
        raise ConfigError("Generalization does not support comparison or history compression")
    output.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(prefix="generalization-", dir=output))
    path = root / "report.json"
    print(f"Report / 报告  {path}", flush=True)
    rows: list[Row] = []

    def save(pending: Row | None) -> None:
        data = dict(
            protocol="generalization/v1",
            planned=runs,
            seed=seed,
            fixed=fixed,
            body="vx300s",
            mode="model" if llm else "visual_script",
            mujoco=mujoco.__version__,
            task=TASK,
            max_turns=max_turns if llm else None,
            rows=rows,
            pending=pending,
            summary=dict(
                passes=sum(r["passed"] for r in rows),
                physical_passes=sum(r["physical_pass"] is True for r in rows),
                false_successes=sum(r.get("false_success") is True for r in rows),
                unknown=sum(r["physical_pass"] is None for r in rows),
            ),
        )
        atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False))

    for i in range(seed, seed + runs):
        layout = Layout() if fixed else layout_for(i)
        save(dict(seed=i, layout=asdict(layout)))
        row = trial(root / str(i), layout, llm=llm, max_turns=max_turns)
        rows.append(dict(row, seed=i))
        save(None)
        print(i, row["status"], row.get("error", ""), flush=True)
        if row["status"] == "unverified":
            return 1
    return 0 if all(r["passed"] for r in rows) else 1
