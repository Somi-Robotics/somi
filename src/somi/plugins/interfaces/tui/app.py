"""OpenCode / Antigravity-style full-screen terminal UI for Somi Robotics."""

from __future__ import annotations

import contextlib
import math
import shutil
import subprocess
import sys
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
    Header,
    Input,
    OptionList,
    Static,
    TabbedContent,
    TabPane,
    Tree,
)
from textual.widgets.option_list import Option

from somi import i18n
from somi.cli.review import handle_review_command
from somi.contracts.brain import Brain
from somi.contracts.control import Priority
from somi.contracts.driver import RobotBackend
from somi.contracts.feedback import extract_reassessment_reason
from somi.contracts.memory import BrainMemory
from somi.core.errors import SomiError
from somi.core.extensions.loader import builtin_provider
from somi.core.identity import RunIds
from somi.core.registry import CapabilityRegistry
from somi.core.runtime.session import Member, SomiSession
from somi.core.workspace.models import aliases
from somi.i18n import t
from somi.plugins.interfaces.tui.idle_review import IdleReview
from somi.safety.arbiter import Arbiter
from somi.safety.guard import Charter

# (command, description, auto_run_on_select)
_SLASH_COMMANDS: tuple[tuple[str, str, bool], ...] = (
    ("/takeover", "cmd.takeover", True),
    ("/release", "cmd.release", True),
    ("/robots", "cmd.robots", True),
    ("/scene", "cmd.scene", True),
    ("/focus ", "cmd.focus", False),
    ("/body", "cmd.body", True),
    ("/signals ", "cmd.signals", False),
    ("/cameras ", "cmd.cameras", False),
    ("/sensors", "cmd.sensors", True),
    ("/resume", "cmd.resume", True),
    ("/caches", "cmd.caches", True),
    ("/pending", "cmd.pending", True),
    ("/approve ", "cmd.approve", False),
    ("/reject ", "cmd.reject", False),
    ("/nudge ", "cmd.nudge", False),
    ("/copy", "cmd.copy", True),
    ("/clear", "cmd.clear", True),
    ("/quit", "cmd.quit", True),
    ("/help", "cmd.help", True),
    ("/ext ", "cmd.ext", False),
    ("/model ", "cmd.model", False),
    ("/lang ", "cmd.lang", False),
    ("/sidebar", "cmd.sidebar", True),
)

_CSS = """
Screen {
    layout: vertical;
    background: $surface;
}

#status-bar {
    height: 2;
    padding: 0 1;
    background: $primary-background;
    color: $text;
}

#main-split {
    height: 1fr;
}

#sidebar {
    width: 36%;
    max-width: 46;
    min-width: 32;
    border-right: tall $primary;
    background: $panel;
}

#workspace {
    width: 1fr;
    layout: vertical;
}

#welcome {
    height: auto;
    padding: 1 2;
    border-left: thick $accent;
    background: $panel;
    margin: 0 0 1 0;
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
    max-height: 45%;
    margin: 0 1;
    border: tall $primary;
    background: $panel;
}

#prompt-input {
    dock: bottom;
    margin: 0 1 1 1;
    border: tall $accent;
}

#keys, #command-guide {
    height: 1;
    padding: 0 1;
    color: $text-muted;
}
#keys { background: $panel; }
#command-guide { margin: 0 1; }
#guard-info, #memory-info { overflow-y: auto; height: 1fr; }
.info-box {
    padding: 1;
}
"""


class SomiTUI(App[None]):
    """Interactive terminal GUI showing plugins, interfaces, Guard, memory and live Brain."""

    TITLE = "Somi Robotics"
    CSS = _CSS
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("f1", "help", "Help"),
        Binding("f6", "language", "Language"),
        Binding("f8", "sidebar", "Panel"),
        Binding("f2", "takeover", "Takeover", show=True),
        Binding("f3", "release", "Release", show=True),
        Binding("f4", "approve", "Approve Exp", show=True),
        Binding("f10", "quit", "Quit", show=True),
        Binding("ctrl+c", "quit", "Quit", show=False),
    ]

    @classmethod
    def from_session(
        cls, session: SomiSession, *, model_name: str, vision_mode: bool = True
    ) -> SomiTUI:
        return cls(session=session, model_name=model_name, vision_mode=vision_mode)

    def __init__(
        self,
        *,
        backend: RobotBackend | None = None,
        registry: CapabilityRegistry | None = None,
        charter: Charter | None = None,
        arbiter: Arbiter | None = None,
        memory: BrainMemory | None = None,
        brain: Brain | None = None,
        session: SomiSession | None = None,
        space_dir: Path | None = None,
        model_name: str,
        vision_mode: bool,
        gui: bool = False,
    ) -> None:
        super().__init__()
        if session is None:
            # Preserve the original single-body construction API.
            if (
                backend is None
                or arbiter is None
                or charter is None
                or registry is None
                or space_dir is None
            ):
                raise ValueError("Supply a session or the single-robot dependencies")
            engine = builtin_provider("experience")(
                space_dir, embodiment_id=backend.embodiment_id, identity=arbiter.identity
            )
            session = SomiSession(
                [Member(backend, arbiter, charter, space_dir, engine)],
                registry,
                backend.close,
                scene=backend.embodiment_id,
                brain=brain,
            )
        self.session = session
        self._idle_review = IdleReview(session)
        self._cap_registry = session.registry
        self._brain = session.brain
        self._model_name = model_name
        self._vision_mode = vision_mode
        self._last_note_path: Path | None = None
        self._nudging = False
        self._current_ids: RunIds | None = None
        self._current_task = "Manual control"
        self._started = 0.0
        self._panel_override: bool | None = None
        self._busy = False
        self._session_lines: list[str] = []
        self._turn_transcripts: dict[int, list[str]] = {}
        self._turn_counter = 0
        self._status_bar: Static | None = None

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        yield Static(self._status_text(), id="status-bar")
        with Horizontal(id="main-split"):
            with Vertical(id="sidebar"), TabbedContent():
                with TabPane(t("tui.tools"), id="tab-plugins"):
                    yield Tree(t("tui.tree"), id="plugin-tree")
                with TabPane(t("tui.guard"), id="tab-guard"):
                    yield Static(self._guard_summary(), id="guard-info", classes="info-box")
                with TabPane(t("tui.memory"), id="tab-memory"):
                    yield Static(self._memory_summary(), id="memory-info", classes="info-box")
            with Vertical(id="workspace"):
                with VerticalScroll(id="chat-scroll"):
                    yield Static(self._welcome(), id="welcome")
                yield Static(t("tui.guide"), id="command-guide")
                yield OptionList(id="slash-menu")
                yield Input(
                    placeholder=t("tui.prompt"),
                    id="prompt-input",
                )
        yield Static(t("tui.keys"), id="keys")

    def _welcome(self) -> str:
        rows = [
            f"[bold cyan]{t('tui.start')}[/]   "
            f"{t('tui.tool_count', n=len(self._cap_registry.list_tools()))}"
        ]
        for name, member in self.session.members.items():
            rows.append(f"  {escape(name)}  ·  [dim]{escape(member.backend.embodiment_id)}[/]")
        rows.append("")
        rows.append(f"[cyan]/robots   /body   /sensors[/]   {t('tui.try')}")
        if self._brain:
            rows.append(f"[cyan]/model flash[/]   {t('tui.choose')}")
        rows.append(f"[cyan]/help[/]   {t('tui.shortcuts')}")
        if self.session.router:
            rows.append(t("tui.safety_hint"))
        return "\n".join(rows)

    def _copy_text(self, text: str) -> None:
        self.copy_to_clipboard(text)
        if sys.platform == "darwin":
            pbcopy = shutil.which("pbcopy")
            if pbcopy:
                with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                    subprocess.run([pbcopy], input=text.encode("utf-8"), check=False, timeout=2)
                return
        clip = shutil.which("clip.exe")
        if clip:
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                subprocess.run([clip], input=text.encode("utf-16le"), check=False, timeout=2)

    def _update_live_stream(self, markup: str) -> None:
        scroll = self.query_one("#chat-scroll", VerticalScroll)
        existing = self.query("#live-stream-entry")
        if existing:
            widget = existing.first(Static)
            widget.update(markup)
        else:
            scroll.mount(Static(markup, markup=True, id="live-stream-entry", classes="chat-entry"))
        scroll.scroll_end(animate=False)

    def _clear_live_stream(self) -> None:
        for widget in self.query("#live-stream-entry"):
            widget.remove()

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
        scroll.mount(Button(t("tui.copy"), id=f"copy-turn-{turn_id}", classes="copy-btn"))
        scroll.scroll_end(animate=False)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid.startswith("copy-turn-"):
            turn_id = int(bid.removeprefix("copy-turn-"))
            text = "\n".join(self._turn_transcripts.get(turn_id, []))
            self._copy_text(text)
            event.button.label = t("tui.copied")

    def on_mount(self) -> None:
        self._populate_plugin_tree()
        self._layout_panels()
        # The widget stops its timer when removed, before the app unmounts.
        self._status_bar = self.query_one("#status-bar", Static)
        self._status_bar.set_interval(0.5, self._refresh_status)
        self.query_one("#prompt-input", Input).focus()

    def _layout_panels(self, event: events.Resize | None = None) -> None:
        size = event.size if event else self.size
        width = size.width
        self.query_one("#sidebar").display = (
            width >= 96 if self._panel_override is None else self._panel_override and width >= 68
        )
        self.query_one("#keys", Static).update(
            t("tui.narrowest" if width < 54 else "tui.narrow" if width < 78 else "tui.keys")
        )
        self.query_one("#command-guide").display = width >= 72 and size.height >= 18

    def on_resize(self, event: events.Resize) -> None:
        if self.query("#keys"):
            self._layout_panels(event)

    def action_sidebar(self) -> None:
        self._panel_override = not self.query_one("#sidebar").display
        self._layout_panels()

    def action_language(self, lang: str | None = None) -> None:
        i18n.set_lang(lang or ("en" if i18n.get_lang() == "zh-CN" else "zh-CN"))
        tabs = self.query_one(TabbedContent)
        for tab, key in (("plugins", "tools"), ("guard", "guard"), ("memory", "memory")):
            tabs.get_tab("tab-" + tab).label = t("tui." + key)
        tree = self.query_one("#plugin-tree", Tree)
        tree.root.set_label(t("tui.tree"))
        for plugin in tree.root.children:
            for tool in plugin.children:
                if tool.data:
                    name, risk = tool.data
                    tool.set_label(f"[green]{escape(name)}[/] [dim]· {t('tui.' + risk)}[/]")
        self.query_one("#guard-info", Static).update(self._guard_summary())
        self._refresh_memory()
        self._refresh_status()
        self._layout_panels()
        self.query_one("#command-guide", Static).update(t("tui.guide"))
        self.query_one("#welcome", Static).update(self._welcome())
        for button in self.query(".copy-btn").results(Button):
            button.label = t("tui.copy")
        inp = self.query_one("#prompt-input", Input)
        inp.placeholder = t("tui.prompt")
        if self.query_one("#slash-menu").display:
            self._update_slash_menu(inp.value)

    def _supports_command(self, command: str) -> bool:
        current = self.session.current
        if command == "/nudge":
            move = current.name + "__move_to_pose" if self.session.router else "move_to_pose"
            access = current.backend.signal_access
            return (not access or "end_effector" in access.allowed) and any(
                tool.name == move for tool in self.session.registry.list_tools()
            )
        if command in {"/pending", "/approve", "/reject", "/caches"}:
            return current._exp_engine is not None and (command != "/caches" or current.reflection)
        return True

    def action_help(self) -> None:
        groups = {
            "control": "takeover release resume nudge",
            "status": "robots scene focus body sensors cameras signals",
            "review": "pending caches approve reject",
            "ui": "model lang sidebar copy clear help quit",
        }
        usage = {
            "takeover": "[ID|all]",
            "focus": "ID",
            "body": "[ID]",
            "sensors": "[ID]",
            "signals": "ID=group1,group2 | ID=none/all",
            "cameras": "ID=wrist_cam,side_cam | ID=none/all",
            "nudge": "dx dy dz",
            "approve": "[topic/id|cache:ID|all]",
            "reject": "topic/id|cache:ID",
            "model": "[ID]",
            "lang": "en|zh-CN",
        }
        lines = []
        for group, names in groups.items():
            lines.append(t("tui.help_" + group))
            for name in names.split():
                if not self._supports_command("/" + name):
                    continue
                lines.append(f"  /{name} {usage.get(name, '')}  ·  {t('cmd.' + name)}")
        if self.session.router:
            lines.append(t("tui.safety_hint"))
        msg = "\n".join(lines)
        self._append_log(escape(msg), plain=msg)

    def _status_text(self) -> str:
        state = (
            "manual"
            if self.session.human_active
            else "paused"
            if self.session.paused
            else "busy"
            if self._busy
            else "ready"
        )
        color = {"manual": "yellow", "paused": "yellow", "busy": "cyan", "ready": "green"}[state]
        mode = "RGB-D" if self._vision_mode else t("tui.standard")
        label = (
            self.session.focus
            if self.session.router
            else self.session.current.backend.embodiment_id
        )
        timer = f" · {int(time.monotonic() - self._started)}s" if self._busy else ""
        line = (
            f"[bold {color}]● {t('tui.' + state)}[/]{timer} · "
            f"{t('tui.focus')} {escape(label)} · {escape(self.session.scene)}"
        )
        if self._idle_review.job.state != "off":
            phase = self._idle_review.job.state
            if i18n.get_lang() == "zh-CN":
                phase = {
                    "waiting": "等待空闲",
                    "running": "复盘中",
                    "ready": "复盘完成",
                    "skipped": "复盘跳过",
                }.get(phase, phase)
            line += f" · {phase} · 0 API"
        model = escape(self._model_name) if self._brain else t("tui.without_model")
        return f"{line}\n{model} · {mode} · {i18n.get_lang()}"

    def _refresh_status(self) -> None:
        bar = self._status_bar
        if bar is not None and bar.is_attached:
            self._idle_review.poll(self._busy or self._nudging)
            bar.update(self._status_text())

    def _populate_plugin_tree(self) -> None:
        tree = self.query_one("#plugin-tree", Tree)
        tree.clear()
        tree.root.expand()
        registered_tools = {t.name for t in self._cap_registry.list_tools()}
        for spec in self._cap_registry.list_specs():
            p = spec.plugin
            p_node = tree.root.add(f"[bold]{escape(p.id)}[/bold] [dim]v{p.version}[/dim]")
            p_node.expand()
            for tool in spec.tools:
                if tool.name not in registered_tools:
                    continue
                t_node = p_node.add(
                    f"[green]{escape(tool.name.split('__', 1)[-1])}[/green] "
                    f"[dim]· {t('tui.' + tool.safety.risk)}[/dim]"
                )
                t_node.data = (tool.name.split("__", 1)[-1], tool.safety.risk)
                t_node.add_leaf(f"[dim]{escape(tool.summary)}[/dim]")
                for pname, pspec in tool.params.items():
                    unit = f" {pspec.unit.value}" if pspec.unit else ""
                    rng = f" {list(pspec.range)}" if pspec.range else ""
                    t_node.add_leaf(f"• {pname}: {pspec.type}{unit}{rng}")

    def _guard_summary(self) -> str:
        charter = self.session.current.charter
        ws = charter.workspace
        lim = charter.limits
        lines = [
            f"[bold]{t('tui.charter')}[/bold]",
            f"{t('tui.frame')}: {ws.frame}",
            f"X: [{ws.x.min_si():.2f}, {ws.x.max_si():.2f}] m",
            f"Y: [{ws.y.min_si():.2f}, {ws.y.max_si():.2f}] m",
            f"Z: [{ws.z.min_si():.2f}, {ws.z.max_si():.2f}] m",
            "",
            f"[bold]{t('tui.motion')}[/bold]",
            f"{t('tui.speed')}: {lim.max_speed_scale}",
            f"{t('tui.force')}: {lim.max_gripper_force}",
            "",
            f"[bold]{t('tui.zones')}:[/bold] {len(charter.forbidden_zones)}",
            f"[bold]{t('tui.privacy')}:[/bold] {charter.privacy.default_data_level}",
        ]
        return "\n".join(lines)

    def _memory_summary(self) -> str:
        if self.session.current._exp_engine is None:
            return t("tui.empty")
        entries = self.session.current.exp_engine.list_all_entries()
        lines = [f"[bold]{t('tui.topics')} ({len(entries)})[/bold]"]
        for topic, ent in entries[-12:]:
            color = (
                "green"
                if ent.status in ("reviewed", "verified") and ent.human_approved
                else "yellow"
            )
            status = {
                "verified": "verified",
                "reviewed": "reviewed",
                "pending": "pending",
                "draft": "draft_status",
            }.get(ent.status)
            label = t("tui." + status) if status else ent.status
            badge = f"[{color}]{label}[/{color}]"
            ev = f"S:{ent.successes}/F:{ent.failures}"
            lines.append(
                f"• {badge} [cyan]{escape(topic)}[/cyan]/{escape(ent.title)} [dim]({ev})[/dim]"
            )
        if not entries:
            lines.append(t("tui.empty"))

        if not self.session.current.reflection:
            return "\n".join(lines)
        traj_store = builtin_provider("memory")(
            self.session.current.space_dir,
            exp_dir=(self.session.current.space_dir / "cache" / "trajectories"),
        )
        caches = [
            n
            for n in traj_store.list_experiences()
            if n.meta.status != "deprecated"
            and n.meta.outcome != "failed"
            and self.session.current.arbiter.identity.robot.matches_cache(
                n.meta.robot_id, n.meta.world_id
            )
            and builtin_provider("replayable")(n.meta.steps)
            and (n.meta.status == "draft" or n.meta.reviewed_digest == n.digest())
        ]
        reviewed_caches = sum(1 for n in caches if n.meta.status == "reviewed")
        lines.extend(
            [
                "",
                t("tui.caches", n=reviewed_caches, total=len(caches)),
            ]
        )
        return "\n".join(lines)

    def _refresh_memory(self) -> None:
        self.query_one("#memory-info", Static).update(self._memory_summary())

    def action_takeover(self, everyone: bool = False) -> None:
        self._idle_review.cancel()
        self._current_ids = self._current_ids or self.session.identity.new_run()
        self.session.takeover(self._current_ids, everyone=everyone)
        self._refresh_status()
        self._append_log(f"{t('tui.takeover')}: {t('tui.all') if everyone else self.session.focus}")

    def action_release(self) -> None:
        if not self.session.human_active:
            return
        self.session.release(self._current_ids)
        self._current_ids = None
        self._current_task = "Manual control"
        self._refresh_status()
        self._append_log(t("tui.release_paused") if self.session.paused else t("tui.release"))

    def _body_text(self, member: Member) -> str:
        profile = member.profile
        if not profile:
            return member.backend.embodiment_id
        robot = member.arbiter.identity.robot
        body = profile.structure
        mount = robot.mount_pose
        lines = [
            f"{member.name} · {profile.identity.embodiment_id}",
            f"{t('tui.world')}  {robot.world_id} · {body.base_frame}",
            f"{t('tui.mount')}  xyz={mount.xyz_m} m · rpy={mount.rpy_rad} rad",
            f"{t('tui.dof')}  {body.degrees_of_freedom}",
            f"{t('tui.effector')}  {body.end_effector}",
            f"{t('tui.control')}  {profile.motion.control_mode}",
        ]
        if body.gripper_max_opening_m is not None:
            lines.append(f"{t('tui.opening')}  {body.gripper_max_opening_m * 1000:g} mm")
        if body.max_payload_kg is not None:
            lines.append(f"{t('tui.payload')}  {body.max_payload_kg:g} kg")
        lines.append(
            t("tui.sensors") + "  " + (", ".join(s.id for s in profile.sensors) or t("tui.none"))
        )
        if profile.notes:
            lines.extend([t("tui.note"), *profile.notes])
        return "\n".join(lines)

    def _session_command(self, text: str) -> None:
        parts = text.split()
        verb = parts[0]
        if verb == "/signals":
            self.session.configure_signals(parts[1:])
            msg = "\n".join(
                f"{name}: {', '.join(m.backend.signal_access.allowed) or '—'}"
                for name, m in self.session.members.items()
                if m.backend.signal_access
            )
            self._append_log(escape(msg), plain=msg)
            return
        if verb == "/cameras":
            self.session.configure_cameras(parts[1:])
            rows = [
                f"{name}: {', '.join(m.backend.camera_access.allowed) or '—'}"
                for name, m in self.session.members.items()
                if m.backend.camera_access is not None
            ]
            msg = "\n".join(rows)
            self._append_log(escape(msg), plain=msg)
            return
        target = parts[1] if len(parts) > 1 else self.session.focus
        if len(parts) > 2 or (
            len(parts) > 1 and verb not in ("/focus", "/body", "/sensors", "/takeover")
        ):
            raise SomiError(t("tui.invalid"))
        if verb == "/takeover" and target == "all":
            self.action_takeover(everyone=True)
            return
        if verb == "/focus" and len(parts) != 2:
            raise SomiError(t("tui.invalid"))
        if target not in self.session.members:
            raise SomiError(t("tui.unknown_robot"))
        member = self.session.members[target]
        if verb in ("/focus", "/takeover"):
            if self._nudging and target != self.session.focus:
                raise SomiError(t("tui.moving"))
            self.session.focus = target
            self._last_note_path = None
            self.query_one("#guard-info", Static).update(self._guard_summary())
            self._refresh_memory()
            if verb == "/takeover":
                self.action_takeover()
                return
            msg = f"{t('tui.focus_set')}: {target}"
        elif verb == "/robots":
            msg = "\n".join(
                f"{'*' if name == self.session.focus else '-'} {name} · "
                f"{m.backend.embodiment_id} · "
                + (
                    t("tui.manual")
                    if m.arbiter.human_active
                    else t("tui.paused")
                    if self.session.paused
                    else t("tui.busy")
                    if m.arbiter.active_task_id
                    else t("tui.idle")
                )
                for name, m in self.session.members.items()
            )
        elif verb == "/scene":
            msg = (
                f"{self.session.scene} · {t('tui.world')}={self.session.identity.robot.world_id} · "
                + ", ".join(self.session.members)
            )
        elif verb == "/body":
            msg = self._body_text(member)
        elif verb == "/sensors":
            msg = (
                target
                + ": "
                + (
                    (
                        ", ".join(
                            s.id
                            for s in member.profile.sensors
                            if s.type != "rgbd"
                            or member.backend.camera_access is None
                            or s.id in member.backend.camera_access.allowed
                        )
                        or t("tui.none")
                    )
                    if member.profile
                    else t("tui.no_profile")
                )
            )
            access = member.backend.signal_access
            for signal in member.backend.display_signals():
                if not access or signal.group in access.allowed:
                    msg += f"\n{signal.group} · {signal.label} ({signal.unit})"
        else:
            if self.session.human_active or self._busy:
                raise SomiError(t("tui.resume_wait"))
            if not self.session.paused:
                raise SomiError(t("tui.no_pause"))
            self.session.resume()
            msg = t("tui.resumed")
        self._refresh_status()
        self._append_log(escape(msg), plain=msg)

    def _run_review_cmd(self, cmd: str) -> None:
        try:
            msgs, self._last_note_path = handle_review_command(
                cmd, self.session.current.exp_engine, self._last_note_path
            )
            for m in msgs:
                if m == "Nothing pending approval.":
                    m = t("tui.review_empty")
                elif m == "No trajectory caches.":
                    m = t("tui.cache_empty")
                elif m.startswith("Multiple items pending."):
                    m = t("tui.approve_many")
                elif m.startswith("Use /pending and select /approve"):
                    m = t("tui.earlier")
                elif m.startswith("Usage: /reject"):
                    m = t("tui.reject_usage")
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
        verb, space, prefix = value.partition(" ")
        if space and verb == "/ext":
            from somi.cli.commands.ext import dispatch

            self._hide_slash_menu()
            try:
                lines = dispatch(self.session.current.space_dir).splitlines()
            except (SomiError, OSError):
                return
            for line in lines:
                name, sep, label = line.partition("  ")
                if sep and name.startswith(prefix) and name != prefix:
                    menu.add_option(Option(escape(line), id="/ext " + name + " "))
            if menu.option_count:
                menu.highlighted = 0
                menu.display = True
            return
        if space and verb in ("/model", "/lang", "/focus", "/sensors", "/body"):
            if verb == "/model":
                try:
                    choices = aliases()
                except (SomiError, OSError):
                    choices = {}
            elif verb == "/lang":
                choices = {"zh-CN": "中文", "en": "English"}
            else:
                choices = {k: v.backend.embodiment_id for k, v in self.session.members.items()}
            self._hide_slash_menu()
            for name, label in choices.items():
                if name.startswith(prefix) and name != prefix:
                    menu.add_option(Option(f"{name}  ·  {escape(label)}", id=verb + " " + name))
            if menu.option_count:
                menu.highlighted = 0
                menu.display = True
            return
        if not value.startswith("/") or " " in value:
            self._hide_slash_menu()
            return
        prefix = value.lower()
        matches = [
            c
            for c in _SLASH_COMMANDS
            if c[0].strip().lower().startswith(prefix) and self._supports_command(c[0].strip())
        ]
        if not matches:
            self._hide_slash_menu()
            return
        menu.clear_options()
        for cmd, desc, _ in matches:
            menu.add_option(
                Option(
                    f"[bold cyan]{cmd.strip():<10}[/bold cyan] [dim]{escape(t(desc))}[/dim]", id=cmd
                )
            )
        menu.highlighted = 0
        menu.display = True

    def _apply_slash_selection(self, *, complete_only: bool = False) -> bool:
        menu = self.query_one("#slash-menu", OptionList)
        if not menu.display or menu.option_count == 0:
            return False
        idx = menu.highlighted if menu.highlighted is not None else 0
        opt = menu.get_option_at_index(idx)
        cmd = str(opt.id or "")
        self._hide_slash_menu()
        inp = self.query_one("#prompt-input", Input)
        auto_run = next((run for c, _, run in _SLASH_COMMANDS if c == cmd), False)
        if (auto_run or " " in cmd.strip()) and not complete_only and not cmd.startswith("/ext "):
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
            self._apply_slash_selection(complete_only=True)
            event.prevent_default()
            event.stop()

    def on_option_list_option_selected(self, event: OptionList.OptionSelected) -> None:
        if event.option_list.id == "slash-menu":
            self._apply_slash_selection()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        menu = self.query_one("#slash-menu", OptionList)
        if event.value in ("/model", "/lang") and menu.highlighted in (None, 0):
            self._hide_slash_menu()
        if menu.display and self._apply_slash_selection():
            return
        text = event.value.strip()
        event.input.value = ""
        if not text:
            return
        self._execute_command(text)

    @work(thread=True)
    def _extension(self, text: str, space: Path, token: Event) -> None:
        from somi.cli.commands.ext import dispatch

        tokens = text.split(maxsplit=3)
        try:
            plugin = tokens[1] if len(tokens) > 1 else "list"
            op = tokens[2] if len(tokens) > 2 else None
            raw = tokens[3] if len(tokens) > 3 else "{}"
            result = dispatch(space, plugin, op, raw, help_only=raw == "--help", token=token)
        except (SomiError, OSError, ValueError) as exc:
            result = str(exc)
        self.call_from_thread(self._append_log, escape(result), plain=result)

    def _execute_command(self, text: str) -> None:
        parts = text.split()
        if not parts:
            return
        if parts[0] == "/ext":
            self._extension(text, self.session.current.space_dir, self.session.token)
            return
        if text == "/help":
            self.action_help()
            return
        if text == "/sidebar":
            self.action_sidebar()
            return
        if parts[0] == "/lang":
            if len(parts) == 1:
                self.action_language()
            elif len(parts) == 2 and parts[1] in ("en", "zh-CN", "zh"):
                self.action_language("en" if parts[1] == "en" else "zh-CN")
            else:
                self._append_log(t("tui.lang_usage"))
            return
        if parts[0] == "/model":
            try:
                if len(parts) == 1:
                    msg = t(
                        "model.active", model=self._model_name if self._brain else t("tui.offline")
                    )
                    msg += (
                        "\n"
                        + " · ".join(f"{k} → {v}" for k, v in aliases().items())
                        + "\n"
                        + t("tui.model_usage")
                    )
                elif len(parts) != 2:
                    msg = t("tui.model_usage")
                elif self._busy or self._nudging:
                    msg = t("tui.model_busy")
                elif self._brain is None:
                    msg = t("tui.no_brain")
                else:
                    self._model_name = self._brain.select_model(parts[1])
                    msg = t("model.active", model=self._model_name)
                    self._refresh_status()
            except (OSError, SomiError) as exc:
                msg = str(exc)
            self._append_log(escape(msg), plain=msg)
            return
        if text in ("/quit", "/exit"):
            self.exit()
            return
        if text == "/clear":
            scroll = self.query_one("#chat-scroll", VerticalScroll)
            scroll.query(".chat-entry, .copy-btn, #live-stream-entry").remove()
            self._session_lines.clear()
            self._turn_transcripts.clear()
            return
        if text == "/copy":
            full = "\n".join(self._session_lines)
            self._copy_text(full)
            msg = t("tui.full_copy", count=len(self._session_lines))
            self._append_log(f"[green]{msg}[/green]", plain=msg)
            return
        if text.split()[0] in (
            "/scene",
            "/robots",
            "/focus",
            "/body",
            "/sensors",
            "/signals",
            "/cameras",
            "/takeover",
            "/resume",
        ):
            try:
                self._session_command(text)
            except SomiError as exc:
                self._append_log(escape(str(exc)))
            return
        if text == "/release":
            self.action_release()
            return
        if text.split()[0] in ("/pending", "/caches", "/approve", "/reject"):
            self._run_review_cmd(text)
            return
        if parts[0] == "/nudge":
            parts = text.split()
            if len(parts) != 4:
                self._append_log(
                    t("tui.nudge"),
                    plain=t("tui.nudge"),
                )
                return
            if not self.session.current.arbiter.human_active:
                self._append_log(t("tui.nudge_first"))
                return
            if self._nudging:
                self._append_log(t("tui.moving"))
                return
            self._nudging = True
            self._nudge(
                parts, self.session.current.arbiter.token, self._current_task, self._current_ids
            )
            return

        if text.startswith("/"):
            self._append_log(t("tui.unknown"))
            return
        if self.session.human_active:
            self._append_log(t("tui.release_first"))
            return
        if self.session.paused:
            self._append_log(t("tui.resume_first"))
            return
        if self._busy:
            self._append_log(
                t("tui.wait"),
                plain=t("tui.wait"),
            )
            return

        self._turn_counter += 1
        turn_id = self._turn_counter
        self._append_log(
            f"\n[bold blue]{t('tui.you')}:[/bold blue] {escape(text)}",
            plain=f"{t('tui.you')}: {text}",
            turn_id=turn_id,
        )
        self._started = time.monotonic()
        self._busy = True
        self._current_task = text
        self._current_ids = self.session.identity.new_run()
        self._idle_review.begin(self.session.token)
        self._run_task_worker(text, self.session.token, turn_id, self._current_ids)

    @work(thread=True)
    def _nudge(self, parts: list[str], token: Event, task: str, parent: RunIds | None) -> None:
        with self.session.current.arbiter.identity.run(task_id=parent.task_id if parent else None):
            self._execute_nudge(parts, token, task)

    def _execute_nudge(self, parts: list[str], token: Event, task: str) -> None:
        try:
            try:
                dx, dy, dz = map(float, parts[1:])
                if not all(math.isfinite(v) for v in (dx, dy, dz)):
                    raise ValueError
            except ValueError as exc:
                raise SomiError(t("tui.bad_step")) from exc
            self.session.current.arbiter.ensure_active(token, manual=True)
            current = self.session.current
            if not self._supports_command("/nudge"):
                raise SomiError("Device does not support move_to_pose")
            access = current.backend.signal_access
            versions = access.versions() if access else {}
            position = current.backend.state().get("ee_pos_m")
            if position is None or (access and "end_effector" in access.denied(versions)):
                raise SomiError("End effector unavailable")
            x, y, z = position
            result = self.session.current.arbiter.dispatch(
                "move_to_pose",
                {"x": x + dx, "y": y + dy, "z": z + dz, "speed_scale": 0.2},
                actor="human",
                priority=Priority.HUMAN,
                token=token,
            )
            corr = f"{t('tui.nudged')} ({dx:+.3f}, {dy:+.3f}, {dz:+.3f})m -> "
            corr += str(result.get("reached_pos_m", "unverified"))
            if self.session.current.reflection:
                builtin_provider("reflect_and_save")(
                    ids=self.session.current.arbiter.identity.current,
                    task=task,
                    embodiment_id=self.session.current.backend.embodiment_id,
                    tool_calls=[],
                    space_dir=self.session.current.space_dir,
                    human_corrections=[corr],
                    completed=False,
                    cache_dir=(self.session.current.space_dir / "cache" / "trajectories"),
                )
            self.call_from_thread(self._append_log, escape(corr), plain=corr)
        except (SomiError, ValueError) as exc:
            self.call_from_thread(self._append_log, escape(str(exc)), plain=str(exc))
        finally:
            self._nudging = False

    @work(thread=True)
    def _run_task_worker(self, task: str, token: Event, turn_id: int, ids: RunIds) -> None:
        self._busy = True
        self.call_from_thread(self._refresh_status)

        def write(markup: str, plain: str | None = None) -> None:
            self.call_from_thread(self._append_log, markup, plain=plain, turn_id=turn_id)

        try:
            with self.session.task(ids, token):
                replay = self.session.replay(task, token)
                if replay.hit:
                    msg = t("tui.cache_hit", steps=replay.steps_executed, seconds=replay.elapsed_s)
                    write(f"[bold green]{msg}[/bold green]", plain=msg)
                    return

                if self._brain is None:
                    msg = t("tui.no_brain")
                    write(f"[red]{msg}[/red]", plain=msg)
                    return

                stream_buf: dict[str, Any] = {
                    "turn": None,
                    "reasoning": "",
                    "content": "",
                    "last_ui": 0.0,
                }

                def on_event(kind: str, data: dict[str, Any]) -> None:
                    if kind == "stream_delta":
                        if stream_buf["turn"] != data["turn"]:
                            stream_buf["turn"] = data["turn"]
                            stream_buf["reasoning"] = ""
                            stream_buf["content"] = ""
                        dk = data["kind"]
                        if dk == "reasoning":
                            stream_buf[dk] = True
                        else:
                            stream_buf[dk] += str(data["text"])
                        now = time.monotonic()
                        if now - float(stream_buf["last_ui"]) >= 0.12:
                            stream_buf["last_ui"] = now
                            parts: list[str] = []
                            if stream_buf["reasoning"]:
                                r_raw = f"{t('tui.waiting')} · {data['turn']}"
                                parts.append(f"[dim]{escape(r_raw)}[/dim]")
                            if stream_buf["content"]:
                                c_raw = (
                                    f"🧠 {t('tui.round')} {data['turn']} · {stream_buf['content']}"
                                )
                                parts.append(f"[cyan]{escape(c_raw)}[/cyan]")
                            if parts:
                                self.call_from_thread(self._update_live_stream, "\n".join(parts))
                    elif kind == "thought":
                        self.call_from_thread(self._clear_live_stream)
                        stream_buf["reasoning"] = ""
                        stream_buf["content"] = ""
                        if data["content"]:
                            stream_buf["pending"] = data["content"]
                    elif kind == "tool":
                        self.call_from_thread(self._clear_live_stream)
                        if pending := stream_buf.pop("pending", None):
                            raw = f"{t('tui.round')} {data['turn']} · {pending}"
                            write(f"[cyan]{escape(raw)}[/cyan]", plain=raw)
                        payload = data["payload"]
                        if payload.get("ok"):
                            raw = f"  ▶ {data['tool']}({data['args']}) -> OK"
                            write(f"[green]{escape(raw)}[/green]", plain=raw)

                            warning = extract_reassessment_reason(payload.get("result", {}))
                            if warning:
                                msg = t("tui.warning") + " · " + warning
                                write(f"[yellow]{escape(msg)}[/]", plain=msg)
                        else:
                            err = payload["error"]
                            raw = f"  ✖ {data['tool']}({data['args']}) -> {err['code']}: " + str(
                                err["message"]
                            )
                            write(f"[red]{escape(raw)}[/red]", plain=raw)

                t0 = time.perf_counter()
                result = self._brain.run(
                    task,
                    save_experience=False,
                    on_event=on_event,
                    token=token,
                    replay_feedback=replay.feedback(),
                )
            self.session.ensure_active(token)
            elapsed = round(time.perf_counter() - t0, 2)
            raw_reply = f"Somi ({result.turns} {t('tui.turns')}, {elapsed}s): {result.reply}"
            write(f"[bold]{escape(raw_reply)}[/]", plain=raw_reply)

            if not result.completed:
                write(t("tui.limit"))
            if result.tool_calls and not self.session.router and self.session.current.reflection:
                self._last_note_path = builtin_provider("reflect_and_save")(
                    ids=ids,
                    task=task,
                    embodiment_id=self.session.current.backend.embodiment_id,
                    tool_calls=result.tool_calls,
                    space_dir=self.session.current.space_dir,
                    completed=result.completed,
                    allow_replay=not replay.results,
                    summary=result.reply,
                    cache_dir=(self.session.current.space_dir / "cache" / "trajectories"),
                )

                self.call_from_thread(self._refresh_memory)
                if self._last_note_path.suffix == ".jsonl":
                    self._last_note_path = None
                    write(t("tui.logged"))
                    return
                draft_msg = t("tui.draft", name=self._last_note_path.name)
                write(f"[dim]{draft_msg}[/dim]", plain=draft_msg)
        except SomiError as exc:
            message = t("tui.cancelled") if token.is_set() else str(exc)
            write(escape(message), plain=message)
        except Exception as exc:
            # Provider errors can contain secrets. Keep the terminal usable.
            write(t("tui.error", error=type(exc).__name__))
        finally:
            self.call_from_thread(self._clear_live_stream)
            self.call_from_thread(self._mount_copy_button, turn_id)
            if not self.session.human_active:
                self._current_task = "Manual control"
                self._current_ids = None
            self._busy = False
            self.call_from_thread(self._idle_review.finish, ids)
            self.call_from_thread(self._refresh_status)

    def on_unmount(self) -> None:
        self._idle_review.close()
        self._status_bar = None
        self.session.close()
