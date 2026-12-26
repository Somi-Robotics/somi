"""``somi demo`` — discover and run scripted or LLM demos registered by plugins."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Optional

import typer
from rich.table import Table

from somi.cli.context import (
    WorkspaceCommand,
    cli_errors,
    complete_demo_id,
    complete_robot_id,
    console,
    get_catalog,
)
from somi.core.models import complete_model, model_choice
from somi.i18n import t

app = typer.Typer(no_args_is_help=True, help="Demo plugins / 演示与实验")


@app.command("list", help="List discovered demos / 列出所有演示")
def list_demos() -> None:
    with cli_errors():
        cat = get_catalog()
        table = Table(title="Somi Demos")
        table.add_column("DEMO", style="bold cyan")
        table.add_column("ROBOTS", justify="right")
        table.add_column("LLM")
        table.add_column("STATUS")
        table.add_column("SUMMARY")
        for demo_id, reg in sorted(cat.demos.items()):
            if demo_id == "llm_pick_place":
                continue  # Compatibility spelling for pick_place --llm
            table.add_row(
                demo_id,
                str(reg.spec.robots),
                "yes" if reg.spec.supports_llm else "no",
                reg.status,
                reg.spec.summary,
            )
        console.print(table)


@app.command("info", help="Show demo details / 查看演示详情")
def demo_info(
    demo_id: str = typer.Argument(..., autocompletion=complete_demo_id),
) -> None:
    with cli_errors():
        reg = get_catalog().get_demo(demo_id)
        table = Table(title=f"Demo: {reg.id}", show_header=False)
        table.add_row("robots", str(reg.spec.robots))
        table.add_row("supports_llm", str(reg.spec.supports_llm))
        table.add_row("benchmark", str(bool(reg.spec.benchmark_entrypoint)))
        table.add_row("default_body", reg.spec.default_body or "-")
        table.add_row("assets", ", ".join(reg.spec.assets) or "-")
        table.add_row("plugin", f"{reg.plugin.id} ({reg.plugin.source})")
        table.add_row("status", reg.status)
        table.add_row("summary", reg.spec.summary or "-")
        console.print(table)


@app.command("run", cls=WorkspaceCommand, help="Run a registered demo / 运行演示")
def demo_run(
    demo_id: str = typer.Argument(..., autocompletion=complete_demo_id),
    body: Optional[str] = typer.Option(None, "--body", autocompletion=complete_robot_id),  # noqa: UP045
    gui: bool = typer.Option(False, "--gui", help="Open MuJoCo passive viewer"),
    model: str | None = typer.Option(
        None,
        "--model",
        "-m",
        autocompletion=complete_model,
        help="Model ID or alias / 模型名或别名",
    ),
    llm: bool = typer.Option(False, "--llm", help="Use configured LLM coordinator"),
    task: Optional[str] = typer.Option(None, "--task", help="Task prompt for LLM demos"),  # noqa: UP045
    vision: bool | None = typer.Option(
        None, "--vision/--no-vision", help="RGB-D only for LLM pick_place"
    ),
    task_hints: bool | None = typer.Option(
        None, "--task-hints/--no-task-hints", help="Step hints for LLM pick_place"
    ),
    audit_path: Path | None = typer.Option(  # noqa: B008
        None, "--audit-path", help="JSONL log for pick_place"
    ),
    max_turns: int = typer.Option(40, "--max-turns", min=1, help="Max LLM turns"),
    hold_seconds: Optional[float] = typer.Option(None, "--hold-seconds"),  # noqa: UP045
    space: Optional[Path] = typer.Option(None, "--space"),  # noqa: B008, UP045
) -> None:
    with cli_errors(), model_choice(model):
        if demo_id == "llm_pick_place":
            demo_id, llm = "pick_place", True
        reg = get_catalog().get_demo(demo_id)
        if model is not None and not llm:
            raise typer.BadParameter(t("cli.llm_required"))
        if llm and not reg.spec.supports_llm:
            raise typer.BadParameter(t("cli.no_llm"))
        if task is not None and not llm:
            raise typer.BadParameter(t("cli.llm_required"))
        options: dict[str, Any] = {}
        if vision is not None or task_hints is not None or audit_path is not None:
            if not llm and (vision is not None or task_hints is not None):
                raise typer.BadParameter(t("cli.llm_required"))
            if audit_path is not None:
                options["audit_path"] = audit_path.resolve()
            if vision is not None:
                options["vision"] = vision
            if task_hints is not None:
                options["task_hints"] = task_hints
        unsupported = set(options).difference(reg.spec.options)
        if unsupported:
            raise typer.BadParameter(
                t("cli.unavailable", demo=demo_id, options=sorted(unsupported))
            )
        from somi.plugins.mujoco.viewer_support import maybe_reexec_under_mjpython

        maybe_reexec_under_mjpython(gui=gui)
        rc = reg.run(
            **options,
            body=body or reg.spec.default_body,
            gui=gui,
            llm=llm,
            task=task,
            max_turns=max_turns,
            hold_seconds=hold_seconds,
            space=space,
        )
        if rc != 0:
            raise typer.Exit(code=rc)


@app.command("test", help="Score repeatable trials / 批量运行并独立判分")
def demo_test(
    demo_id: str = typer.Argument(..., autocompletion=complete_demo_id),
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
    from somi.core.workspace import home, resolve_space

    with cli_errors(), model_choice(model):
        if compact_history and not (llm or model):
            raise typer.BadParameter("--compact-history requires --model or --llm")
        if compare and not (llm or model):
            raise typer.BadParameter("--compare requires --model or --llm")
        reg = get_catalog().get_demo(demo_id)
        rc = reg.benchmark(
            runs=runs,
            seed=seed,
            fixed=fixed,
            llm=llm or model is not None,
            compare=compare,
            **({"compact_history": True} if compact_history else {}),
            max_turns=max_turns,
            space=resolve_space(space),
            output=output or home() / "benchmarks" / demo_id,
        )
        if rc:
            raise typer.Exit(code=rc)
