"""Seeded VX300S visual pick and place. Only the fixture and judge access simulation state."""

from __future__ import annotations

import json
import math
import random
import xml.etree.ElementTree as ET
from collections import Counter
from contextlib import ExitStack, closing
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from tempfile import mkdtemp
from typing import Any

import mujoco

from somi.contracts.brain import Brain, BrainConfig, BrainContext, BrainFactory
from somi.contracts.knowledge import TopicDocument
from somi.core.errors import ConfigError, PluginError, SomiError
from somi.core.runtime.assembly import SomiRuntime
from somi.core.workspace.files import atomic_write
from somi.core.workspace.paths import ensure_vault, env_file
from somi.plugins.brains.factory import build_brain
from somi.plugins.demos.claims import classify_claim
from somi.plugins.demos.manipulation import measure
from somi.plugins.drivers.mujoco_vx300s.driver import MuJoCoVX300SBackend
from somi.plugins.drivers.mujoco_vx300s.model import VX300S_VENDOR_XML, _build_vx300s_tabletop_xml
from somi.plugins.simulators.mujoco.world import SharedMuJoCoWorld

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


PAIR_TASK = TASK + " 执行前检索抓取经验（grasping），若为空则自主规划。"


def reviewed_notes(space: Path) -> str:
    path = space / "experience" / "grasping.md"
    if path.is_file():
        doc = TopicDocument.from_markdown(path.read_text(encoding="utf-8"))
        entries = [
            e
            for e in doc.entries
            if e.human_approved
            and e.status in ("reviewed", "verified")
            and e.task_kind == "pick_place"
            and e.object_shape == "cube"
            and e.scope in ("universal", "sim_vx300s_v1")
        ]
        if entries and doc.topic == "grasping":
            return TopicDocument("grasping", "grasping", entries).to_markdown()
    raise ConfigError("No applicable reviewed grasping entries / 需要已审 pick_place + cube 经验")


def pair_summary(rows: list[Row]) -> Row:
    pairs: dict[int, Row] = {}
    for row in rows:
        pairs.setdefault(row["seed"], {})[row["group"]] = row["physical_pass"]
    counts = dict(reviewed_only=0, blank_only=0, both_pass=0, both_fail=0, incomplete=0)
    for pair in pairs.values():
        a, b = pair.get("blank"), pair.get("reviewed")
        if a is None or b is None:
            counts["incomplete"] += 1
        elif a == b:
            counts["both_pass" if a else "both_fail"] += 1
        else:
            counts["reviewed_only" if b else "blank_only"] += 1
    return counts


def grasp_signals(calls: list[Row]) -> Row:
    """Only report directly observed events. Never retain tool arguments or raw replies."""
    attempts = confirmed = warnings = 0
    for call in calls:
        payload = call["payload"]
        if not payload.get("ok"):
            continue
        result = payload.get("result")
        if not isinstance(result, dict):
            continue
        if call["tool"] == "set_gripper" and result.get("state") == "close":
            attempts += 1
            if (
                result.get("sustained_contact")
                and (result.get("grasp_state") or {}).get("object_id") == "red_cube"
            ):
                confirmed += 1
        if (result.get("execution_feedback") or {}).get("requires_reassessment"):
            warnings += 1
    return dict(close_attempts=attempts, confirmed_grasps=confirmed, reassessments=warnings)


def post_release_checks(calls: list[Row]) -> Row:
    released = empty = observed = near = False
    for c in calls:
        name = c["tool"]
        payload = c["payload"]
        out = payload.get("result") if payload.get("ok") else None
        if name == "set_gripper":
            released = isinstance(out, dict) and out.get("state") == "open"
            empty = observed = near = False
        elif name in ("move_to_pose", "move_home", "stop_motion"):
            empty = observed = near = False
        elif released and isinstance(out, dict):
            if name == "get_body_state":
                grip = out.get("gripper", out)
                empty = (
                    isinstance(grip, dict)
                    and "holding_object" in grip
                    and grip["holding_object"] is None
                )
            elif name == "detect_objects_vision":
                objects = out.get("objects") or {}
                observed = "red_cube" in objects and "tray" in objects
                # Inscribed 100 mm radius less the largest cube half-diagonal (~40 mm).
                # This screens horizontal placement only, not support or stability.
                near = False
                if observed:
                    try:
                        a, b = (objects[key]["pos_m"][:2] for key in ("red_cube", "tray"))
                        near = len(a) == len(b) == 2 and math.dist(a, b) <= 0.060
                    except (TypeError, KeyError, ValueError):
                        near = False
    return dict(released=released, empty_gripper=empty, visible_pair=observed, near_center=near)


def review_factory(row: Row, max_turns: int) -> BrainFactory:
    config = replace(BrainConfig.from_env(env_file()), max_turns=max_turns)
    row["model"] = config.model
    row["regrasp_reminders"] = 0
    seen = 1

    def action_review(calls: list[Row]) -> str | None:
        nonlocal seen
        count = grasp_signals(calls)["confirmed_grasps"]
        if count <= seen:
            return None
        seen = count
        row["regrasp_reminders"] += 1
        return "已多次确认抓住目标。请核对当前持物与观测，确认是否有新证据需要再次抓取。"

    def reply_review(calls: list[Row], text: str) -> str | None:
        claim, kind = classify_claim(text)
        if kind in ("empty", "invalid") or (claim and not all(post_release_checks(calls).values())):
            row["initial_claim"] = claim
            row["initial_claim_kind"] = kind
            return (
                "只复核终答，不再调用工具。依据释放后最新的持物、物体和托盘观测判断是否完成。"
                '证据不足时回答 {"goal":null}，否则只输出 {"goal":true} 或 {"goal":false}。'
            )
        return None

    def factory(ctx: BrainContext) -> Brain:
        brain = build_brain(
            replace(
                ctx, config=replace(config, action_review=action_review, reply_review=reply_review)
            )
        )
        assert brain is not None
        return brain

    return factory


def review_candidates(rows: list[Row]) -> list[Row]:
    """Report-only hypotheses, never written into a robot's active knowledge."""
    lessons = {
        "grasp": "闭合后检查目标身份和持续接触，未确认时重新观测抓取位置。",
        "containment": "放置前复测托盘边界和物体投影，确认整个底面都在盘内。",
        "stability": "松爪撤离后连续复测物体运动，再判断是否稳定。",
        "claim": "报告成功前复核放置证据，无法确认时将 goal 标为 null。",
    }
    cases: dict[str, list[Row]] = {}
    for row in rows:
        if row["physical_pass"] is not False:
            continue
        checks = row["evidence"]["failures"]
        signals = row.get("signals", {})
        reasons = []
        if signals.get("close_attempts") and signals.get("confirmed_grasps") == 0:
            reasons.append("grasp")
        elif signals.get("confirmed_grasps") and "containment" in checks:
            reasons.append("containment")
        if "linear_stability" in checks or "angular_stability" in checks:
            reasons.append("stability")
        if row.get("false_success"):
            reasons.append("claim")
        for reason in reasons:
            cases.setdefault(reason, []).append(dict(seed=row["seed"], group=row["group"]))
    return [
        dict(reason=k, lesson=lessons[k], cases=v, status="hypothesis") for k, v in cases.items()
    ]


def trial(
    root: Path, layout: Layout, *, llm: bool, max_turns: int, notes: str = "", task: str = TASK
) -> Row:
    if not ensure_vault(root):
        raise ConfigError("Fresh trial space required")
    for group in ("experience", "memory"):
        for note in (root / group).rglob("*.md"):
            note.unlink()
    if notes:
        (root / "experience" / "grasping.md").write_text(notes, encoding="utf-8")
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
                brain_factory=review_factory(row, max_turns) if llm else None,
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
                    result = rt.brain.run(task, save_experience=False)
                    row["post_release_checks"] = post_release_checks(result.tool_calls)
                    row["signals"] = grasp_signals(result.tool_calls)
                    queries = [
                        c
                        for c in result.tool_calls
                        if c["tool"] in ("read_experience", "search_experience")
                    ]
                    row["experience_queries"] = len(queries)
                    row["retrieved"] = [
                        dict(entry_id=e.get("entry_id"), revision=e.get("revision"))
                        for c in queries
                        for data in [c["payload"].get("result", {})]
                        for e in data.get("entries", data.get("matches", []))
                        if e.get("topic") == "grasping"
                    ]
                    claim, claim_kind = (
                        classify_claim(result.reply) if result.completed else (None, "turn_limit")
                    )
                    row.update(
                        claim=claim,
                        claim_kind=claim_kind,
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


def summarize(rows: list[Row], *, llm: bool) -> Row:
    """Count only measured outcomes in the claim comparison."""
    measured = [r for r in rows if r["physical_pass"] is not None]
    stats: Row = dict(
        passes=sum(r["passed"] for r in rows),
        physical_passes=sum(r["physical_pass"] is True for r in measured),
        physical_failures=sum(r["physical_pass"] is False for r in measured),
        unknown=len(rows) - len(measured),
        failed_checks=dict(
            Counter(check for r in measured for check in r.get("evidence", {}).get("failures", []))
        ),
        terminations={},
    )
    for row in rows:
        reason = row["termination"]
        counts = stats["terminations"]
        counts[reason] = counts.get(reason, 0) + 1
    if llm:
        claims = [r for r in measured if type(r.get("claim")) is bool]
        stats.update(
            success_without_checks=sum(
                r.get("claim") is True
                and not all(
                    r.get("post_release_checks", {}).get(k)
                    for k in ("released", "empty_gripper", "visible_pair", "near_center")
                )
                for r in rows
            ),
            reply_reviews=sum("initial_claim_kind" in r for r in rows),
            regrasp_reminders=sum(r.get("regrasp_reminders", 0) for r in rows),
            initial_false_successes=sum(
                r.get("initial_claim") is True and r["physical_pass"] is False for r in measured
            ),
            replies=sum(r.get("completed") is True for r in rows),
            claim_kinds=dict(Counter(r["claim_kind"] for r in rows if "claim_kind" in r)),
            verified_claims=len(claims),
            success_claims_measured=sum(r["claim"] is True for r in claims),
            false_successes=sum(r["claim"] and not r["physical_pass"] for r in claims),
            false_failures=sum(not r["claim"] and r["physical_pass"] for r in claims),
            measured_without_claim=len(measured) - len(claims),
        )
    return stats


def run(
    *,
    output: Path,
    runs: int,
    seed: int,
    fixed: bool,
    llm: bool,
    compare: bool,
    max_turns: int,
    space: Path | None = None,
    compact_history: bool = False,
    **_: Any,
) -> int:
    if compact_history:
        raise ConfigError("History compression unavailable")
    if compare and (not llm or space is None):
        raise ConfigError("Comparison requires a model and a source space")
    notes = reviewed_notes(space) if compare and space is not None else ""
    task = PAIR_TASK if compare else TASK
    output.mkdir(parents=True, exist_ok=True)
    root = Path(mkdtemp(prefix="generalization-", dir=output))
    path = root / "report.json"
    print(f"Report / 报告  {path}", flush=True)
    rows: list[Row] = []

    layouts = {i: Layout() if fixed else layout_for(i) for i in range(seed, seed + runs)}
    schedule: list[Row] = []
    for i, layout in layouts.items():
        groups = ["blank", "reviewed"] if compare else ["blank" if llm else "script"]
        if (i - seed) % 2:
            groups.reverse()
        schedule.extend(dict(seed=i, group=g, layout=asdict(layout)) for g in groups)
    atomic_write(root / "schedule.json", json.dumps(schedule, indent=2, allow_nan=False))

    def save(pending: Row | None) -> None:
        data = dict(
            protocol="generalization/v2",
            planned=runs * (2 if compare else 1),
            compare=compare,
            seed=seed,
            fixed=fixed,
            body="vx300s",
            mode="model" if llm else "visual_script",
            mujoco=mujoco.__version__,
            task=task,
            max_turns=max_turns if llm else None,
            rows=rows,
            pending=pending,
            summary=summarize(rows, llm=llm),
        )
        if llm:
            data["review_candidates"] = review_candidates(rows)
        if compare:
            data["summary"]["physical_pairs"] = pair_summary(rows)
            data["summary"]["reviewed_with_hits"] = sum(
                bool(r.get("retrieved")) for r in rows if r["group"] == "reviewed"
            )
        atomic_write(path, json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False))

    for case in schedule:
        i, group = case["seed"], case["group"]
        save(case)
        row = trial(
            root / f"{i}-{group}",
            layouts[i],
            llm=llm,
            max_turns=max_turns,
            task=task,
            notes=notes if group == "reviewed" else "",
        )
        rows.append(dict(row, seed=i, group=group))
        save(None)
        print(i, group, row["status"], row.get("error", ""), flush=True)
        if row["status"] == "unverified":
            return 1
    from somi.core.extensions.catalog import PluginCatalog

    try:
        with PluginCatalog.discover().open_service("sleep", root) as host:
            if host.provider.enabled():
                print("Offline review / 离线复盘", host.provider.review(path))
    except (OSError, SomiError) as exc:
        print("Review skipped / 跳过复盘", type(exc).__name__)
    return 0 if all(r["passed"] for r in rows) else 1
