"""Somi command-line entry point."""

from __future__ import annotations

import os
import platform
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Optional

import typer
from rich.console import Console
from rich.table import Table

from somi import __version__, i18n
from somi.arbiter import Priority
from somi.core import logging as somi_logging
from somi.core.config import Settings
from somi.core.errors import SomiError
from somi.reflect import reflect_and_save, try_replay_cached
from somi.runtime import TEMPLATE_DIR, SomiRuntime, handle_review_command

console = Console()
app = typer.Typer(no_args_is_help=True, add_completion=False)


@app.callback(help="Somi Robotics CLI")
def main(
    ctx: typer.Context,
    lang: Optional[str] = typer.Option(None, "--lang", help="en | zh-CN (env: SOMI_LANG)"),  # noqa: UP045
    log_level: Optional[str] = typer.Option(None, "--log-level", help="env: SOMI_LOG_LEVEL"),  # noqa: UP045
) -> None:
    try:
        settings = Settings.from_env()
        if lang:
            settings = settings.with_lang(lang)
        if log_level:
            settings = settings.with_log_level(log_level)
    except SomiError as exc:
        console.print(f"[red]{i18n.t('error.prefix')}:[/red] {exc.message}")
        raise typer.Exit(code=2) from exc
    i18n.set_lang(settings.lang)
    somi_logging.setup(settings.log_level)
    ctx.obj = settings


@app.command(help="Show version / 显示版本")
def version() -> None:
    console.print(i18n.t("cli.version.output", version=__version__))


@app.command(help="Show environment info / 显示环境信息")
def info(ctx: typer.Context) -> None:
    settings: Settings = ctx.obj
    table = Table(title=i18n.t("cli.info.title"), show_header=False)
    table.add_row("somi", __version__)
    table.add_row("python", sys.version.split()[0])
    table.add_row("platform", platform.platform())
    try:
        import mujoco

        table.add_row("mujoco", str(mujoco.__version__))
    except ImportError:
        table.add_row("mujoco", "-")
    table.add_row("lang", settings.lang)
    table.add_row("home", str(settings.home))
    console.print(table)


@app.command(help="Initialize a local somi_space vault / 初始化本地 somi_space 目录")
def init(
    path: Path = typer.Argument(Path("somi_space"), help="Target vault directory"),  # noqa: B008
    force: bool = typer.Option(
        False, "--force", help="Restore missing template files without overwriting existing data"
    ),
) -> None:
    if path.exists() and not force:
        console.print(
            f"[yellow]Vault already exists:[/yellow] {path} (use --force to restore missing files)"
        )
        raise typer.Exit(code=1)
    if path.is_symlink() or (path.exists() and not path.is_dir()):
        raise typer.BadParameter("Expected a vault directory")
    if path.exists() and any(path.iterdir()) and not (path / "somi.yaml").is_file():
        raise typer.BadParameter("Refusing to modify a non-vault directory")
    for source in TEMPLATE_DIR.rglob("*"):
        target = path / source.relative_to(TEMPLATE_DIR)
        if target.is_symlink():
            raise typer.BadParameter("Unexpected link in vault template path")
        if source.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            with source.open("rb") as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst)
    console.print(f"[green]Initialized Somi vault at:[/green] {path.resolve()}")


@app.command(help="Interactive multi-turn robot session / 交互式多轮控制会话")
def run(
    space: Path = typer.Option(Path("somi_space"), "--space", help="Path to somi_space vault"),  # noqa: B008
    body: str = typer.Option("cartesian", "--body", help="Robot body: cartesian | arm6dof"),
    gui: bool = typer.Option(False, "--gui", help="Launch live MuJoCo 3D viewer"),
    vision: bool = typer.Option(
        False,
        "--vision",
        help="Pure-vision mode (hide ground-truth get_scene_objects; use RGB-D camera)",
    ),
    max_turns: int = typer.Option(32, "--max-turns", help="Max LLM turns per task"),
    task_hints: bool = typer.Option(
        True, "--task-hints/--no-task-hints", help="Include pick-and-place step hints in prompt"
    ),
) -> None:
    try:
        rt = SomiRuntime.build(
            space_dir=space,
            body=body,
            gui=gui,
            vision=vision,
            max_turns=max_turns,
            include_task_hints=task_hints,
            audit_filename="session.jsonl",
            dotenv_path=Path(".env"),
            require_brain=True,
        )
    except SomiError as exc:
        console.print(f"[red]{i18n.t('error.prefix')}:[/red] {exc.message}")
        raise typer.Exit(code=2) from exc

    assert rt.brain is not None and rt.brain_config is not None

    def on_event(kind: str, data: dict[str, Any]) -> None:
        if kind == "thought":
            if data["reasoning"]:
                console.print(f"[dim]💭 [Turn {data['turn']}] {data['reasoning']}[/dim]")
            if data["content"]:
                console.print(f"[cyan]🧠 [Turn {data['turn']}] {data['content']}[/cyan]")
        elif kind == "tool":
            payload = data["payload"]
            if payload.get("ok"):
                console.print(f"  [green]▶ {data['tool']}({data['args']}) -> OK[/green]")
            else:
                err = payload["error"]
                msg = f"{data['tool']}({data['args']}) -> {err['code']}: {err['message']}"
                console.print(f"  [red]✖ {msg}[/red]")

    mode_label = "pure-vision RGB-D" if vision else "standard"
    console.print(f"[bold]Somi Interactive Session[/bold] ({rt.brain_config.model} · {mode_label})")
    console.print(
        "[dim]Commands: Ctrl+C (pause/takeover) | /takeover | /nudge dx dy dz | "
        "/release | /pending | /caches | "
        "/approve [topic/id|cache:ID|all] | /reject <topic/id|cache:ID> | /quit[/dim]\n"
    )

    last_note_path: Path | None = None
    interrupted_task = "Manual control"
    manual_ids = None

    try:
        while True:
            try:
                user_input = console.input("[bold blue]somi>[/bold blue] ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not user_input:
                continue
            if user_input in ("/quit", "/exit", "exit", "quit"):
                break
            if user_input == "/takeover":
                manual_ids = manual_ids or rt.identity.new_run()
                with rt.identity.run(ids=manual_ids):
                    rt.arbiter.takeover("CLI /takeover")
                console.print("[yellow]Human takeover active. Autonomous commands paused.[/yellow]")
                continue
            if user_input == "/release":
                with rt.identity.run(ids=manual_ids):
                    rt.arbiter.release()
                manual_ids = None
                interrupted_task = "Manual control"
                console.print("[green]Control released back to autonomous mode.[/green]")
                continue
            if user_input.startswith("/nudge"):
                parts = user_input.split()
                if len(parts) != 4:
                    console.print("[yellow]Usage: /nudge dx dy dz (meters)[/yellow]")
                    continue
                if not rt.arbiter.human_active:
                    console.print("Use /takeover before /nudge")
                    continue
                with rt.identity.run(task_id=manual_ids.task_id if manual_ids else None) as ids:
                    try:
                        dx, dy, dz = float(parts[1]), float(parts[2]), float(parts[3])
                        pos = rt.backend.state()["ee_pos_m"]
                        nx, ny, nz = pos[0] + dx, pos[1] + dy, pos[2] + dz
                        moved = rt.arbiter.dispatch(
                            "move_to_pose",
                            {"x": nx, "y": ny, "z": nz, "speed_scale": 0.2},
                            actor="human",
                            priority=Priority.HUMAN,
                        )
                    except KeyboardInterrupt:
                        rt.arbiter.takeover("Manual motion interrupted")
                        continue
                    except (SomiError, ValueError) as exc:
                        console.print(str(exc), markup=False)
                        continue
                    corr = (
                        f"nudged by ({dx:+.3f}, {dy:+.3f}, {dz:+.3f})m -> {moved['reached_pos_m']}"
                    )
                    reflect_and_save(
                        ids=ids,
                        task=interrupted_task,
                        embodiment_id=rt.backend.embodiment_id,
                        tool_calls=[],
                        space_dir=space,
                        human_corrections=[corr],
                        completed=False,
                        cache_dir=rt.traj_dir,
                    )
                    console.print(f"[green]Human {corr}[/green]")
                    continue
            if user_input.split()[0] in ("/pending", "/caches", "/approve", "/reject"):
                try:
                    msgs, last_note_path = handle_review_command(
                        user_input, rt.exp_engine, last_note_path
                    )
                    for m in msgs:
                        console.print(m, markup=False)
                except SomiError as exc:
                    console.print(str(exc), markup=False)
                continue

            with rt.identity.run() as ids:
                try:
                    replay = try_replay_cached(
                        user_input,
                        embodiment_id=rt.backend.embodiment_id,
                        space_dir=space,
                        arbiter=rt.arbiter,
                        cache_dir=rt.traj_dir,
                    )
                    if replay.hit:
                        console.print(
                            f"[bold green]⚡ Cache hit![/bold green] "
                            f"{replay.steps_executed} steps in {replay.elapsed_s}s (LLM calls: 0)"
                        )
                        continue

                    t0 = time.perf_counter()
                    with rt.arbiter.task_context(ids.task_id, ids.run_id):
                        result = rt.brain.run(
                            user_input,
                            save_experience=False,
                            on_event=on_event,
                            replay_feedback=replay.feedback(),
                        )
                except SomiError as exc:
                    console.print(str(exc), markup=False)
                    continue
                except KeyboardInterrupt:
                    manual_ids = ids
                    interrupted_task = user_input
                    rt.arbiter.takeover("Ctrl+C human preemption")
                    console.print(
                        "\n[bold yellow]✋ 已触发人工抢占 (Ctrl+C)！动作已急停。[/bold yellow]\n"
                        "[dim]输入 /nudge dx dy dz 微调，/release 交回控制权，/quit 退出。[/dim]\n"
                    )
                    continue
                elapsed = round(time.perf_counter() - t0, 2)
                console.print(
                    f"\n[bold]Done[/bold] ({result.turns} LLM turns, {elapsed}s): {result.reply}"
                )
                if result.tool_calls:
                    last_note_path = reflect_and_save(
                        ids=ids,
                        task=user_input,
                        embodiment_id=rt.backend.embodiment_id,
                        tool_calls=result.tool_calls,
                        space_dir=space,
                        completed=result.completed,
                        allow_replay=not replay.results,
                        summary=result.reply,
                        cache_dir=rt.traj_dir,
                    )
                    if last_note_path.suffix == ".jsonl":
                        last_note_path = None
                        console.print("[dim]Run logged without a replayable trajectory.[/dim]")
                        continue
                    console.print(
                        f"[dim]Saved cache draft: {last_note_path} (/approve cache)[/dim]\n"
                    )
    finally:
        rt.close()
        if gui:
            os._exit(0)


@app.command(help="Full-screen TUI (OpenCode/Antigravity style) / 全屏终端图形界面")
def tui(
    space: Path = typer.Option(Path("somi_space"), "--space", help="Path to somi_space vault"),  # noqa: B008
    body: str = typer.Option("arm6dof", "--body", help="Robot body: cartesian | arm6dof"),
    gui: bool = typer.Option(False, "--gui", help="Launch live MuJoCo 3D viewer"),
    vision: bool = typer.Option(True, "--vision/--no-vision", help="Pure-vision RGB-D mode"),
    max_turns: int = typer.Option(32, "--max-turns", help="Max LLM turns per task"),
    task_hints: bool = typer.Option(
        True, "--task-hints/--no-task-hints", help="Include pick-and-place step hints in prompt"
    ),
) -> None:
    try:
        rt = SomiRuntime.build(
            space_dir=space,
            body=body,
            gui=gui,
            vision=vision,
            max_turns=max_turns,
            include_task_hints=task_hints,
            audit_filename="tui_session.jsonl",
            dotenv_path=Path(".env"),
            require_brain=False,
        )
    except SomiError as exc:
        console.print(f"[red]{i18n.t('error.prefix')}:[/red] {exc.message}")
        raise typer.Exit(code=2) from exc

    from somi.cli.tui import SomiTUI

    tui_app = SomiTUI(
        backend=rt.backend,
        registry=rt.registry,
        charter=rt.charter,
        arbiter=rt.arbiter,
        memory=rt.memory,
        brain=rt.brain,
        space_dir=rt.space_dir,
        model_name=rt.brain_config.model if rt.brain_config else "unconfigured",
        vision_mode=vision,
        gui=gui,
    )
    tui_app.run()


if __name__ == "__main__":
    app()
