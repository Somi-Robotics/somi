"""A fixed set of local runtimes controlled through one interactive session."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import Event, RLock
from typing import Any

from somi.contracts.body import BodyProfile
from somi.contracts.brain import Brain, BrainConfig, BrainContext, BrainFactory
from somi.contracts.control import Priority
from somi.contracts.driver import RobotBackend
from somi.contracts.memory import Experience
from somi.contracts.replay import ReplayResult
from somi.core.bus import BusToolRouter, parse_namespaced_tool
from somi.core.errors import ConfigError, GuardRejectionError, SomiError
from somi.core.extensions.loader import builtin_provider
from somi.core.identity import IdentityScope, RobotIdentity, RunIds
from somi.core.registry import CapabilityRegistry
from somi.core.runtime.assembly import SomiRuntime, default_brain_provider
from somi.safety.arbiter import Arbiter
from somi.safety.guard import Charter


@dataclass(frozen=True)
class Member:
    backend: RobotBackend
    arbiter: Arbiter
    charter: Charter
    space_dir: Path
    _exp_engine: Experience | None
    profile: BodyProfile | None = None
    reflection: bool = True

    @property
    def exp_engine(self) -> Experience:
        if self._exp_engine is None:
            raise ConfigError("Experience disabled in minimal mode")
        return self._exp_engine

    @property
    def name(self) -> str:
        return self.arbiter.identity.robot.robot_id

    @classmethod
    def from_runtime(cls, rt: SomiRuntime) -> Member:
        return cls(
            rt.backend,
            rt.arbiter,
            rt.charter,
            rt.space_dir,
            rt._exp_engine,
            rt.body_profile,
            rt.reflection,
        )

    def describe(self) -> str:
        identity = self.arbiter.identity.robot
        return (
            f"{self.name} in {identity.world_id}, local base_link, "
            f"mount xyz_m={identity.mount_pose.xyz_m}, rpy_rad={identity.mount_pose.rpy_rad}\n"
            + (self.profile.to_prompt_summary() if self.profile else self.backend.embodiment_id)
        )


class SomiSession:
    """One task at a time. A focused member owns manual controls and local reviews."""

    def __init__(
        self,
        members: list[Member],
        registry: CapabilityRegistry,
        close: Callable[[], None],
        *,
        scene: str,
        router: BusToolRouter | None = None,
        brain: Brain | None = None,
    ) -> None:
        self.members = {m.name: m for m in members}
        if not members or len(self.members) != len(members) or (len(members) > 1 and not router):
            raise ConfigError("Invalid session membership")
        self.operator_commands: dict[
            str, Callable[[SomiSession, Event, Callable[[str, str], None]], str]
        ] = {}
        self.focus = members[0].name
        self.registry = registry
        self.scene = scene
        self.router = router
        self.brain = brain
        self._close = close
        self._closed = False
        self._lock = RLock()
        self._token = Event()
        self._active: RunIds | None = None
        self.paused: str | None = None
        self.identity = members[0].arbiter.identity
        if router:
            self.identity = IdentityScope(
                RobotIdentity(robot_id="coordinator", world_id=router.world_id)
            )

    @classmethod
    def single(cls, rt: SomiRuntime) -> SomiSession:
        return cls(
            [Member.from_runtime(rt)], rt.registry, rt.close, scene=rt.body_name, brain=rt.brain
        )

    @classmethod
    def shared(
        cls,
        scene: str,
        runtimes: list[SomiRuntime],
        router: BusToolRouter,
        close: Callable[[], None],
        config: BrainConfig | None,
        *,
        client: Any = None,
        brain_factory: BrainFactory | None = None,
        facts: str = "",
    ) -> SomiSession:
        members = [Member.from_runtime(rt) for rt in runtimes]
        registry = router.build_registry()
        names = {parse_namespaced_tool(tool.name)[0] for tool in registry.list_tools()}
        if names != {m.name for m in members} or any(
            rt.bus_node is None or rt.identity.robot.world_id != router.world_id for rt in runtimes
        ):
            raise ConfigError("Router and session members must match")
        session = cls(members, registry, close, scene=scene, router=router)
        if config or brain_factory is not None:
            context = [
                "Coordinate robots using robot_id__tool names. Each base_link is local. "
                "Do not reuse coordinates between robots without a valid transformation. "
                "Check each robot's own observations and constraints.",
                facts,
            ]
            for member in members:
                context.extend((member.describe(), member.charter.to_prompt_summary()))
            if brain_factory is None:
                brain_factory = default_brain_provider().build_brain
            assert brain_factory is not None
            session.brain = brain_factory(
                BrainContext(
                    config=config,
                    registry=registry,
                    arbiter=session,
                    embodiment_id=scene,
                    include_task_hints=False,
                    session_description="\n".join(context),
                    client=client,
                ),
            )
        for member in members:
            member.arbiter.add_takeover_listener(session._interrupted)
        return session

    @property
    def current(self) -> Member:
        return self.members[self.focus]

    @property
    def human_active(self) -> bool:
        return any(m.arbiter.human_active for m in self.members.values())

    def set_cameras(self, robot: str, cameras: list[str]) -> None:
        if robot not in self.members:
            raise ConfigError("Unknown robot")
        policy = self.members[robot].backend.camera_access
        if policy is None:
            raise ConfigError("No camera policy for this robot")
        policy.select(cameras)

    def configure_signals(self, selections: list[str]) -> None:
        for selection in selections:
            robot, sep, value = selection.partition("=")
            if not sep or robot not in self.members or not value:
                raise ConfigError("Expected ROBOT=group1,group2 or ROBOT=none/all")
            policy = self.members[robot].backend.signal_access
            if policy is None:
                raise ConfigError("No body signal policy")
            policy.select(
                policy.installed if value == "all" else [] if value == "none" else value.split(",")
            )

    def configure_cameras(self, selections: list[str]) -> None:
        """Accept robot=wrist_cam,side_cam or robot=none/all for trusted local operators."""
        for selection in selections:
            robot, sep, value = selection.partition("=")
            if not sep or robot not in self.members or not value:
                raise ConfigError("Expected ROBOT=camera,... or ROBOT=none/all")
            access = self.members[robot].backend.camera_access
            if access is None:
                raise ConfigError("No camera policy for this robot")
            self.set_cameras(
                robot,
                list(access.installed)
                if value == "all"
                else []
                if value == "none"
                else value.split(","),
            )

    @property
    def token(self) -> Event:
        return self._token if self.router else self.current.arbiter.token

    def ensure_active(self, token: Event, *, manual: bool = False) -> None:
        if not self.router:
            self.current.arbiter.ensure_active(token, manual=manual)
        elif (
            self._closed
            or token.is_set()
            or token is not self.token
            or self.human_active
            or self.paused
        ):
            raise GuardRejectionError("Session interrupted", rule="session.cancelled")

    def _interrupted(self, task_id: str | None, reason: str) -> None:
        with self._lock:
            self._token.set()
            if self._active:
                self.paused = self._active.task_id

    @contextmanager
    def task(self, ids: RunIds, token: Event) -> Iterator[None]:
        with self.identity.run(ids=ids), ExitStack() as stack:
            with self._lock:
                self.ensure_active(token)
                if self._active:
                    raise SomiError("Session busy")
                for member in self.members.values():
                    stack.enter_context(member.arbiter.task_context(ids.task_id, ids.run_id))
                self._active = ids
            try:
                yield
            finally:
                with self._lock:
                    stack.close()
                    self._active = None

    def dispatch(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        actor: str = "brain",
        priority: Priority = Priority.BRAIN,
        token: Event | None = None,
    ) -> dict[str, Any]:
        if not self.router or token is None or priority != Priority.BRAIN:
            raise SomiError("Expected a coordinated model action")
        self.ensure_active(token)
        ids = self.identity.current
        if ids != self._active or parse_namespaced_tool(tool_name)[0] not in self.members:
            raise SomiError("Tool outside the active session")
        return self.router.dispatch(
            tool_name, args, actor=actor, task_id=ids.task_id, bound_run_id=ids.run_id
        )

    def replay(self, task: str, token: Event) -> ReplayResult:
        if self.router or not self.current.reflection:
            return ReplayResult(hit=False)
        m = self.current
        replay: Callable[..., ReplayResult] = builtin_provider("replay")
        return replay(
            task,
            embodiment_id=m.backend.embodiment_id,
            space_dir=m.space_dir,
            arbiter=m.arbiter,
            token=token,
            cache_dir=m.space_dir / "cache" / "trajectories",
        )

    def takeover(self, ids: RunIds, *, everyone: bool = False) -> None:
        targets = list(self.members.values()) if everyone else [self.current]
        for m in targets:
            with m.arbiter.identity.run(ids=ids.model_copy(update={"robot_id": m.name})):
                m.arbiter.takeover("Session takeover")

    def release(self, ids: RunIds | None) -> None:
        for m in self.members.values():
            if m.arbiter.human_active:
                with m.arbiter.identity.run(
                    ids=ids.model_copy(update={"robot_id": m.name}) if ids else None
                ):
                    m.arbiter.release()
        with self._lock:
            if not self.paused and not self.human_active:
                self._token = Event()

    def resume(self) -> None:
        with self._lock:
            if self.human_active or self._active:
                raise SomiError("Release manual control and wait for cancellation first")
            if not self.router or not self.paused:
                raise SomiError("No paused session")
            self.router.resume_task(self.paused)
            self.paused = None
            self._token = Event()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._token.set()
        try:
            for m in self.members.values():
                if self.router is not None:
                    m.arbiter.remove_takeover_listener(self._interrupted)
                m.arbiter.takeover("Session shutdown")
        finally:
            try:
                if self.router is not None and self.brain is not None:
                    self.brain.close()
            finally:
                self._close()
