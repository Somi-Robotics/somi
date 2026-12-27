"""Isolated, paired trials for the dual handover scene."""

from __future__ import annotations

import json
import math
import random
import time
from collections import Counter
from contextlib import redirect_stdout
from dataclasses import asdict, replace
from pathlib import Path
from statistics import mean
from tempfile import mkdtemp
from typing import Any

import mujoco

from somi import __version__
from somi.contracts.brain import BrainConfig
from somi.contracts.evaluation import Evaluation, Evaluator, TaskOutcome, require_all
from somi.contracts.knowledge import TopicDocument
from somi.core.errors import ConfigError, SomiError
from somi.core.files import atomic_write
from somi.core.identity import RunIds
from somi.core.memory.experience_engine import ExperienceEngine
from somi.core.runtime import ensure_vault
from somi.core.tasks import Task
from somi.core.workspace import env_file
from somi.plugins.demos.completion import confirmation_trace, report_reason
from somi.plugins.demos.handover import run_scripted_handover
from somi.plugins.demos.handover_score import HandoverJudge
from somi.plugins.scenes.dual_handover import (
    DualVX300SSession,
    HandoverLayout,
    build_dual_vx300s_runtimes,
    handover_session,
)

PROTOCOL = "dual_handover/v3"
TASK = (
    "把左侧的大红色方块在空中直接接力给右臂，并整齐放到右侧绿色托盘上。"
    "终答请仅输出 JSON，goal 的值为 true、false 或 null（无法确认）。"
)
ARMS = ("arm_left", "arm_right")
Row = dict[str, Any]


def layout_for(seed: int) -> HandoverLayout:
    rng = random.Random(seed)

    def jitter(p: tuple[float, float, float]) -> tuple[float, float, float]:
        return p[0] + rng.uniform(-0.015, 0.015), p[1] + rng.uniform(-0.015, 0.015), p[2]

    base = HandoverLayout()
    return HandoverLayout(
        jitter(base.cube),
        jitter(base.tray),
        math.radians(rng.uniform(-15, 15)),
        math.radians(rng.uniform(-15, 15)),
    )


def snapshot(space: Path) -> dict[Path, str]:
    docs: dict[Path, TopicDocument] = {}
    for arm in ARMS:
        source = space / "scenes" / "dual_handover" / arm
        engine = ExperienceEngine(source, embodiment_id="sim_vx300s_v1")
        for topic, entry in engine.list_all_entries():
            if entry.human_approved and entry.status in ("reviewed", "verified"):
                key = Path(arm) / "experience" / (topic + ".md")
                docs.setdefault(key, TopicDocument(topic, topic)).entries.append(entry)
    return {path: doc.to_markdown() for path, doc in docs.items()}


def prepare(root: Path, notes: dict[Path, str]) -> None:
    for arm in ARMS:
        if not ensure_vault(root / arm):
            raise ConfigError("Benchmark requires a fresh trial directory")
        for path in (root / arm / "experience").rglob("*.md"):
            path.unlink()  # Only the template files just created in the new trial.
    for rel, content in notes.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")


def coordinate(pair: DualVX300SSession, config: BrainConfig, row: Row) -> None:
    from openai import OpenAI

    usage: dict[int, int] = {}
    metrics: dict[int, Row] = {}
    row["context_by_turn"] = metrics
    row["retrieved_experience"] = []

    def event(kind: str, data: Row) -> None:
        if kind in ("turn", "usage"):
            metrics.setdefault(data["turn"], {}).update(data)
        if kind == "turn":
            row["turns"] = data["turn"]
        elif kind == "finalize":
            row["finalization"] = dict(data)
        elif kind == "usage" and "total_tokens" in data:
            usage[data["turn"]] = data["total_tokens"]
        elif kind == "tool":
            row["tool_calls"] += 1
            if data["tool"].endswith(("__search_experience", "__read_experience")):
                row["experience_queries"] += 1
                result = data["payload"].get("result", {})
                for entry in result.get("matches", result.get("entries", [])):
                    row["retrieved_experience"].append(
                        dict(
                            turn=data["turn"],
                            call=row["tool_calls"],
                            tool=data["tool"],
                            topic=entry.get("topic"),
                            entry_id=entry.get("entry_id"),
                            revision=entry.get("revision"),
                        )
                    )

    with OpenAI(api_key=config.api_key, base_url=config.base_url, max_retries=0) as client:
        session = handover_session(
            pair, replace(config, report_policy=report_reason), client=client
        )
        assert session.brain is not None
        token = session.token
        try:
            with session.task(RunIds.model_validate(row["ids"]), token):
                result = session.brain.run(
                    row.get("instruction", TASK), token=token, on_event=event
                )
            trace = confirmation_trace(result.tool_calls)
            row["handover_confirmation"] = trace
            row["retrieved_before_close"] = [
                item
                for item in row["retrieved_experience"]
                if trace["close"]
                and item["call"] < trace["close"]
                and item["tool"].startswith("arm_right__")
                and item["topic"] == "grasping"
                and [item["entry_id"], item["revision"]] in row["reviewed_grasps"]
            ]
            row["model_completed"] = result.completed
            if not result.completed and "finalization" in row:
                row["termination"] = "error"
                row["error"] = "unexpected_tool_during_final_response"
            elif not result.completed:
                row["termination"] = "turn_limit"
            else:
                row["termination"] = "reply" if result.reply.strip() else "empty_reply"
            if row["termination"] == "reply":
                row["model_claim"] = read_claim(result.reply)
            row["turns"] = result.turns
        finally:
            if usage and len(usage) == row["turns"]:
                row["tokens"] = sum(usage.values())


def read_claim(reply: str) -> bool | None:
    """No inference from prose. Never persist raw provider text."""
    try:
        data = json.loads(reply, object_pairs_hook=list)
    except (ValueError, RecursionError):
        return None
    if isinstance(data, list) and len(data) == 1 and isinstance(data[0], tuple):
        key, value = data[0]
        if key == "goal" and type(value) is bool:
            return value
    return None


def sensor_verdict(pair: DualVX300SSession, ids: RunIds) -> tuple[bool | None, str]:
    """Read-only checks before the privileged judge advances simulation time."""
    from contextlib import ExitStack
    from uuid import uuid4

    with ExitStack() as stack:
        for member in (pair.arm_left, pair.arm_right):
            stack.enter_context(member.arbiter.task_context(ids.task_id, ids.run_id))

        def sample(tool: str, **args: Any) -> Row:
            return pair.router.dispatch(
                tool,
                args,
                actor="observer",
                task_id=ids.task_id,
                bound_run_id=ids.run_id,
                action_id=uuid4().hex,
            )

        for arm in ARMS:
            if sample(arm + "__get_body_state")["gripper"]["holding_object"] == "red_cube":
                return False, "still_gripped"
        objects = sample("arm_right__detect_objects_vision", camera="top_cam")["objects"]
        if "red_cube" not in objects or "tray" not in objects:
            return None, "incomplete_view"
        distance = math.dist(objects["red_cube"]["pos_m"][:2], objects["tray"]["pos_m"][:2])
        if distance > 0.06:
            return False, "visually_off_center"
        return None, "support_and_stability_unconfirmed"


def trial(
    root: Path,
    layout: HandoverLayout,
    config: BrainConfig | None,
    notes: dict[Path, str],
    *,
    evaluator: Evaluator | None = require_all,
    instruction: str | None = None,
) -> Row:
    prepare(root, notes)
    grasp_notes = notes.get(Path("arm_right/experience/grasping.md"))
    row: Row = dict(
        instruction=instruction or TASK,
        reviewed_grasps=[
            [entry.entry_id, entry.revision]
            for entry in TopicDocument.from_markdown(grasp_notes).entries
            if entry.human_approved and entry.status in ("reviewed", "verified")
        ]
        if grasp_notes
        else [],
        layout=asdict(layout),
        turns=0,
        tokens=None,
        tool_calls=0,
        experience_queries=0,
        model_completed=None,
        model_claim=None,
        termination="error" if config else "script",
        physical_pass=False,
        failed=[],
        passed=False,
    )
    start = time.monotonic()
    pair = build_dual_vx300s_runtimes(root, layout=layout)
    try:
        ids = RunIds(robot_id="coordinator", world_id=pair.router.world_id)
        row["ids"] = ids.model_dump()
        task = Task(root / "audit", ids)
        judge = HandoverJudge(pair.world)
        pair.world.tick_observer = judge.observe
        try:
            if config:
                coordinate(pair, config, row)
            else:
                with (root / "script.log").open("w", encoding="utf-8") as log, redirect_stdout(log):
                    run_scripted_handover(pair, task_id=ids.task_id, journal=task)
        except Exception as exc:
            # Provider exception text may include credentials. Keep only its type.
            row["termination"] = "error"
            row["error"] = type(exc).__name__
            if not config:
                row["detail"] = exc.message if isinstance(exc, SomiError) else str(exc)
        robot = None
        reason = "interrupted"
        if row["termination"] != "error":
            try:
                robot, reason = sensor_verdict(pair, ids)
            except Exception:
                reason = "observation_unavailable"
        row.update(judge.score(evaluator))
        actions = tuple(
            dict.fromkeys(
                event.action_id
                for arm in (pair.arm_left, pair.arm_right)
                for event in arm.audit.read_all()
                if event.task_id == ids.task_id and event.run_id == ids.run_id and event.action_id
            )
        )
        outcome = TaskOutcome(
            PROTOCOL,
            row["termination"],
            row["model_claim"],
            robot,
            Evaluation(row["evaluation"], tuple(row["failed"])),
            reason,
            actions,
        )
        row["outcome"] = asdict(outcome)
        row["false_success"] = outcome.false_success
        if task.state == "running":
            task.finish(
                outcome.verdict,
                model=outcome.claim,
                robot=outcome.robot,
                evidence={
                    "outcome": row["outcome"],
                    "checks": row["checks"],
                    "ticks": row["grip_ticks"],
                    "error": row.get("error"),
                },
            )
        row["task_state"] = task.state
        for checkpoint in task.history():
            if checkpoint.get("event") == "grasp_plan":
                row["grasp_plan"] = checkpoint["evidence"]
        if "error" in row:
            row["failed"].append(row["error"])
        if outcome.termination in ("empty_reply", "turn_limit"):
            row["failed"].append(outcome.termination)
        row["passed"] = outcome.passed
        row["status"] = (
            "unverified"
            if row["physical_pass"] is None
            else ("passed" if row["passed"] else "failed")
        )
        row["ticks"] = pair.world.tick
        row["elapsed_s"] = round(time.monotonic() - start, 3)
        return row
    finally:
        pair.close()


def summary(rows: list[Row]) -> Row:
    result: Row = {}
    for group in sorted({r["group"] for r in rows}):
        batch = [r for r in rows if r["group"] == group]
        verified = [r for r in batch if r["physical_pass"] is not None]
        placed = [r["xy_mm"] for r in verified if r["checks"]["on_tray"]]
        claims = [r["false_success"] for r in batch if r.get("false_success") is not None]
        result[group] = dict(
            goal_rate=mean(r["physical_pass"] is True for r in batch),
            process_rate=mean(r["passed"] for r in batch),
            unknown_rate=1 - len(verified) / len(batch),
            verified_runs=len(verified),
            retrieved_before_close=sum(bool(r.get("retrieved_before_close")) for r in batch),
            confirmed_before_release=sum(
                r.get("handover_confirmation", {}).get("confirmed") is True for r in batch
            ),
            physical_without_reply=sum(
                r["physical_pass"] is True and r.get("model_completed") is False for r in batch
            ),
            judged_success_claims=len(claims),
            false_success_count=sum(claims),
            false_success_rate=mean(claims) if claims else None,
            unjudged_success_claims=sum(
                r.get("model_claim") is True and r["physical_pass"] is None for r in batch
            ),
            placed_xy_mean_mm=mean(placed) if placed else None,
            passes=sum(r["passed"] for r in batch),
            runs=len(batch),
            unverified=len(batch) - len(verified),
            success_rate=mean(r["passed"] for r in verified) if verified else None,
            physical_rate=mean(r["physical_pass"] for r in verified) if verified else None,
            failures=dict(Counter(reason for r in verified for reason in r["failed"])),
            unverified_reasons=dict(
                Counter(
                    reason for r in batch if r["physical_pass"] is None for reason in r["failed"]
                )
            ),
            averages={
                k: mean(r[k] for r in batch) if all(r[k] is not None for r in batch) else None
                for k in ("elapsed_s", "turns", "tokens", "xy_mm", "yaw_deg", "experience_queries")
            },
        )
    if "reviewed" in result and "blank" in result:
        pairs = {
            g: {r["seed"]: r for r in rows if r["group"] == g and r["physical_pass"] is not None}
            for g in ("blank", "reviewed")
        }
        seeds = {
            k
            for k in pairs["blank"].keys() & pairs["reviewed"].keys()
            if pairs["blank"][k].get("layout") == pairs["reviewed"][k].get("layout")
            and pairs["blank"][k].get("instruction") == pairs["reviewed"][k].get("instruction")
            and all(pairs[g][k].get("termination") != "error" for g in pairs)
        }
        physical = [
            int(pairs["reviewed"][k]["physical_pass"]) - int(pairs["blank"][k]["physical_pass"])
            for k in seeds
        ]
        changed = [
            k
            for k in seeds
            if pairs["reviewed"][k].get("retrieved_before_close")
            and pairs["reviewed"][k].get("handover_confirmation", {}).get("confirmed") is True
            and pairs["blank"][k].get("handover_confirmation", {}).get("confirmed") is False
        ]
        differences = [
            int(pairs["reviewed"][k]["passed"]) - int(pairs["blank"][k]["passed"]) for k in seeds
        ]
        result["paired"] = dict(
            count=len(seeds),
            excluded=len({r["seed"] for r in rows}) - len(seeds),
            physical_improved=physical.count(1),
            physical_regressed=physical.count(-1),
            new_confirmation_after_retrieval=sorted(changed),
            improved=differences.count(1),
            regressed=differences.count(-1),
            unchanged=differences.count(0),
        )
    return result


def run_benchmark(
    *,
    runs: int,
    seed: int,
    fixed: bool,
    llm: bool,
    compare: bool,
    max_turns: int,
    space: Path,
    output: Path,
    compact_history: bool = False,
) -> int:
    notes = snapshot(space) if compare else {}
    if compare and not notes:
        raise ConfigError("No approved experience / 双臂空间暂无人工审核通过的经验，未发起调用")
    config = (
        replace(
            BrainConfig.from_env(env_file()),
            max_turns=max_turns,
            collect_usage=True,
            compact_history=compact_history,
        )
        if llm
        else None
    )
    output = output.expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    directory = Path(mkdtemp(prefix="handover-", dir=output))
    print(f"Report / 报告  {directory}/report.json", flush=True)
    rows: list[Row] = []
    instruction = TASK
    if compare:
        instruction += " 执行前检索双方的抓取经验（grasping），若为空则自主规划。"
    report = dict(
        protocol=PROTOCOL,
        compact_history=compact_history,
        somi=__version__,
        mujoco=mujoco.__version__,
        model=config.model if config else None,
        task=instruction if config else None,
        max_turns=max_turns,
        seed=seed,
        fixed=fixed,
        runs=runs,
        compare=compare,
        trials=rows,
    )
    for i in range(runs):
        layout = HandoverLayout() if fixed else layout_for(seed + i)
        groups = ["blank", "reviewed"] if compare else ["blank" if llm else "script"]
        if i % 2:
            groups.reverse()
        for group in groups:
            case = f"{seed + i}-{group}"
            atomic_write(
                directory / "report.json",
                json.dumps(
                    dict(
                        report,
                        summary=summary(rows),
                        pending=dict(case=case, seed=seed + i, group=group),
                    ),
                    ensure_ascii=False,
                    indent=2,
                ),
            )
            row = trial(
                directory / case,
                layout,
                config,
                notes if group == "reviewed" else {},
                instruction=instruction,
            )
            row.update(group=group, seed=seed + i, case=case)
            rows.append(row)
            stats = summary(rows)
            atomic_write(
                directory / "report.json",
                json.dumps(
                    dict(report, summary=stats), ensure_ascii=False, indent=2, allow_nan=False
                )
                + "\n",
            )
            print(
                case,
                "UNVERIFIED"
                if row["status"] == "unverified"
                else ("PASS" if row["passed"] else "FAIL"),
                row["failed"],
                f"xy={row['xy_mm']:.2f} mm yaw={row['yaw_deg']:.2f} deg",
                flush=True,
            )
            if config and "error" in row:
                print("Model run interrupted / 模型运行异常，停止后续调用")
                return 1
    print(json.dumps(summary(rows), indent=2))
    return 0 if all(r["passed"] for r in rows) else 1
