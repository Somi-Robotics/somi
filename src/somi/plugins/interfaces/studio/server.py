"""Authenticated loopback transport. One writer, one task, no implicit retries."""

from __future__ import annotations

import json
import secrets
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from somi.contracts.view import View, ViewSource
from somi.core.errors import SomiError
from somi.core.extensions.catalog import PluginCatalog
from somi.core.identity import RunIds
from somi.core.runtime.session import SomiSession
from somi.plugins.interfaces.studio.browser import open_browser
from somi.plugins.interfaces.studio.commands import execute_local, tools
from somi.plugins.interfaces.studio.library import library_items
from somi.plugins.interfaces.studio.telemetry import TelemetryOnly, read_signals

STATIC = Path(__file__).with_name("resources")
FILES = {
    "/": ("index.html", "text/html"),
    "/studio.js": ("studio.js", "text/javascript"),
    "/studio.css": ("studio.css", "text/css"),
}


class Studio:
    def __init__(
        self,
        session: SomiSession,
        world: ViewSource | None,
        cat: PluginCatalog,
        workspace: str,
        model: str | None,
    ):
        self.session = session
        self.world = world
        self.schema = {k: m.backend.display_signals() for k, m in session.members.items()}
        self.frames: View = world.open_view(self.signals) if world else TelemetryOnly(self.signals)
        self.replaying = False
        self.model = model
        self.secret = secrets.token_urlsafe(32)
        self.lock = threading.RLock()
        self.partial = ""
        self.active: RunIds | None = None
        self.job: threading.Thread | None = None
        self.writer = ""
        self.expires = 0.0
        self.revision = 0
        self.closing = False
        self.messages: deque[dict[str, str]] = deque(maxlen=150)
        self.events: deque[dict[str, Any]] = deque(maxlen=100)
        self.subs = [m.arbiter.events.subscribe() for m in session.members.values()]
        self.meta = dict(
            workspace=workspace,
            scene=session.scene,
            model=model,
            cameras=sorted(self.frames.cameras),
            tools=len(session.registry.list_tools()),
            capabilities=[
                dict(name=t.name, summary=t.summary, params=list(t.params))
                for t in session.registry.list_tools()
            ],
            commands=list(session.operator_commands),
            robot_tools=tools(session),
            displays={
                k: [item.model_dump(mode="json") for item in specs]
                for k, specs in self.schema.items()
            },
            signals=[item.model_dump(mode="json") for item in next(iter(self.schema.values()))]
            if all(specs == next(iter(self.schema.values())) for specs in self.schema.values())
            else [],
            camera_owners={
                camera: [robot, name]
                for robot, m in session.members.items()
                if m.backend.camera_access
                for name in m.backend.camera_access.installed
                for camera in [
                    robot + "__" + name
                    if session.router and robot + "__" + name in self.frames.cameras
                    else name
                ]
                if camera in self.frames.cameras
            },
            plugins=[
                dict(
                    id=r.id,
                    kind=r.manifest.kind,
                    name=r.manifest.name,
                    summary=r.manifest.summary,
                    requires=r.manifest.requires_modules,
                    dependencies=r.dependency_summary(),
                    version=r.manifest.version,
                    source=r.source,
                    missing=r.missing_modules,
                )
                for r in cat.plugins.values()
            ],
        )

    def expire(self) -> None:
        """Cancel a running simulation task when its writer stops polling."""
        with self.lock:
            if self.writer and time.monotonic() >= self.expires:
                self.writer = ""
                self.revision += 1
                if self.active and not self.session.human_active:
                    self.session.takeover(self.active, everyone=True)

    def signals(self) -> dict[str, Any]:
        return {
            name: read_signals(m.backend, self.schema[name])
            for name, m in self.session.members.items()
        }

    def seek(self, tab: str, tick: object) -> dict[str, Any]:
        with self.lock:
            snap = self.frames.seek(tick) if tick is not None else None
            if tab == self.writer and self.replaying != (snap is not None):
                self.replaying = snap is not None
                self.revision += 1
            if snap is None:
                return {"revision": self.revision}
            return dict(
                revision=self.revision,
                tick=snap.tick,
                sim_time=snap.seconds,
                robots=snap.signals,
                events=[e for e in self.events if e["at"] <= snap.at],
            )

    def state(self, tab: str) -> dict[str, Any]:
        with self.lock:
            self.expire()
            now = time.monotonic()
            if not self.writer:
                self.replaying = False
                self.writer = tab
                self.revision += 1
            writer = self.writer == tab
            if writer:
                self.expires = now + 6
            incoming = [event for sub in self.subs for event in sub.poll()]
            for e in sorted(incoming, key=lambda event: event.monotonic_ns):
                self.events.append(
                    dict(
                        robot=e.robot_id,
                        name=e.name,
                        tool=e.tool,
                        seq=e.sequence,
                        task=e.task_id,
                        at=e.monotonic_ns // 1_000_000,
                        run=e.run_id,
                        action=e.action_id,
                    )
                )
            session = self.session
            return dict(
                **self.frames.snapshot(),
                events=list(self.events),
                dropped=sum(s.dropped for s in self.subs),
                messages=list(self.messages),
                busy=bool(self.active),
                partial=self.partial,
                active_run=self.active.run_id if self.active else None,
                manual=session.human_active,
                paused=bool(session.paused),
                renderer_error=self.frames.failed,
                writer=writer,
                revision=self.revision,
            )

    def command(self, tab: str, data: dict[str, Any]) -> None:
        with self.lock:
            session = self.session
            action = data.get("action")
            if (
                self.closing
                or (self.replaying and action != "takeover")
                or tab != self.writer
                or time.monotonic() >= self.expires
                or data.get("revision") != self.revision
            ):
                raise ValueError("控制权或状态已变化，请刷新核实")
            self.revision += 1
            if action == "signal_access":
                robot = data.get("robot")
                names = data.get("signals")
                if (
                    not isinstance(robot, str)
                    or robot not in session.members
                    or not isinstance(names, list)
                    or not all(isinstance(n, str) for n in names)
                ):
                    raise ValueError
                policy = session.members[robot].backend.signal_access
                if policy is None:
                    raise ValueError
                policy.select(names)
                return
            if action == "camera_access":
                robot = data.get("robot")
                cameras = data.get("cameras")
                if (
                    not isinstance(robot, str)
                    or robot not in session.members
                    or not isinstance(cameras, list)
                    or not all(isinstance(c, str) for c in cameras)
                ):
                    raise ValueError
                session.set_cameras(robot, cameras)
                return
            if action == "takeover":
                session.takeover(self.active or session.identity.new_run(), everyone=True)
                return
            if self.active:
                raise ValueError("请等待当前任务结束")
            if action == "release":
                session.release(None)
                return
            if action == "resume":
                session.resume()
                return
            if action != "task" or session.human_active or session.paused:
                raise ValueError("请先释放接管并确认恢复")
            text = data.get("text")
            channel = data.get("channel")
            if (
                not isinstance(text, str)
                or not text.strip()
                or len(text) > 4000
                or not isinstance(channel, str)
                or not 0 < len(channel) <= 64
            ):
                raise ValueError("任务格式错误")
            text = text.strip()
            if not text.startswith("/") and (not self.model or not session.brain):
                raise ValueError("未启用模型。可用 /state，或用 --model flash 启动")
            ids = session.identity.new_run()
            self.messages.append(dict(channel=channel, role="user", text=text, run=ids.run_id))
            self.active = ids
            self.job = threading.Thread(
                target=self.execute, args=(text, channel, ids, session.token), daemon=True
            )
            try:
                self.job.start()
            except BaseException:
                self.active = None
                raise

    def execute(self, text: str, channel: str, ids: RunIds, token: threading.Event) -> None:
        s = self.session

        def post(role: str, message: str) -> None:
            with self.lock:
                self.messages.append(
                    dict(channel=channel, role=role, text=message[:8000], run=ids.run_id)
                )

        def event(kind: str, data: dict[str, Any]) -> None:
            if kind == "stream_delta" and data.get("kind") == "content":
                with self.lock:
                    if not token.is_set():
                        self.partial = (self.partial + str(data["text"]))[:8000]
            elif kind == "tool":
                with self.lock:
                    self.partial = ""
                post("tool", str(data["tool"]) + (" ✓" if data["payload"].get("ok") else " · 失败"))
            elif kind == "turn":
                post("tool", f"模型请求 · 第 {data['turn']} 轮")

        try:
            with s.task(ids, token):
                if text.startswith("/"):
                    execute_local(s, text, token, post)
                else:
                    assert s.brain is not None
                    reply = s.brain.run(text, token=token, on_event=event, save_experience=False)
                    s.ensure_active(token)
                    with self.lock:
                        self.partial = ""
                        post("reply", reply.reply or "没有最终回复")
                    if not reply.completed:
                        post("tool", "达到轮次限制，结果待核实")
        except ValueError:
            post("error", "检查指令格式 · /state 或 /move 机器人 x y z（本机坐标，米）")
        except SomiError as exc:
            post("error", f"任务未完成 · {exc.code} · 请核实当前状态")
        except Exception:
            post("error", "任务异常，结果待核实。请检查本地运行环境。")
        finally:
            with self.lock:
                self.active = None
                self.partial = ""
                self.revision += 1

    def close(self) -> None:
        with self.lock:
            self.closing = True
            if self.active:
                self.session.takeover(self.active, everyone=True)
        self.frames.close()
        if self.job:
            self.job.join()
        for sub in self.subs:
            sub.close()


class Handler(BaseHTTPRequestHandler):
    server: Server
    timeout = 5

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def send(
        self,
        content: bytes,
        mime: str = "application/json",
        status: int = 200,
        tick: int | None = None,
    ) -> None:
        self.send_response(status)
        if tick is not None:
            self.send_header("X-Somi-Tick", str(tick))
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' blob:; "
            "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
            "object-src 'none'; base-uri 'none'",
        )
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self) -> None:
        address = self.server.address
        if self.path == "/" and self.headers.get("Host") == address.replace(
            "127.0.0.1", "localhost"
        ):
            self.send_response(307)
            self.send_header("Location", f"http://{address}/")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        if self.headers.get("Host") != address or self.path not in FILES:
            return self.send(b"{}", status=404)
        name, mime = FILES[self.path]
        self.send((STATIC / name).read_bytes(), mime + "; charset=utf-8")

    def do_POST(self) -> None:
        studio: Studio = self.server.studio
        tab = self.headers.get("X-Studio-Tab", "")
        if (
            self.headers.get("Host") != self.server.address
            or self.headers.get("Origin") != "http://" + self.server.address
            or self.headers.get_content_type() != "application/json"
            or not 1 <= len(tab) <= 64
            or not secrets.compare_digest(
                self.headers.get("Authorization", "").encode(), ("Bearer " + studio.secret).encode()
            )
        ):
            return self.send(b"{}", status=403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 32768:
                raise ValueError
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError
            if self.path == "/state":
                result = studio.state(tab)
            elif self.path == "/library":
                section = body.get("section")
                if not isinstance(section, str) or section not in (
                    "experience",
                    "pending",
                    "caches",
                    "guard",
                ):
                    raise ValueError
                result = {}
                for name, member in studio.session.members.items():
                    try:
                        result[name] = library_items(member, section)
                    except (OSError, ValueError, SomiError):
                        result[name] = None
            elif self.path == "/meta":
                result = studio.meta
            elif self.path == "/seek":
                result = studio.seek(tab, body.get("at", False))
            elif self.path == "/frame":
                frame = studio.frames.get(str(body.get("name")), body.get("view"), body.get("at"))
                if frame is None or frame[0] == body.get("tick"):
                    return self.send(b"", status=204)
                return self.send(frame[1], "image/png", tick=frame[0])
            elif self.path == "/command":
                studio.command(tab, body)
                result = {"ok": True, "revision": body["revision"] + 1}
            else:
                return self.send(b"{}", status=404)
            self.send(json.dumps(result, allow_nan=False).encode())
        except (ValueError, SomiError, RecursionError) as exc:
            message = (
                str(exc)
                if type(exc) is ValueError and str(exc).startswith(("控制", "请", "任务", "未启用"))
                else "请求未执行，请核实状态"
            )
            self.send(json.dumps({"error": message}).encode(), status=409)


class Server(ThreadingHTTPServer):
    def service_actions(self) -> None:
        self.studio.expire()

    def __init__(self, studio: Studio, port: int):
        super().__init__(("127.0.0.1", port), Handler)
        self.studio = studio
        self.address = f"127.0.0.1:{self.server_port}"


def serve(
    session: SomiSession,
    world: ViewSource | None,
    cat: PluginCatalog,
    workspace: str,
    model: str | None,
    port: int,
    browser: bool,
) -> None:
    studio = Studio(session, world, cat, workspace, model)
    try:
        with Server(studio, port) as server:
            url = f"http://{server.address}/#{studio.secret}"
            print("Somi Studio · local access link / 私密访问链接，请勿分享", flush=True)
            print(url, flush=True)
            studio.frames.start()
            if browser:
                threading.Thread(target=open_browser, args=(url,), daemon=True).start()
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        studio.close()
