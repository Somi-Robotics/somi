"""Somi unified ROS 2-style command-line entry point."""

from __future__ import annotations

import os
import platform
import shutil
import sys
import time
from importlib.util import find_spec
from pathlib import Path
from typing import Any, Optional

import typer
from rich.table import Table

from somi import __version__, i18n
from somi.cli.commands import (
    asset as asset_cmd,
)
from somi.cli.commands import (
    audit as audit_cmd,
)
from somi.cli.commands import benchmark as benchmark_cmd
from somi.cli.commands import (
    capability as capability_cmd,
)
from somi.cli.commands import (
    config_cmd,
)
from somi.cli.commands import (
    demo as demo_cmd,
)
from somi.cli.commands import (
    experience as experience_cmd,
)
from somi.cli.commands import model as model_cmd
from somi.cli.commands import (
    plugin as plugin_cmd,
)
from somi.cli.commands import (
    robot as robot_cmd,
)
from somi.cli.commands import (
    scene as scene_cmd,
)
from somi.cli.commands import sleep as sleep_cmd
from somi.cli.commands import space as space_cmd
from somi.cli.commands.ext import ext
from somi.cli.context import (
    WorkspaceCommand,
    cli_errors,
    complete_robot_id,
    complete_scene_id,
    console,
    get_catalog,
)
from somi.cli.review import handle_review_command
from somi.contracts.control import Priority
from somi.core import logging as somi_logging
from somi.core.assets.menagerie import list_assets
from somi.core.config import Settings
from somi.core.errors import SomiError
from somi.core.models import complete_model, dotenv_values, effective_model, model_choice
from somi.core.reflect import reflect_and_save, try_replay_cached
from somi.core.resources import TEMPLATE_DIR
from somi.core.runtime import SomiRuntime
from somi.core.workspace import env_file, resolve_space, scene_space

app = typer.Typer(no_args_is_help=True, add_completion=True)
app.command("ext", add_help_option=False)(ext)
app.add_typer(sleep_cmd.app, name="sleep")
app.add_typer(space_cmd.app, name="space")
app.add_typer(model_cmd.app, name="model")
app.add_typer(robot_cmd.app, name="robot")
app.add_typer(scene_cmd.app, name="scene")
app.add_typer(demo_cmd.app, name="demo")
demo_cmd.app.command("test", help="Alias for benchmark run / 兼容原实验命令")(benchmark_cmd.run)
app.add_typer(benchmark_cmd.app, name="benchmark")
app.add_typer(plugin_cmd.app, name="plugin")
app.add_typer(asset_cmd.app, name="asset")
app.add_typer(capability_cmd.app, name="capability")
app.add_typer(experience_cmd.app, name="experience")
app.add_typer(audit_cmd.app, name="audit")
app.add_typer(config_cmd.app, name="config")


@app.callback(help="Somi Robotics CLI")
def main(
    ctx: typer.Context,
    lang: Optional[str] = typer.Option(None, "--lang", help="en | zh-CN (env: SOMI_LANG)"),  # noqa: UP045
    log_level: Optional[str] = typer.Option(None, "--log-level", help="env: SOMI_LOG_LEVEL"),  # noqa: UP045
) -> None:
    try:
        settings = Settings.from_env()
        preference = (
            lang or os.environ.get("SOMI_LANG") or dotenv_values(env_file()).get("SOMI_LANG")
        )
        if preference:
            settings = settings.with_lang(preference)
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


@app.command(help="Diagnose environment, plugins, assets, and LLM config / 环境诊断")
def doctor(
    space: Optional[Path] = typer.Option(None, "--space", help="Vault directory"),  # noqa: B008, UP045
) -> None:
    with cli_errors():
        space = resolve_space(space)
        values = dotenv_values(env_file()) | dict(os.environ)
        cat = get_catalog()
        table = Table(title="Somi Doctor")
        table.add_column("CHECK", style="bold cyan")
        table.add_column("STATUS")
        table.add_column("DETAIL")

        table.add_row("python", "[green]OK[/green]", sys.version.split()[0])
        from somi.plugins.mujoco.viewer_support import gl_backend_status

        gl_status, gl_detail = gl_backend_status()
        from rich.text import Text

        try:
            import mujoco

            table.add_row("mujoco", "[green]OK[/green]", str(mujoco.__version__))
        except ModuleNotFoundError as exc:
            table.add_row("mujoco", "[red]MISSING[/red]", Text(f"Missing module: {exc.name}"))
        except (ImportError, RuntimeError, OSError, AttributeError, ValueError) as exc:
            gl_status = "[yellow]WARN[/yellow]"
            reset = "Remove-Item Env:MUJOCO_GL" if sys.platform == "win32" else "unset MUJOCO_GL"
            gl_detail = f"Check MUJOCO_GL and graphics drivers. Reset with {reset}"
            table.add_row("mujoco", "[red]ERROR[/red]", Text(str(exc)))
        table.add_row("graphics", gl_status, Text(gl_detail))

        api_key = values.get("SOMI_LLM_API_KEY", "").strip()
        sdk = find_spec("openai") is not None
        llm_ok = sdk and bool(api_key and api_key != "your-api-key-here")
        model = effective_model()
        table.add_row(
            "llm",
            "[green]OK[/green]" if llm_ok else "[yellow]UNSET[/yellow]",
            Text("Install openai for LLM commands")
            if not sdk
            else (f"model={model}" if llm_ok else "Set SOMI_LLM_API_KEY in .env for LLM commands"),
        )
        table.add_row(
            "vault",
            "[green]OK[/green]" if space.is_dir() else "[yellow]MISSING[/yellow]",
            str(space),
        )
        table.add_row(
            "plugins",
            "[green]OK[/green]",
            f"{len(cat.plugins)} plugins ({len(cat.robots)} robots, "
            f"{len(cat.scenes)} scenes, {len(cat.demos)} demos)",
        )
        for st in list_assets():
            table.add_row(
                f"asset:{st.id}",
                "[green]READY[/green]" if st.ready else "[yellow]MISSING[/yellow]",
                f"{st.present_count}/{st.file_count} files"
                + ("" if st.ready else f" (run: somi asset fetch {st.id})"),
            )
        console.print(table)


@app.command(help="Initialize a local somi_space vault / 初始化本地 somi_space 目录")
def init(
    path: Optional[Path] = typer.Argument(None, help="Target vault directory"),  # noqa: B008, UP045
    force: bool = typer.Option(
        False, "--force", help="Restore missing template files without overwriting existing data"
    ),
) -> None:
    with cli_errors():
        path = resolve_space(path)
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


@app.command(cls=WorkspaceCommand, help="Interactive multi-turn robot session / 交互式多轮控制会话")
def run(
    space: Optional[Path] = typer.Option(None, "--space", help="Path to somi_space vault"),  # noqa: B008, UP045
    body: str = typer.Option(
        "cartesian",
        "--body",
        autocompletion=complete_robot_id,
        help="Robot body id (run: somi robot list)",
    ),
    gui: bool = typer.Option(False, "--gui", help="Launch live MuJoCo 3D viewer"),
    vision: bool = typer.Option(
        False,
        "--vision",
        help="Pure-vision mode (hide ground-truth get_scene_objects; use RGB-D camera)",
    ),
    model: str | None = typer.Option(
        None,
        "--model",
        "-m",
        autocompletion=complete_model,
        help="Model ID or alias / 模型名或别名",
    ),
    max_turns: int = typer.Option(32, "--max-turns", min=1, help="Max LLM turns per task"),
    task_hints: bool = typer.Option(
        True, "--task-hints/--no-task-hints", help="Include pick-and-place step hints in prompt"
    ),
) -> None:
    with cli_errors(), model_choice(model):
        from somi.plugins.mujoco.viewer_support import maybe_reexec_under_mjpython

        maybe_reexec_under_mjpython(gui=gui)
        space = resolve_space(space)
        rt = SomiRuntime.build(
            space_dir=space,
            body=body,
            gui=gui,
            vision=vision,
            max_turns=max_turns,
            include_task_hints=task_hints,
            audit_filename="session.jsonl",
            dotenv_path=env_file(),
            require_brain=True,
        )

    assert rt.brain is not None and rt.brain_config is not None

    stream_state: dict[str, Any] = {"kind": None, "streamed_turn": None}

    def _end_stream() -> None:
        if stream_state["kind"] is not None:
            sys.stdout.write("\n")
            sys.stdout.flush()
            stream_state["kind"] = None

    def on_event(kind: str, data: dict[str, Any]) -> None:
        if kind == "stream_delta":
            dk = data["kind"]
            stream_state["streamed_turn"] = data["turn"]
            if stream_state["kind"] != dk:
                if stream_state["kind"] is not None:
                    sys.stdout.write("\n")
                label = "💭" if dk == "reasoning" else "🧠"
                sys.stdout.write(f"{label} [Turn {data['turn']}] ")
                stream_state["kind"] = dk
            sys.stdout.write(str(data["text"]))
            sys.stdout.flush()
        elif kind == "thought":
            if stream_state["streamed_turn"] == data["turn"]:
                _end_stream()
                return
            if data["reasoning"]:
                console.print(f"[dim]💭 [Turn {data['turn']}] {data['reasoning']}[/dim]")
            if data["content"]:
                console.print(f"[cyan]🧠 [Turn {data['turn']}] {data['content']}[/cyan]")
        elif kind == "tool":
            _end_stream()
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


@app.command(help="Local simulation workspace / 本地仿真工作台")
def studio(
    signals: list[str] | None = typer.Option(  # noqa: B008
        None, "--signals", help="ROBOT=end_effector,joints,gripper | ROBOT=none/all"
    ),
    cameras: list[str] | None = typer.Option(  # noqa: B008
        None, "--cameras", help="ROBOT=wrist_cam,side_cam | ROBOT=none/all (repeatable)"
    ),
    scene: str = typer.Option("dual_handover", "--scene"),
    port: int = typer.Option(8765, "--port", min=0, max=65535),
    browser: bool = typer.Option(True, "--open/--no-open"),
    space: Path | None = typer.Option(None, "--space"),  # noqa: B008
    model: str | None = typer.Option(None, "--model", "-m", autocompletion=complete_model),
    llm: bool = typer.Option(False, "--llm", help="Allow paid model requests / 允许在线模型调用"),
    max_turns: int = typer.Option(40, "--max-turns", min=1),
) -> None:
    with cli_errors(), model_choice(model):
        cat = get_catalog()
        root = resolve_space(space)
        with cat.open_interface("studio", root) as ui:
            ui.provider(
                cat,
                scene,
                root,
                port,
                browser,
                llm or model is not None,
                max_turns,
                cameras,
                signals,
            )


def _tui_language(value: str | None) -> str | None:
    if value:
        try:
            i18n.set_lang(Settings.from_env().with_lang(value).lang)
        except SomiError as exc:
            raise typer.BadParameter(exc.message) from exc
    return value


@app.command(cls=WorkspaceCommand, help="Interactive robot workspace / 机器人交互工作台")
def tui(
    signals: list[str] | None = typer.Option(  # noqa: B008
        None, "--signals", help="ROBOT=end_effector,joints,gripper | ROBOT=none/all"
    ),
    cameras: list[str] | None = typer.Option(  # noqa: B008
        None, "--cameras", help="ROBOT=wrist_cam,side_cam | ROBOT=none/all (repeatable)"
    ),
    lang: str | None = typer.Option(
        None, "--lang", help="en / zh-CN", callback=_tui_language, is_eager=True
    ),
    space: Optional[Path] = typer.Option(None, "--space", help="Path to somi_space vault"),  # noqa: B008, UP045
    body: Optional[str] = typer.Option(  # noqa: UP045
        None,
        "--body",
        autocompletion=complete_robot_id,
        help="Robot body id or scene alias (run: somi robot list)",
    ),
    scene: Optional[str] = typer.Option(  # noqa: UP045
        None,
        "--scene",
        autocompletion=complete_scene_id,
        help="Scene plugin id (run: somi scene list)",
    ),
    gui: bool = typer.Option(False, "--gui", help="Launch live MuJoCo 3D viewer"),
    vision: bool = typer.Option(True, "--vision/--no-vision", help="Pure-vision RGB-D mode"),
    model: str | None = typer.Option(
        None,
        "--model",
        "-m",
        autocompletion=complete_model,
        help="Model ID or alias / 模型名或别名",
    ),
    max_turns: int = typer.Option(32, "--max-turns", min=1, help="Max LLM turns per task"),
    task_hints: bool = typer.Option(
        True, "--task-hints/--no-task-hints", help="Include step hints for single robots only"
    ),
) -> None:
    from contextlib import ExitStack

    from somi.core.session import SomiSession

    if scene is not None and body is not None:
        raise typer.BadParameter(i18n.t("cli.exclusive"))

    with cli_errors(), model_choice(model), ExitStack() as stack:
        from somi.plugins.mujoco.viewer_support import maybe_reexec_under_mjpython

        space = resolve_space(space)
        cat = get_catalog()
        ui = stack.enter_context(cat.open_interface("tui", space))
        maybe_reexec_under_mjpython(gui=gui)
        resolved_scene = cat.try_get_scene(scene) if scene is not None else None
        if scene is not None and resolved_scene is None:
            resolved_scene = cat.get_scene(scene)  # raises descriptive ConfigError
        if resolved_scene is None and body is not None and body not in cat.robots:
            # Support scene aliases passed via --body (e.g. --body dual_vx300s).
            resolved_scene = cat.try_get_scene(body)

        if resolved_scene is not None:
            if not resolved_scene.spec.tui_supported:
                raise typer.BadParameter(i18n.t("cli.unsupported", scene=resolved_scene.id))
            if resolved_scene.spec.vision_required and not vision:
                raise typer.BadParameter(i18n.t("cli.vision_required", scene=resolved_scene.id))
            session, config = resolved_scene.build_session(
                space_dir=scene_space(resolved_scene.id, space),
                gui=gui,
                vision=vision,
                max_turns=max_turns,
                include_task_hints=task_hints,
                dotenv_path=env_file(),
            )
        else:
            rt = SomiRuntime.build(
                space_dir=space,
                body=body or "arm6dof",
                gui=gui,
                vision=vision,
                max_turns=max_turns,
                include_task_hints=task_hints,
                audit_filename="tui_session.jsonl",
                dotenv_path=env_file(),
                require_brain=False,
                catalog=cat,
            )
            session = SomiSession.single(rt)
            config = rt.brain_config

        stack.callback(session.close)
        session.configure_cameras(cameras or [])
        session.configure_signals(signals or [])
        ui.provider(session, config.model if config else "unconfigured", vision)


if __name__ == "__main__":
    app()
