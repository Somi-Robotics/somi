"""Local-only sleep review controls."""

from pathlib import Path

import typer

from somi.cli.context import cli_errors, get_catalog

app = typer.Typer(no_args_is_help=True, help="Offline review / 睡眠复盘（零模型调用）")


@app.command()
def status() -> None:
    """Show effective state / 查看生效状态。"""
    with cli_errors(), get_catalog().open_service("sleep", Path.cwd()) as host:
        sleep = host.provider
        state = "ON 已开启" if sleep.enabled() else "OFF 已关闭"
        typer.echo(
            f"{state} · offline only / 仅本地 · 0 API "
            f"· TUI idle={sleep.idle_delay()}s · {sleep.setting()}"
        )


@app.command()
def on(
    idle_after: int = typer.Option(
        0, "--idle-after", min=0, max=86400, help="TUI idle seconds / 空闲秒数，0 禁用"
    ),
) -> None:
    """Enable post-benchmark review / 开启单臂实验结束后复盘。"""
    with cli_errors(), get_catalog().open_service("sleep", Path.cwd()) as host:
        sleep = host.provider
        sleep.switch(True, idle_after)
    status()


@app.command()
def off() -> None:
    """Disable all sleep reviews / 关闭睡眠复盘。"""
    with cli_errors(), get_catalog().open_service("sleep", Path.cwd()) as host:
        sleep = host.provider
        sleep.switch(False)
    status()


@app.command()
def run(report: Path) -> None:
    """Review a completed benchmark with original audits / 手动复盘含原审计的实验。"""
    with cli_errors(), get_catalog().open_service("sleep", Path.cwd()) as host:
        sleep = host.provider
        typer.echo(str(sleep.review(report)))


@app.command()
def wake() -> None:
    """Cancel pending TUI review / 取消当前空闲复盘。"""
    with cli_errors(), get_catalog().open_service("sleep", Path.cwd()) as host:
        sleep = host.provider
        sleep.wake()
        typer.echo("Wake requested / 已请求唤醒")


@app.command("report")
def latest_report() -> None:
    """Latest TUI review / 最近的 TUI 复盘。"""
    with cli_errors(), get_catalog().open_service("sleep", Path.cwd()) as host:
        sleep = host.provider
        path = sleep.latest()
        if not path.is_file() or path.is_symlink():
            typer.echo("No idle report / 暂无空闲复盘")
            return
        typer.echo(path.read_text(encoding="utf-8"))
