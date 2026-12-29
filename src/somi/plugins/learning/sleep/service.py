"""Bounded local review of closed generalization fixtures. No model or robot clients."""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from somi.core.audit.logger import AuditEvent
from somi.core.errors import ConfigError
from somi.core.workspace.files import atomic_write
from somi.core.workspace.paths import home

RULES = "sleep/offline-v1"
LIMIT = 16 * 1024 * 1024


def setting() -> Path:
    return home() / "sleep" / "offline.enabled"


def enabled() -> bool:
    flag = setting()
    return (
        os.getenv("SOMI_SLEEP", "on").lower() in {"on", "1", "true"}
        and flag.is_file()
        and not flag.is_symlink()
        and flag.stat().st_size == 3
        and flag.read_bytes() == b"on\n"
    )


def switch(on: bool, idle_after: int = 0) -> None:
    flag = setting()
    if on:
        flag.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if idle_after:
            atomic_write(flag.with_name("wake"), "wake\n")
            atomic_write(idle_flag(), str(idle_after))
        else:
            idle_flag().unlink(missing_ok=True)
        atomic_write(flag, "on\n")
    else:
        flag.unlink(missing_ok=True)
        idle_flag().unlink(missing_ok=True)


def check() -> None:
    if not enabled():
        raise ConfigError("Sleep disabled / 睡眠复盘已关闭")


def review(source: Path) -> Path:
    check()
    path = (source / "report.json" if source.is_dir() else source).resolve()
    remaining = LIMIT

    def read(p: Path) -> bytes:
        nonlocal remaining
        check()
        if not p.is_file() or p.resolve().parent != p.parent or p.is_symlink():
            raise ConfigError("Missing or linked evidence / 缺少原始审计或路径为链接")
        with p.open("rb") as stream:
            content = stream.read(remaining + 1)
        remaining -= len(content)
        if remaining < 0:
            raise ConfigError("Offline review exceeds 16 MiB")
        return content

    try:
        raw = read(path)
        report = json.loads(raw)
        rows = report["rows"]
        if (
            report["protocol"] not in ("generalization/v1", "generalization/v2")
            or report["pending"] is not None
            or not isinstance(rows, list)
            or not 0 < len(rows) == report["planned"] <= 256
        ):
            raise ConfigError("Requires a finished single-arm benchmark / 需要已结束的单臂实验")
        results = []
        seen = set()
        for row in rows:
            seed, group, ids = row["seed"], row["group"], row["ids"]
            key = (ids["task_id"], ids["run_id"])
            if (
                type(seed) is not int
                or group not in ("blank", "reviewed", "script")
                or not all(isinstance(k, str) and k for k in key)
                or key in seen
                or type(row["physical_pass"]) is not bool
                or row["status"] not in ("passed", "failed")
            ):
                raise ConfigError("Unverified or duplicate trial / 记录未判分或重复")
            seen.add(key)
            case = f"{seed}-{group}"
            audit = path.parent / case / "audit" / "session.jsonl"
            stats = analyze(read(audit), key)
            results.append(
                dict(
                    case=case,
                    task_id=key[0],
                    run_id=key[1],
                    physical_pass=row["physical_pass"],
                    **stats,
                )
            )
        if read_again_changed(path, raw):
            raise ConfigError("Report changed during review")
    except (ValueError, TypeError, KeyError, RecursionError) as exc:
        raise ConfigError("Invalid report or audit / 无效实验或审计记录") from exc
    check()
    target = setting().parent / "reviews" / (hashlib.sha256(raw).hexdigest() + ".json")
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = dict(
        protocol=RULES,
        source=path.name,
        runs=results,
        repeated_closes=sum(r["closes"] > 1 for r in results),
        failures=sum(not r["physical_pass"] for r in results),
        review_only=True,
    )
    text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    if (
        not target.is_file()
        or target.is_symlink()
        or target.stat().st_size != len(text.encode())
        or target.read_text(encoding="utf-8") != text
    ):
        check()
        atomic_write(target, text)
    return target


def read_again_changed(path: Path, raw: bytes) -> bool:
    with path.open("rb") as f:
        return f.read(len(raw) + 1) != raw


def analyze(
    content: bytes, key: tuple[str, str], cancelled: Callable[[], bool] | None = None
) -> dict[str, Any]:
    seen: set[str] = set()
    calls = closes = errors = rejected = interventions = missing = duplicates = 0
    same_view = streak = retries = 0
    previous = None
    failed: set[str] = set()
    evidence_lines: list[int] = []
    for n, line in enumerate(content.splitlines()):
        if n % 128 == 0:
            if cancelled and cancelled():
                raise ConfigError("Review cancelled")
            check()
        event = AuditEvent.model_validate_json(line)
        if (event.task_id, event.run_id) != key:
            raise ConfigError("Mismatched audit / 审计任务不匹配")
        if event.event_type == "guard_reject":
            rejected += 1
            previous = None
        elif event.event_type in ("human_takeover", "estop", "peer_pause"):
            interventions += 1
            previous = None
        elif event.event_type == "tool_call":
            if not event.action_id:
                missing += 1
                continue
            if event.action_id in seen:
                duplicates += 1
                continue
            seen.add(event.action_id)
            calls += 1
            errors += event.outcome != "ok"
            if event.tool and event.outcome == "error":
                failed.add(event.tool)
            elif event.tool in failed and event.outcome == "ok":
                retries += 1
                failed.discard(event.tool)
            camera = event.args.get("camera")
            if (
                event.tool == "detect_objects_vision"
                and isinstance(camera, str)
                and camera
                and event.outcome == "ok"
            ):
                streak = streak + 1 if previous == camera else 1
                previous = camera
                same_view = max(same_view, streak)
            else:
                previous = None
            closing = (
                event.tool == "set_gripper"
                and event.args.get("state") == "close"
                and event.outcome == "ok"
            )
            closes += closing
            if (closing or (previous and streak == 3) or event.outcome == "error") and len(
                evidence_lines
            ) < 16:
                evidence_lines.append(n + 1)
    questions = []
    if same_view >= 3:
        questions.append(
            "同一相机连续观测可能用于排除遮挡或确认稳定，需比较观测变化后再判断是否重复。"
        )
    if retries:
        questions.append("同名工具报错后有成功回执。核对参数和目标是否相同，再判断是否恢复。")
    if closes > 1:
        questions.append("复核多次闭合是否有新的观测依据，排除必要的抓取恢复。")
    if errors or rejected or interventions:
        questions.append("复核异常或介入前后的状态变化，不能仅凭最终结果认定自主恢复。")
    if missing or not calls:
        questions.append("动作回执不足，不能推断操作次数或成功原因。")
    return dict(
        max_same_camera_streak=same_view,
        later_same_tool_ok=retries,
        evidence_lines=evidence_lines,
        calls=calls,
        closes=closes,
        errors=errors,
        rejections=rejected,
        interventions=interventions,
        missing_ids=missing,
        duplicates=duplicates,
        questions=questions,
    )


def idle_flag() -> Path:
    return setting().with_name("idle.seconds")


def idle_delay() -> int:
    flag = idle_flag()
    if not enabled() or not flag.is_file() or flag.is_symlink() or flag.stat().st_size > 8:
        return 0
    try:
        seconds = int(flag.read_text(encoding="ascii"))
    except ValueError:
        return 0
    return seconds if 1 <= seconds <= 86400 else 0


def generation() -> tuple[int, int]:
    return idle_flag().stat().st_mtime_ns, setting().with_name("wake").stat().st_mtime_ns


def wake() -> None:
    if idle_flag().is_file():
        atomic_write(setting().with_name("wake"), "wake\n")


def latest() -> Path:
    return setting().with_name("idle-review.json")


def review_slice(
    path: Path, start: int, end: int, key: tuple[str, str], cancelled: Callable[[], bool]
) -> str:
    if cancelled() or not 0 <= start < end <= start + LIMIT:
        raise ConfigError("Invalid or cancelled audit slice")
    with path.open("rb") as stream:
        stream.seek(start)
        data = stream.read(end - start)
    if len(data) != end - start or not data.endswith(b"\n"):
        raise ConfigError("Incomplete audit")
    stats = analyze(data, key, cancelled)
    return (
        json.dumps(
            dict(
                protocol=RULES,
                task_id=key[0],
                run_id=key[1],
                review_only=True,
                physical_pass=None,
                **stats,
            ),
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )


class OfflineReview:
    """Expose only the service operations used by the application."""

    enabled = staticmethod(enabled)
    setting = staticmethod(setting)
    switch = staticmethod(switch)
    idle_delay = staticmethod(idle_delay)
    generation = staticmethod(generation)
    latest = staticmethod(latest)
    wake = staticmethod(wake)
    review = staticmethod(review)
    review_slice = staticmethod(review_slice)


def service() -> OfflineReview:
    return OfflineReview()
