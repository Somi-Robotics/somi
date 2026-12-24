"""OpenCode / Antigravity-style full-screen terminal UI for Somi Robotics."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any, ClassVar

from rich.markup import escape
from textual import events, work
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical
from textual.widgets import (
    Footer,
    Header,
    Input,
    OptionList,
    RichLog,
    Static,
    TabbedContent,
    TabPane,
    Tree,
)
from textual.widgets.option_list import Option

from somi.arbiter import Arbiter, Priority
from somi.brain import OpenAIBrain
from somi.guard import Charter
from somi.hal import RobotBackend
from somi.memory import MemoryStore
from somi.reflect import approve_experience, reflect_and_save, try_replay_cached
from somi.registry import CapabilityRegistry

# (command, description, auto_run_on_select)
_SLASH_COMMANDS: tuple[tuple[str, str, bool], ...] = (
    ("/takeover", "Human takeover & E-Stop / 人工抢占急停", True),
    ("/release", "Release control to AI / 交回自主控制权", True),
    ("/approve", "Approve last experience draft / 批准经验启用缓存", True),
    ("/nudge ", "Manual nudge: /nudge dx dy dz (m) / 手动微调", False),
    ("/clear", "Clear chat log / 清空对话记录", True),
    ("/quit", "Exit Somi TUI / 退出界面", True),
)

_CSS = """
Screen {
    layout: vertical;
    background: $surface;
}

#status-bar {
    height: 1;
    padding: 0 2;
    background: $primary-background;
    color: $text;
}

#main-split {
    height: 1fr;
}

#sidebar {
    width: 42;
    min-width: 32;
    border-right: tall $primary;
    background: $panel;
}

#workspace {
    width: 1fr;
    layout: vertical;
}

#chat-log {
    height: 1fr;
    padding: 1 2;
    border: none;
}

#slash-menu {
    display: none;
    height: auto;
    max-height: 10;
    margin: 0 1;
    border: tall $primary;
    background: $panel;
}

#prompt-input {
    dock: bottom;
    margin: 0 1 1 1;
    border: tall $accent;
}

.info-box {
    padding: 1;
}
"""


class SomiTUI(App[None]):
    """Interactive terminal GUI showing plugins, interfaces, Guard, memory and live Brain."""

    TITLE = "Somi Robotics"
    CSS = _CSS
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("f2", "takeover", "Takeover (E-Stop)", show=True),
        Binding("f3", "release", "Release", show=True),
        Binding("f4", "approve", "Approve Exp", show=True),
        Binding("f10", "quit", "Quit", show=True),
        Binding("ctrl+c", "quit", "Quit", show=False),
    ]

    def __init__(
        self,
        *,
        backend: RobotBackend,
        registry: CapabilityRegistry,
        charter: Charter,
        arbiter: Arbiter,
        memory: MemoryStore,
        brain: OpenAIBrain | None,
        space_dir: Path,
        model_name: str,
        vision_mode: bool,
        gui: bool = False,
    ) -> None:
        super().__init__()
        self._backend = backend
        self._cap_registry = registry
        self._charter = charter
        self._arbiter = arbiter
        self._memory = memory
        self._brain = brain
        self._space_dir = space_dir
        self._model_name = model_name
        self._vision_mode = vision_mode
        self._gui = gui
        self._last_note_path: Path | None = None
        self._human_corrections: list[str] = []
        self._busy = False

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static(self._status_text(), id="status-bar")
        with Horizontal(id="main-split"):
            with Vertical(id="sidebar"), TabbedContent():
                with TabPane("Plugins & Tools", id="tab-plugins"):
                    yield Tree("Loaded Plugins", id="plugin-tree")
                with TabPane("Guard", id="tab-guard"):
                    yield Static(self._guard_summary(), id="guard-info", classes="info-box")
                with TabPane("Memory", id="tab-memory"):
                    yield Static(self._memory_summary(), id="memory-info", classes="info-box")
            with Vertical(id="workspace"):
                yield RichLog(id="chat-log", highlight=True, markup=True, wrap=True)
                yield OptionList(id="slash-menu")
                yield Input(
                    placeholder="Type a task or '/' for commands...",
                    id="prompt-input",
                )
        yield Footer()

    def on_mount(self) -> None:
        self._populate_plugin_tree()
        log = self.query_one("#chat-log", RichLog)
        mode = "pure-vision RGB-D" if self._vision_mode else "standard"
        log.write(
            f"[bold cyan]Welcome to Somi Robotics[/bold cyan] · "
            f"body=[bold]{self._backend.embodiment_id}[/bold] · "
            f"model=[bold]{self._model_name}[/bold] · mode=[bold]{mode}[/bold]"
        )
        log.write(
            "[dim]Press F2 anytime for instant Human Takeover (E-Stop), "
            "F3 to Release, F4 to Approve last experience.[/dim]\n"
        )
        self.query_one("#prompt-input", Input).focus()

    def _status_text(self) -> str:
        state = (
            "[bold yellow]HUMAN TAKEOVER[/bold yellow]"
            if self._arbiter.human_active
            else "[bold green]AUTONOMOUS[/bold green]"
        )
        vision = "RGB-D Vision" if self._vision_mode else "Standard"
        busy = " · [cyan]THINKING/MOVING...[/cyan]" if self._busy else ""
        return (
            f"Body: [bold]{self._backend.embodiment_id}[/bold]  |  "
            f"Model: {self._model_name}  |  {vision}  |  Control: {state}{busy}"
        )

    def _refresh_status(self) -> None:
        self.query_one("#status-bar", Static).update(self._status_text())

    def _populate_plugin_tree(self) -> None:
        tree = self.query_one("#plugin-tree", Tree)
        tree.clear()
        tree.root.expand()
        registered_tools = {t.name for t in self._cap_registry.list_tools()}
        for spec in self._cap_registry.list_specs():
            p = spec.plugin
            p_node = tree.root.add(f"[bold]{p.id}[/bold] [dim]({p.kind} v{p.version})[/dim]")
            p_node.expand()
            for tool in spec.tools:
                if tool.name not in registered_tools:
                    continue
                t_node = p_node.add(f"[green]{tool.name}[/green] [dim][{tool.safety.risk}][/dim]")
                t_node.add_leaf(f"[dim]{tool.summary}[/dim]")
                for pname, pspec in tool.params.items():
                    unit = f" {pspec.unit.value}" if pspec.unit else ""
                    rng = f" {list(pspec.range)}" if pspec.range else ""
                    t_node.add_leaf(f"• {pname}: {pspec.type}{unit}{rng}")

    def _guard_summary(self) -> str:
        ws = self._charter.workspace
        lim = self._charter.limits
        lines = [
            "[bold]Safety Charter (somi.charter/v1)[/bold]",
            f"Frame: {ws.frame}",
            f"X: [{ws.x.min_si():.2f}, {ws.x.max_si():.2f}] m",
            f"Y: [{ws.y.min_si():.2f}, {ws.y.max_si():.2f}] m",
            f"Z: [{ws.z.min_si():.2f}, {ws.z.max_si():.2f}] m",
            "",
            "[bold]Motion Limits[/bold]",
            f"Max speed_scale: {lim.max_speed_scale}",
            f"Max gripper force: {lim.max_gripper_force}",
            "",
            f"[bold]Forbidden zones:[/bold] {len(self._charter.forbidden_zones)}",
            f"[bold]Privacy level:[/bold] {self._charter.privacy.default_data_level}",
        ]
        return "\n".join(lines)

    def _memory_summary(self) -> str:
        exps = self._memory.list_experiences()
        lines = [f"[bold]Experiences ({len(exps)})[/bold]"]
        for note in exps[-10:]:
            badge = (
                "[green]reviewed[/green]"
                if note.meta.status == "reviewed"
                else "[yellow]draft[/yellow]"
            )
            same = (
                "same"
                if note.meta.embodiment_id == self._backend.embodiment_id
                else note.meta.embodiment_id
            )
            lines.append(f"• {badge} {escape(note.meta.task)} [dim]({same})[/dim]")
        if not exps:
            lines.append("[dim]No experiences saved yet.[/dim]")
        return "\n".join(lines)

    def _refresh_memory(self) -> None:
        self.query_one("#memory-info", Static).update(self._memory_summary())

    def action_takeover(self) -> None:
        self._arbiter.takeover("TUI F2 takeover")
        self._refresh_status()
        self.query_one("#chat-log", RichLog).write(
            "[bold yellow]✋ Human Takeover (E-Stop)! Autonomous commands paused.[/bold yellow]"
        )

    def action_release(self) -> None:
        self._arbiter.release()
        self._refresh_status()
        self.query_one("#chat-log", RichLog).write(
            "[bold green]▶ Control released back to autonomous mode.[/bold green]"
        )

    def action_approve(self) -> None:
        log = self.query_one("#chat-log", RichLog)
        if self._last_note_path is None:
            log.write("[yellow]No draft experience to approve yet.[/yellow]")
            return
        approve_experience(self._last_note_path)
        self._refresh_memory()
        log.write(
            f"[green]✓ Approved experience (cache enabled):[/green] {self._last_note_path.name}"
        )

    def _hide_slash_menu(self) -> None:
        menu = self.query_one("#slash-menu", OptionList)
        menu.display = False
        menu.clear_options()

    def _update_slash_menu(self, value: str) -> None:
        menu = self.query_one("#slash-menu", OptionList)
        if not value.startswith("/") or " " in value:
            self._hide_slash_menu()
            return
        prefix = value.lower()
        matches = [c for c in _SLASH_COMMANDS if c[0].strip().lower().startswith(prefix)]
        if not matches:
            self._hide_slash_menu()
            return
        menu.clear_options()
        for cmd, desc, _ in matches:
            menu.add_option(
                Option(f"[bold cyan]{cmd.strip():<10}[/bold cyan] [dim]{desc}[/dim]", id=cmd)
            )
        menu.highlighted = 0
        menu.display = True

    def _apply_slash_selection(self) -> bool:
        menu = self.query_one("#slash-menu", OptionList)
        if not menu.display or menu.option_count == 0:
            return False
        idx = menu.highlighted if menu.highlighted is not None else 0
        opt = menu.get_option_at_index(idx)
        cmd = str(opt.id or "")
        self._hide_slash_menu()
        inp = self.query_one("#prompt-input", Input)
        auto_run = next((run for c, _, run in _SLASH_COMMANDS if c == cmd), False)
        if auto_run:
            inp.value = ""
            self._execute_command(cmd.strip())
        else:
            inp.value = cmd
            inp.cursor_position = len(cmd)
            inp.focus()
        return True

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "prompt-input":
            self._update_slash_menu(event.value)

    def on_key(self, event: events.Key) -> None:
        menu = self.query_one("#slash-menu", OptionList)
        if not menu.display:
            return
        if event.key == "down":
            menu.action_cursor_down()
            event.prevent_default()
            event.stop()
        elif event.key == "up":
            menu.action_cursor_up()
            event.prevent_default()
            event.stop()
        elif event.key == "escape":
            self._hide_slash_menu()
            event.prevent_default()
            event.stop()
        elif event.key == "tab":
            self._apply_slash_selection()
            event.prevent_default()
            event.stop()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id == "slash-menu":
            self._apply_slash_selection()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        menu = self.query_one("#slash-menu", OptionList)
        if menu.display and self._apply_slash_selection():
            return
        text = event.value.strip()
        event.input.value = ""
        if not text:
            return
        self._execute_command(text)

    def _execute_command(self, text: str) -> None:
        log = self.query_one("#chat-log", RichLog)
        if text in ("/quit", "/exit"):
            self.exit()
            return
        if text == "/clear":
            log.clear()
            return
        if text == "/takeover":
            self.action_takeover()
            return
        if text == "/release":
            self.action_release()
            return
        if text == "/approve":
            self.action_approve()
            return
        if text.startswith("/nudge"):
            parts = text.split()
            if len(parts) != 4:
                log.write("[yellow]Usage: /nudge dx dy dz (meters)[/yellow]")
                return
            dx, dy, dz = float(parts[1]), float(parts[2]), float(parts[3])
            pos = self._backend.state()["ee_pos_m"]
            nx, ny, nz = pos[0] + dx, pos[1] + dy, pos[2] + dz
            self._arbiter.dispatch(
                "move_to_pose",
                {"x": nx, "y": ny, "z": nz, "speed_scale": 0.2},
                actor="human",
                priority=Priority.HUMAN,
            )
            corr = f"nudged ({dx:+.3f}, {dy:+.3f}, {dz:+.3f})m -> ({nx:.3f}, {ny:.3f}, {nz:.3f})"
            self._human_corrections.append(corr)
            log.write(f"[green]✋ Human {corr}[/green]")
            return

        if self._busy:
            log.write("[yellow]Robot is busy. Press F2 to takeover/pause first.[/yellow]")
            return

        log.write(f"\n[bold blue]You:[/bold blue] {escape(text)}")
        self._run_task_worker(text)

    @work(thread=True)
    def _run_task_worker(self, task: str) -> None:
        self._busy = True
        self.call_from_thread(self._refresh_status)
        log = self.query_one("#chat-log", RichLog)

        def write(msg: str) -> None:
            self.call_from_thread(log.write, msg)

        try:
            replay = try_replay_cached(
                task,
                embodiment_id=self._backend.embodiment_id,
                space_dir=self._space_dir,
                arbiter=self._arbiter,
            )
            if replay.hit:
                write(
                    f"[bold green]⚡ Cache hit![/bold green] "
                    f"{replay.steps_executed} steps in {replay.elapsed_s}s (LLM calls: 0)"
                )
                return

            if self._brain is None:
                write("[red]No LLM Brain configured (check SOMI_LLM_API_KEY in .env).[/red]")
                return

            def on_event(kind: str, data: dict[str, Any]) -> None:
                if kind == "thought":
                    if data["reasoning"]:
                        write(
                            f"[dim]💭 [Turn {data['turn']}] {escape(str(data['reasoning']))}[/dim]"
                        )
                    if data["content"]:
                        write(
                            f"[cyan]🧠 [Turn {data['turn']}] {escape(str(data['content']))}[/cyan]"
                        )
                elif kind == "tool":
                    payload = data["payload"]
                    if payload.get("ok"):
                        write(
                            f"  [green]▶ {data['tool']}({escape(str(data['args']))}) -> OK[/green]"
                        )
                    else:
                        err = payload["error"]
                        write(
                            f"  [red]✖ {data['tool']}({escape(str(data['args']))}) -> "
                            f"{err['code']}: {escape(str(err['message']))}[/red]"
                        )

            t0 = time.perf_counter()
            result = self._brain.run(task, save_experience=False, on_event=on_event)
            elapsed = round(time.perf_counter() - t0, 2)
            write(f"[bold]Somi[/bold] ({result.turns} turns, {elapsed}s): {escape(result.reply)}")

            if result.tool_calls:
                self._last_note_path = reflect_and_save(
                    task=task,
                    embodiment_id=self._backend.embodiment_id,
                    tool_calls=result.tool_calls,
                    space_dir=self._space_dir,
                    human_corrections=self._human_corrections,
                    summary=result.reply,
                )
                self._human_corrections.clear()
                self.call_from_thread(self._refresh_memory)
                write(f"[dim]Saved draft: {self._last_note_path.name} (press F4 to approve)[/dim]")
        finally:
            self._busy = False
            self.call_from_thread(self._refresh_status)

    def on_unmount(self) -> None:
        self._backend.close()
        if self._gui:
            os._exit(0)
