"""OpenCode / Antigravity-style full-screen terminal UI for Somi Robotics."""

from __future__ import annotations

import contextlib
import os
import shutil
import subprocess
import time
from pathlib import Path
from threading import Event
from typing import Any, ClassVar

from rich.markup import escape
from textual import events, work
from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import (
    Button,
    Footer,
    Header,
    Input,
    OptionList,
    Static,
    TabbedContent,
    TabPane,
    Tree,
)
from textual.widgets.option_list import Option

from somi.arbiter import Arbiter, Priority
from somi.brain import OpenAIBrain
from somi.core.errors import SomiError
from somi.core.identity import RunIds
from somi.guard import Charter
from somi.hal import RobotBackend
from somi.memory import ExperienceEngine, MemoryStore
from somi.reflect import reflect_and_save, try_replay_cached
from somi.reflect.reflector import replayable
from somi.registry import CapabilityRegistry
from somi.runtime import handle_review_command

# (command, description, auto_run_on_select)
_SLASH_COMMANDS: tuple[tuple[str, str, bool], ...] = (
    ("/takeover", "Human takeover & E-Stop / 人工抢占急停", True),
    ("/release", "Release control to AI / 交回自主控制权", True),
    ("/caches", "List trajectories / 查看轨迹与审批状态", True),
    ("/pending", "Inspect pending knowledge & cache / 查看待审经验", True),
    ("/approve ", "Approve topic/id, cache:ID or all knowledge / 按ID或all批准", False),
    ("/reject ", "Reject topic/id or cache:ID / 按ID或cache拒绝", False),
    ("/nudge ", "Manual nudge: /nudge dx dy dz (m) / 手动微调", False),
    ("/copy", "Copy entire session transcript / 复制整个会话", True),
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

#chat-scroll {
    height: 1fr;
    padding: 1 2;
    border: none;
}

.chat-entry {
    width: 100%;
    height: auto;
    margin-bottom: 0;
}

.copy-btn {
    width: auto;
    min-width: 10;
    height: 1;
    border: none;
    margin: 0 0 1 0;
    padding: 0 1;
    background: $primary-background;
    color: $text-muted;
}

.copy-btn:hover {
    background: $primary;
    color: $text;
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
        self._exp_engine = ExperienceEngine(space_dir, embodiment_id=backend.embodiment_id)
        self._traj_dir = space_dir / "cache" / "trajectories"
        self._brain = brain
        self._space_dir = space_dir
        self._model_name = model_name
        self._vision_mode = vision_mode
        self._gui = gui
        self._last_note_path: Path | None = None
        self._nudging = False
        self._current_ids: RunIds | None = None
        self._current_task = "Manual control"
        self._busy = False
        self._session_lines: list[str] = []
        self._turn_transcripts: dict[int, list[str]] = {}
        self._turn_counter = 0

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
                yield VerticalScroll(id="chat-scroll")
                yield OptionList(id="slash-menu")
                yield Input(
                    placeholder="Type a task or '/' for commands...",
                    id="prompt-input",
                )
        yield Footer()

    def _copy_text(self, text: str) -> None:
        self.copy_to_clipboard(text)
        clip = shutil.which("clip.exe")
        if clip:
            with contextlib.suppress(OSError):
                subprocess.run([clip], input=text.encode("utf-16le"), check=False, timeout=2)

    def _append_log(
        self, markup: str, *, plain: str | None = None, turn_id: int | None = None
    ) -> None:
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        scroll.mount(Static(markup, markup=True, classes="chat-entry"))
        scroll.scroll_end(animate=False)
        raw = plain if plain is not None else markup
        self._session_lines.append(raw)
        if turn_id is not None:
            self._turn_transcripts.setdefault(turn_id, []).append(raw)

    def _mount_copy_button(self, turn_id: int) -> None:
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        scroll.mount(Button("📋 Copy", id=f"copy-turn-{turn_id}", classes="copy-btn"))
        scroll.scroll_end(animate=False)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid.startswith("copy-turn-"):
            turn_id = int(bid.removeprefix("copy-turn-"))
            text = "\n".join(self._turn_transcripts.get(turn_id, []))
            self._copy_text(text)
            event.button.label = "✓ Copied"

    def on_mount(self) -> None:
        self._populate_plugin_tree()
        mode = "pure-vision RGB-D" if self._vision_mode else "standard"
        self._append_log(
            f"[bold cyan]Welcome to Somi Robotics[/bold cyan] · "
            f"body=[bold]{self._backend.embodiment_id}[/bold] · "
            f"model=[bold]{self._model_name}[/bold] · mode=[bold]{mode}[/bold]",
            plain=(
                f"Welcome to Somi Robotics · body={self._backend.embodiment_id} "
                f"· model={self._model_name} · mode={mode}"
            ),
        )
        self._append_log(
            "[dim]Press F2 anytime for instant Human Takeover (E-Stop), "
            "F3 to Release, F4 to Approve. Type /copy to copy full session.[/dim]",
            plain="Tip: F2 Takeover | F3 Release | F4 Approve | /copy full session",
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
        entries = self._exp_engine.list_all_entries()
        lines = [f"[bold]Knowledge Topics ({len(entries)})[/bold]"]
        for topic, ent in entries[-12:]:
            color = (
                "green"
                if ent.status in ("reviewed", "verified") and ent.human_approved
                else "yellow"
            )
            badge = f"[{color}]{ent.status}[/{color}]"
            ev = f"S:{ent.successes}/F:{ent.failures}"
            lines.append(
                f"• {badge} [cyan]{escape(topic)}[/cyan]/{escape(ent.title)} [dim]({ev})[/dim]"
            )
        if not entries:
            lines.append("[dim]No topic knowledge yet.[/dim]")

        traj_store = MemoryStore(self._space_dir, exp_dir=self._traj_dir)
        caches = [
            n
            for n in traj_store.list_experiences()
            if n.meta.status != "deprecated"
            and n.meta.outcome != "failed"
            and self._arbiter.identity.robot.matches_cache(n.meta.robot_id, n.meta.world_id)
            and replayable(n.meta.steps)
            and (n.meta.status == "draft" or n.meta.reviewed_digest == n.digest())
        ]
        reviewed_caches = sum(1 for n in caches if n.meta.status == "reviewed")
        lines.extend(
            [
                "",
                f"[bold]Trajectory Caches:[/bold] {reviewed_caches} reviewed / {len(caches)} total",
            ]
        )
        return "\n".join(lines)

    def _refresh_memory(self) -> None:
        self.query_one("#memory-info", Static).update(self._memory_summary())

    def action_takeover(self) -> None:
        self._current_ids = self._current_ids or self._arbiter.identity.new_run()
        with self._arbiter.identity.run(ids=self._current_ids):
            self._arbiter.takeover("TUI F2 takeover")
        self._refresh_status()
        self._append_log(
            "[bold yellow]✋ Human Takeover (E-Stop)! Autonomous commands paused.[/bold yellow]",
            plain="✋ Human Takeover (E-Stop)! Autonomous commands paused.",
        )

    def action_release(self) -> None:
        with self._arbiter.identity.run(ids=self._current_ids):
            self._arbiter.release()
        self._current_ids = None
        self._current_task = "Manual control"
        self._refresh_status()
        self._append_log(
            "[bold green]▶ Control released back to autonomous mode.[/bold green]",
            plain="▶ Control released back to autonomous mode.",
        )

    def _run_review_cmd(self, cmd: str) -> None:
        try:
            msgs, self._last_note_path = handle_review_command(
                cmd, self._exp_engine, self._last_note_path
            )
            for m in msgs:
                self._append_log(escape(m), plain=m)
            self._refresh_memory()
        except SomiError as exc:
            self._append_log(f"[red]{escape(str(exc))}[/red]", plain=str(exc))

    def action_approve(self) -> None:
        self._run_review_cmd("/approve")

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
        if text in ("/quit", "/exit"):
            self.exit()
            return
        if text == "/clear":
            scroll = self.query_one("#chat-scroll", VerticalScroll)
            scroll.remove_children()
            self._session_lines.clear()
            self._turn_transcripts.clear()
            return
        if text == "/copy":
            full = "\n".join(self._session_lines)
            self._copy_text(full)
            msg = f"✓ Copied full session ({len(self._session_lines)} lines) to clipboard."
            self._append_log(f"[green]{msg}[/green]", plain=msg)
            return
        if text == "/takeover":
            self.action_takeover()
            return
        if text == "/release":
            self.action_release()
            return
        if text.split()[0] in ("/pending", "/caches", "/approve", "/reject"):
            self._run_review_cmd(text)
            return
        if text.startswith("/nudge"):
            parts = text.split()
            if len(parts) != 4:
                self._append_log(
                    "[yellow]Usage: /nudge dx dy dz (meters)[/yellow]",
                    plain="Usage: /nudge dx dy dz (meters)",
                )
                return
            if not self._arbiter.human_active:
                self._append_log("Use /takeover before /nudge")
                return
            if self._nudging:
                self._append_log("Manual motion in progress")
                return
            self._nudging = True
            self._nudge(parts, self._arbiter.token, self._current_task, self._current_ids)
            return

        if self._arbiter.human_active:
            self._append_log("Use /release before starting another task")
            return
        if self._busy:
            self._append_log(
                "[yellow]Robot is busy. Press F2 to takeover/pause first.[/yellow]",
                plain="Robot is busy. Press F2 to takeover/pause first.",
            )
            return

        self._turn_counter += 1
        turn_id = self._turn_counter
        self._append_log(
            f"\n[bold blue]You:[/bold blue] {escape(text)}", plain=f"You: {text}", turn_id=turn_id
        )
        self._busy = True
        self._current_task = text
        self._current_ids = self._arbiter.identity.new_run()
        self._run_task_worker(text, self._arbiter.token, turn_id, self._current_ids)

    @work(thread=True)
    def _nudge(self, parts: list[str], token: Event, task: str, parent: RunIds | None) -> None:
        with self._arbiter.identity.run(task_id=parent.task_id if parent else None):
            self._execute_nudge(parts, token, task)

    def _execute_nudge(self, parts: list[str], token: Event, task: str) -> None:
        try:
            dx, dy, dz = map(float, parts[1:])
            self._arbiter.ensure_active(token, manual=True)
            x, y, z = self._backend.state()["ee_pos_m"]
            result = self._arbiter.dispatch(
                "move_to_pose",
                {"x": x + dx, "y": y + dy, "z": z + dz, "speed_scale": 0.2},
                actor="human",
                priority=Priority.HUMAN,
                token=token,
            )
            corr = f"nudged ({dx:+.3f}, {dy:+.3f}, {dz:+.3f})m -> {result['reached_pos_m']}"
            reflect_and_save(
                ids=self._arbiter.identity.current,
                task=task,
                embodiment_id=self._backend.embodiment_id,
                tool_calls=[],
                space_dir=self._space_dir,
                human_corrections=[corr],
                completed=False,
                cache_dir=self._traj_dir,
            )
            self.call_from_thread(self._append_log, escape(corr), plain=corr)
        except (SomiError, ValueError) as exc:
            self.call_from_thread(self._append_log, escape(str(exc)), plain=str(exc))
        finally:
            self._nudging = False

    @work(thread=True)
    def _run_task_worker(self, task: str, token: Event, turn_id: int, ids: RunIds) -> None:
        with self._arbiter.identity.run(ids=ids):
            self._execute_task(task, token, turn_id)

    def _execute_task(self, task: str, token: Event, turn_id: int) -> None:
        self._busy = True
        self.call_from_thread(self._refresh_status)

        def write(markup: str, plain: str | None = None) -> None:
            self.call_from_thread(self._append_log, markup, plain=plain, turn_id=turn_id)

        try:
            replay = try_replay_cached(
                task,
                embodiment_id=self._backend.embodiment_id,
                space_dir=self._space_dir,
                arbiter=self._arbiter,
                token=token,
                cache_dir=self._traj_dir,
            )
            if replay.hit:
                msg = (
                    f"⚡ Cache hit! {replay.steps_executed} steps in "
                    f"{replay.elapsed_s}s (LLM calls: 0)"
                )
                write(f"[bold green]{msg}[/bold green]", plain=msg)
                return

            if self._brain is None:
                msg = "No LLM Brain configured (check SOMI_LLM_API_KEY in .env)."
                write(f"[red]{msg}[/red]", plain=msg)
                return

            def on_event(kind: str, data: dict[str, Any]) -> None:
                if kind == "thought":
                    if data["reasoning"]:
                        raw = f"💭 [Turn {data['turn']}] {data['reasoning']}"
                        write(f"[dim]{escape(raw)}[/dim]", plain=raw)
                    if data["content"]:
                        raw = f"🧠 [Turn {data['turn']}] {data['content']}"
                        write(f"[cyan]{escape(raw)}[/cyan]", plain=raw)
                elif kind == "tool":
                    payload = data["payload"]
                    if payload.get("ok"):
                        raw = f"  ▶ {data['tool']}({data['args']}) -> OK"
                        write(f"[green]{escape(raw)}[/green]", plain=raw)
                    else:
                        err = payload["error"]
                        raw = (
                            f"  ✖ {data['tool']}({data['args']}) -> {err['code']}: {err['message']}"
                        )
                        write(f"[red]{escape(raw)}[/red]", plain=raw)

            t0 = time.perf_counter()
            current_ids = self._arbiter.identity.current
            with self._arbiter.task_context(current_ids.task_id, current_ids.run_id):
                result = self._brain.run(
                    task,
                    save_experience=False,
                    on_event=on_event,
                    token=token,
                    replay_feedback=replay.feedback(),
                )
            elapsed = round(time.perf_counter() - t0, 2)
            raw_reply = f"Somi ({result.turns} turns, {elapsed}s): {result.reply}"
            write(
                f"[bold]Somi[/bold] ({result.turns} turns, {elapsed}s): {escape(result.reply)}",
                plain=raw_reply,
            )

            self._arbiter.ensure_active(token)
            if result.tool_calls:
                self._last_note_path = reflect_and_save(
                    ids=self._arbiter.identity.current,
                    task=task,
                    embodiment_id=self._backend.embodiment_id,
                    tool_calls=result.tool_calls,
                    space_dir=self._space_dir,
                    completed=result.completed,
                    allow_replay=not replay.results,
                    summary=result.reply,
                    cache_dir=self._traj_dir,
                )

                self.call_from_thread(self._refresh_memory)
                if self._last_note_path.suffix == ".jsonl":
                    self._last_note_path = None
                    write("Run logged without a replayable trajectory.")
                    return
                draft_msg = f"Saved trajectory cache: {self._last_note_path.name} (F4 to approve)"
                write(f"[dim]{draft_msg}[/dim]", plain=draft_msg)
        except SomiError as exc:
            write(escape(str(exc)), plain=str(exc))
        finally:
            self.call_from_thread(self._mount_copy_button, turn_id)
            if not self._arbiter.human_active:
                self._current_task = "Manual control"
                self._current_ids = None
            self._busy = False
            self.call_from_thread(self._refresh_status)

    def on_unmount(self) -> None:
        self._arbiter.takeover("TUI shutdown")
        self._backend.close()
        if self._gui:
            os._exit(0)
