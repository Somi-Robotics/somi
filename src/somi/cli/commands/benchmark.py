"""Discover registered benchmarks without importing simulator or model plugins."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import typer

from somi.cli.context import cli_errors, get_catalog
from somi.core.errors import ConfigError, SomiError
from somi.core.extensions.catalog import RegisteredDemo
from somi.core.workspace.models import complete_model, model_choice
from somi.core.workspace.paths import home, resolve_space
from somi.i18n import get_lang

app = typer.Typer(no_args_is_help=True, help="Repeatable experiments / 可复现实验")


def suites() -> dict[str, RegisteredDemo]:
    return get_catalog().benchmarks


def complete(incomplete: str) -> list[str]:
    try:
        return sorted(k for k in suites() if k.startswith(incomplete))
    except SomiError:
        return []


@app.command("list", help="List plugin benchmarks / 列出插件实验")
def list_suites() -> None:
    with cli_errors():
        for name, reg in sorted(suites().items()):
            if name == reg.id:
                names = ", ".join([*reg.spec.benchmark_aliases, name])
                mode = "离线" if get_lang() == "zh-CN" else "offline"
                if reg.spec.benchmark_llm:
                    mode += " + LLM"
                if reg.spec.benchmark_compare:
                    mode += " + " + ("经验对照" if get_lang() == "zh-CN" else "compare")
                description = reg.spec.benchmark_summary or reg.spec.summary
                typer.echo(f"{names}  [{mode}]  {reg.status}  {description}")


def execute(
    suite: str,
    *,
    runs: int,
    seed: int,
    fixed: bool,
    model: str | None,
    llm: bool,
    compare: bool,
    max_turns: int,
    space: Path | None,
    output: Path | None,
    compact_history: bool,
) -> None:
    with cli_errors(), model_choice(model):
        registry = suites()
        if suite not in registry:
            raise typer.BadParameter("Unknown benchmark / 未知实验。somi benchmark list")
        reg = registry[suite]
        if model is not None and not model.strip():
            raise typer.BadParameter("Empty model / 模型名为空")
        online = llm or model is not None
        if (compare or compact_history) and not online:
            raise typer.BadParameter("Explicit --model or --llm required / 需显式启用模型")
        if online and not reg.spec.benchmark_llm:
            raise typer.BadParameter("Offline benchmark / 该实验仅支持离线运行")
        if compare and not reg.spec.benchmark_compare:
            raise typer.BadParameter("Comparison unavailable / 不支持经验对照")
        rc = reg.benchmark(
            runs=runs,
            seed=seed,
            fixed=fixed,
            llm=online,
            compare=compare,
            **({"compact_history": True} if compact_history else {}),
            max_turns=max_turns,
            space=resolve_space(space),
            output=output or home() / "benchmarks" / reg.id,
        )
        if rc:
            raise typer.Exit(code=rc)


@app.command(
    "compare", help="Pair blank and reviewed trials / 空白与已审经验配对，模型调用可能计费"
)
def compare_experience(
    kind: str = typer.Argument(..., help="experience"),
    suite: str = typer.Option("handover", "--suite", autocompletion=complete),
    runs: int = typer.Option(1, "--runs", min=1, help="Pairs / 配对数，每对运行两次"),
    seed: int = typer.Option(0, "--seed", min=0),
    fixed: bool = typer.Option(False, "--fixed"),
    model: str | None = typer.Option(None, "--model", "-m", autocompletion=complete_model),
    llm: bool = typer.Option(False, "--llm"),
    max_turns: int = typer.Option(40, "--max-turns", min=1),
    space: Path | None = typer.Option(None, "--space"),  # noqa: B008
    output: Path | None = typer.Option(None, "--output"),  # noqa: B008
    compact_history: bool = typer.Option(False, "--compact-history"),
) -> None:
    if kind != "experience":
        raise typer.BadParameter("Expected experience / 仅支持 experience")
    execute(
        suite,
        runs=runs,
        seed=seed,
        fixed=fixed,
        model=model,
        llm=llm,
        compare=True,
        max_turns=max_turns,
        space=space,
        output=output,
        compact_history=compact_history,
    )


def read_report(path: Path) -> dict[str, Any]:
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(report, dict) or not isinstance(report.get("protocol"), str):
            raise ValueError
        rows = report.get("trials", report.get("rows"))
        if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
            raise ValueError
        stats = report.get("summary", {})
        if not isinstance(stats, dict) or not report["protocol"].strip():
            raise ValueError
        planned = report.get("planned", stats.get("planned"))
        if planned is None:
            if type(report["runs"]) is not int or type(report.get("compare", False)) is not bool:
                raise ValueError
            planned = report["runs"] * (2 if report.get("compare") else 1)
        if type(planned) is not int or planned < 1 or len(rows) > planned:
            raise ValueError
        if any(
            "passed" in r and r["passed"] is not None and type(r["passed"]) is not bool
            for r in rows
        ):
            raise ValueError
        if "passed" in stats and type(stats["passed"]) is not bool:
            raise ValueError
        done = len(rows) == planned and not report.get("pending")
        if not done:
            status = "INCOMPLETE"
        elif stats.get("passed") is False:
            status = "FAIL"
        elif type(stats.get("passed")) is bool and all("passed" not in r for r in rows):
            status = "PASS"
        elif any(r.get("status") == "unverified" or r.get("passed") is None for r in rows):
            status = "UNVERIFIED"
        else:
            status = "PASS" if all(r["passed"] is True for r in rows) else "FAIL"
        return dict(
            protocol=report["protocol"],
            status=status,
            attempted=len(rows),
            planned=planned,
            summary=stats,
            review_candidates=report.get("review_candidates", []),
            path=str(path),
        )
    except (KeyError, ValueError, TypeError, RecursionError) as exc:
        raise ConfigError(f"Invalid benchmark report / 无效报告 {path}") from exc


@app.command("report", help="Inspect a report or the latest default run / 查看指定或最近的实验报告")
def report(
    path: Path | None = typer.Argument(None),  # noqa: B008
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    with cli_errors():
        root = path or home() / "benchmarks"
        target: Path | None
        if root.is_file():
            target = root
        else:
            target = max(
                root.rglob("report.json"), key=lambda p: p.stat().st_mtime_ns, default=None
            )
        if target is None:
            raise ConfigError("No benchmark report / 未找到实验报告")
        data = read_report(target)
        if as_json:
            typer.echo(json.dumps(data, ensure_ascii=False))
        else:
            typer.echo(
                f"{data['protocol']}  {data['status']}  "
                f"{data['attempted']}/{data['planned']}  {target}"
            )
            if data["summary"]:
                typer.echo(json.dumps(data["summary"], indent=2, ensure_ascii=False))
            if data["review_candidates"]:
                typer.echo("Review hypotheses only / 待复核假设，未写入经验库")
                typer.echo(json.dumps(data["review_candidates"], indent=2, ensure_ascii=False))


@app.command("run", help="Score repeatable trials / 批量运行并独立判分")
def run(
    suite: str = typer.Argument(..., autocompletion=complete),
    runs: int = typer.Option(1, "--runs", min=1, help="Layouts per group / 每组布局数"),
    seed: int = typer.Option(0, "--seed", min=0, help="First layout seed / 起始种子"),
    compact_history: bool = typer.Option(
        False, "--compact-history", help="Summarize older observations / 压缩较早的观测记录"
    ),
    fixed: bool = typer.Option(False, "--fixed", help="Original layout / 固定原场景"),
    model: str | None = typer.Option(
        None,
        "--model",
        "-m",
        autocompletion=complete_model,
        help="Enable paid model calls / 启用模型调用，可能计费",
    ),
    llm: bool = typer.Option(False, "--llm", help="Use configured model / 使用默认模型"),
    compare: bool = typer.Option(
        False, "--compare", help="Pair blank and reviewed spaces (2x runs) / 经验对照，运行次数翻倍"
    ),
    max_turns: int = typer.Option(40, "--max-turns", min=1),
    space: Path | None = typer.Option(None, "--space"),  # noqa: B008
    output: Path | None = typer.Option(None, "--output", help="Report parent / 报告父目录"),  # noqa: B008
) -> None:
    execute(
        suite,
        runs=runs,
        seed=seed,
        fixed=fixed,
        llm=llm,
        compare=compare,
        model=model,
        max_turns=max_turns,
        compact_history=compact_history,
        output=output,
        space=space,
    )
