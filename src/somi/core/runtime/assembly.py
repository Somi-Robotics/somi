"""Unified runtime builder assembling Somi's HAL, Guard, Arbiter, Memory and Brain."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field
from functools import cached_property
from importlib.metadata import distribution
from pathlib import Path
from types import ModuleType

from somi.contracts.body import BodyProfile
from somi.contracts.brain import Brain, BrainConfig, BrainContext, BrainFactory, BrainMode
from somi.contracts.control import Controller
from somi.contracts.driver import RobotBackend
from somi.contracts.memory import BrainMemory, Experience, ExperienceScorer, TopicStore
from somi.contracts.perception import RGBDDetector
from somi.core.access.sensor_access import CameraAccess, SignalAccess
from somi.core.audit import AuditEvent, AuditLogger
from somi.core.bus import SomiBus, SomiNode
from somi.core.errors import ConfigError
from somi.core.events import EventStream
from somi.core.extensions.catalog import PluginCatalog
from somi.core.extensions.lifecycle import ManagedCapability, prepare_provider
from somi.core.extensions.loader import builtin_provider
from somi.core.extensions.permissions import CapabilityHost, authorize, load_grants
from somi.core.extensions.process import process_handlers
from somi.core.identity import IdentityScope, MountPose, RobotIdentity
from somi.core.registry import CapabilityRegistry
from somi.core.runtime.evidence import EvidenceStore
from somi.core.runtime.lifecycle import startup
from somi.core.runtime.skills import Skills
from somi.core.scheduler.leases import Leases
from somi.core.workspace.paths import ensure_vault
from somi.safety.arbiter import Arbiter
from somi.safety.guard import Charter, Guard


def default_brain_provider() -> ModuleType:
    """Only resolve the host distribution's own entry point, never third-party namesakes."""
    for entry in distribution("somi").entry_points:
        if entry.group == "somi.brains" and entry.name == "default":
            provider = entry.load()
            if isinstance(provider, ModuleType):
                return provider
    raise ConfigError("Missing default brain provider. Reinstall Somi.")


@dataclass
class SomiRuntime:
    space_dir: Path
    traj_dir: Path
    identity: IdentityScope
    body_name: str
    body_profile: BodyProfile
    charter: Charter
    audit: AuditLogger
    registry: CapabilityRegistry
    backend: RobotBackend
    guard: Guard
    arbiter: Arbiter
    _memory: BrainMemory | None
    _exp_engine: Experience | None
    brain: Brain | None
    brain_config: BrainConfig | None
    reflection: bool = True
    controller_factory: Callable[[SomiRuntime], Controller] | None = None
    catalog: PluginCatalog = field(default_factory=PluginCatalog.discover)
    bus_node: SomiNode | None = None
    builtin_simulation: bool = field(default=False, init=False)
    _closed: bool = field(default=False, init=False)
    _plugins: dict[str, tuple[str, set[str], ExitStack]] = field(default_factory=dict, init=False)

    @property
    def memory(self) -> BrainMemory:
        if self._memory is None:
            raise ConfigError("Memory disabled for this runtime")
        return self._memory

    @property
    def exp_engine(self) -> Experience:
        if self._exp_engine is None:
            raise ConfigError("Experience disabled for this runtime")
        return self._exp_engine

    @property
    def cameras(self) -> CameraAccess:
        assert self.backend.camera_access is not None
        return self.backend.camera_access

    @property
    def events(self) -> EventStream:
        return self.audit.events

    @cached_property
    def skills(self) -> Skills:
        return Skills(self._exp_engine)

    @property
    def leases(self) -> Leases:
        return self.arbiter.leases

    @cached_property
    def evidence(self) -> EvidenceStore:
        return EvidenceStore(self.identity.robot.world_id, self.identity.robot.robot_id)

    @cached_property
    def controller(self) -> Controller:
        factory: Callable[[SomiRuntime], Controller] = self.controller_factory or builtin_provider(
            "controller"
        )
        return factory(self)

    @classmethod
    def build(
        cls,
        *,
        space_dir: Path,
        body: str = "arm6dof",
        gui: bool = False,
        minimal: bool = False,
        experience: bool = True,
        memory_enabled: bool = True,
        reflection: bool | None = None,
        controller_factory: Callable[[SomiRuntime], Controller] | None = None,
        vision: bool = True,
        vision_detector: RGBDDetector | None = None,
        topic_store: TopicStore | None = None,
        experience_scorer: ExperienceScorer | None = None,
        brain_memory: BrainMemory | None = None,
        max_turns: int = 32,
        include_task_hints: bool = True,
        audit_filename: str = "session.jsonl",
        dotenv_path: Path | None = None,
        require_brain: bool = True,
        brain_mode: BrainMode | None = None,
        brain_factory: BrainFactory | None = None,
        robot_id: str | None = None,
        world_id: str | None = None,
        backend_override: RobotBackend | None = None,
        mount_pose: MountPose | None = None,
        catalog: PluginCatalog | None = None,
    ) -> SomiRuntime:
        """Assemble one robot. Ownership transfers to the runtime only on success.

        Injected memory adapters remain caller-owned.
        Explicit brain_mode wins over legacy require_brain. A custom factory
        supplies its own configuration and is never called in disabled mode.
        """
        cat = catalog if catalog is not None else PluginCatalog.discover()
        robot = cat.get_robot(body)
        if minimal:
            if (
                robot.spec.capabilities
                or brain_mode not in (None, "disabled")
                or any(
                    item is not None
                    for item in (
                        brain_factory,
                        brain_memory,
                        topic_store,
                        experience_scorer,
                        vision_detector,
                    )
                )
            ):
                raise ConfigError("Minimal mode accepts a driver without optional capabilities")
            brain_mode = "disabled"
            experience = memory_enabled = False
        if not experience and (topic_store is not None or experience_scorer is not None):
            raise ConfigError("Experience adapters require experience")
        if not memory_enabled and brain_memory is not None:
            raise ConfigError("Memory adapter requires memory")
        if reflection is None:
            reflection = experience and memory_enabled
        if reflection and not (experience and memory_enabled):
            raise ConfigError("Reflection requires memory and experience")
        ensure_vault(space_dir)

        mode: BrainMode = (
            brain_mode if brain_mode is not None else ("required" if require_brain else "auto")
        )
        if mode not in ("required", "auto", "disabled"):
            raise ConfigError(f"Invalid brain mode: {mode}")
        brain_config: BrainConfig | None = None
        if mode != "disabled" and brain_factory is None:
            provider = default_brain_provider()
            brain_config = provider.resolve_brain_config(mode, dotenv_path, max_turns)
            if brain_config is not None:
                brain_factory = provider.build_brain

        driver_if, body_yaml = robot.interface_path, robot.body_path
        body_profile = BodyProfile.from_yaml(body_yaml)
        has_rgbd = any(s.type == "rgbd" for s in body_profile.sensors)
        registry = CapabilityRegistry()
        registry.load_yaml(
            driver_if,
            exclude_tools={"get_scene_objects"} if minimal or (vision and has_rgbd) else None,
        )
        telemetry = body_profile.identity.environment == "hardware"
        telemetry_type = (
            builtin_provider("telemetry")
            if telemetry
            or (
                backend_override is not None
                and getattr(backend_override, "commissioning", False) is True
            )
            else None
        )
        if telemetry:
            if (
                type(backend_override) is not telemetry_type
                or robot.spec.capabilities
                or vision_detector is not None
            ):
                raise ConfigError("Hardware requires an explicit read-only telemetry adapter")
            tools = registry.list_tools()
            if (
                len(tools) != 1
                or tools[0].name != "get_body_state"
                or not tools[0].safety.read_only
            ):
                raise ConfigError("Hardware may only expose read-only get_body_state")
        elif telemetry_type is not None:
            raise ConfigError("Telemetry requires a hardware profile")
        selected = []
        experience_tools: set[str] = set()
        for cap in cat.capabilities.values():
            if minimal or telemetry or cap.plugin.source != "builtin":
                continue
            if experience and cap.spec.builtin_kind == "experience":
                spec = registry.load_yaml(cap.interface_path)
                experience_tools.update(tool.name for tool in spec.tools)
            elif cap.spec.builtin_kind == "vision" and vision and has_rgbd:
                selected.append(cap)
        if vision_detector is not None and not selected:
            raise ConfigError("A detector requires enabled RGB-D vision")
        # Only the selected robot may opt in to third-party executable capabilities.
        for cap_id in robot.spec.capabilities:
            cap = cat.get_capability(cap_id)
            if cap.spec.builtin_kind != "custom" or not cap.spec.entrypoint:
                raise ConfigError(f"Expected a custom capability factory: {cap_id}")
            selected.append(cap)
        capabilities = []
        for cap in selected:
            cap_id = cap.id
            interface = registry.load_yaml(cap.interface_path)
            if interface.plugin.kind != "capability":
                raise ConfigError(f"Expected capability interface: {cap_id}")
            capabilities.append(
                (
                    cap,
                    interface.plugin.id,
                    {tool.name for tool in interface.tools},
                    {tool.name for tool in interface.tools if tool.safety.read_only},
                )
            )

        active = {tool.capability for tool in registry.list_tools()}
        for owner in [robot.plugin, *(cap.plugin for cap in selected)]:
            owner.require_dependencies()
            if missing_capabilities := set(owner.manifest.requires_capabilities) - active:
                raise ConfigError(
                    f"{owner.id} requires active capabilities: {sorted(missing_capabilities)}"
                )

        charter = Charter.from_yaml(space_dir / "charter.yaml")
        base_identity = RobotIdentity.load(
            space_dir, body_profile.identity.embodiment_id, robot_id=robot_id, world_id=world_id
        )
        if (
            telemetry
            and backend_override is not None
            and (
                getattr(backend_override, "robot_id", None) != base_identity.robot_id
                or backend_override.embodiment_id != body_profile.identity.embodiment_id
                or getattr(backend_override, "joint_count", None)
                != body_profile.structure.degrees_of_freedom
                or body_profile.structure.base_frame != "base_link"
            )
        ):
            raise ConfigError("Telemetry identity mismatch")
        if mount_pose is not None:
            base_identity = base_identity.model_copy(update={"mount_pose": mount_pose})
        identity = IdentityScope(base_identity)
        audit = AuditLogger(space_dir / "audit" / audit_filename, identity)
        custom = [cap for cap in selected if cap.spec.builtin_kind == "custom"]
        if robot.plugin.source != "builtin" and not charter.plugin_policy.allow_external_drivers:
            audit.record(
                AuditEvent(
                    event_type="plugin_permission",
                    actor=robot.plugin.id,
                    tool=robot.id,
                    rule="plugin.external_driver",
                    outcome="rejected",
                )
            )
            raise ConfigError("External drivers disabled by plugin_policy")
        grants = load_grants(space_dir) if custom else {}
        if custom:
            for cap in custom:
                authorize(cap, charter.plugin_policy, grants.get(cap.id), audit)
        backend: RobotBackend = (
            backend_override if backend_override is not None else robot.create_backend(gui=gui)
        )
        # An override remains the caller's responsibility until build succeeds.
        with startup() as rollback:
            if backend_override is None:
                rollback.callback(backend.close)
            backend.identity = identity
            declarations = backend.display_signals() if isinstance(backend, RobotBackend) else ()
            backend.signal_access = (
                SignalAccess(audit, [d.group for d in declarations])
                if declarations
                else SignalAccess(audit)
            )
            backend.camera_access = CameraAccess(
                (s.id for s in body_profile.sensors if s.type == "rgbd"), audit
            )
            guard = Guard(charter, audit=audit, embodiment_id=backend.embodiment_id)
            arbiter = Arbiter(backend=backend, guard=guard, registry=registry, audit=audit)
            exp_engine: Experience | None = (
                None
                if not experience
                else builtin_provider("experience")(
                    space_dir,
                    embodiment_id=backend.embodiment_id,
                    identity=identity,
                    topic_store=topic_store,
                    scorer=experience_scorer,
                )
            )
            if experience_tools and exp_engine is not None:
                experience_handlers = exp_engine.as_tool_handlers()
                if set(experience_handlers) != experience_tools:
                    raise ConfigError("Experience tools must match the built-in interface")
                arbiter.register_handlers(experience_handlers)
            plugins: dict[str, tuple[str, set[str], ExitStack]] = {}
            for cap, interface_id, expected, read_only in capabilities:
                host = None
                if cap.spec.builtin_kind == "vision":
                    instance = cap.load_handlers(
                        capture=getattr(backend, "render_rgbd", None), detector=vision_detector
                    )
                elif cap.spec.permissions is not None:
                    if exp_engine is None and "experience.propose" in cap.spec.permissions:
                        raise ConfigError("Capability requires experience")
                    host = CapabilityHost(cap, backend, audit, exp_engine, space_dir)
                    if grants[cap.id].execution in ("process", "isolated"):
                        instance = process_handlers(
                            cap,
                            expected,
                            backend.check_cancelled,
                            isolated=grants[cap.id].execution == "isolated",
                        )
                    else:
                        instance = cap.load_handlers(context=host.context)
                else:
                    instance = cap.load_handlers(backend=backend)
                cleanup = ExitStack()
                rollback.callback(cleanup.close)
                start_provider = None
                if isinstance(instance, ManagedCapability):
                    start_provider = prepare_provider(cleanup, instance)
                    handlers = instance.handlers
                else:
                    handlers = instance
                if (
                    not isinstance(handlers, dict)
                    or set(handlers) != expected
                    or not all(callable(fn) for fn in handlers.values())
                ):
                    raise ConfigError(f"Capability {cap.id!r} handlers must match its interface")
                if host:
                    cleanup.callback(host.close)
                    handlers = host.wrap(handlers, read_only)
                if start_provider is not None:
                    start_provider()
                arbiter.register_handlers(handlers)
                plugins[cap.id] = (interface_id, expected, cleanup)
            memory = brain_memory
            if memory_enabled and memory is None:
                memory = builtin_provider("memory")(space_dir)
            traj_dir = space_dir / "cache" / "trajectories"

            brain = None
            if mode != "disabled" and brain_factory is not None:
                brain = brain_factory(
                    BrainContext(
                        config=brain_config,
                        registry=registry,
                        arbiter=arbiter,
                        embodiment_id=backend.embodiment_id,
                        memory=memory,
                        body_profile=body_profile,
                        charter=charter,
                        include_task_hints=include_task_hints,
                    ),
                )
                if brain is not None:
                    rollback.callback(brain.close)

            runtime = cls(
                catalog=cat,
                identity=identity,
                space_dir=space_dir,
                traj_dir=traj_dir,
                body_name=body,
                body_profile=body_profile,
                charter=charter,
                audit=audit,
                registry=registry,
                backend=backend,
                guard=guard,
                arbiter=arbiter,
                reflection=reflection,
                controller_factory=controller_factory,
                _memory=memory,
                _exp_engine=exp_engine,
                brain=brain,
                brain_config=brain_config,
            )

            runtime.builtin_simulation = (
                robot.plugin.source == "builtin" and not telemetry and backend_override is None
            )
            runtime._plugins = plugins
            return runtime

    def revoke_capability(self, cap_id: str) -> None:
        """Disable dispatch before releasing a registered capability."""
        if cap_id not in self._plugins:
            raise ConfigError(f"Inactive capability: {cap_id}")
        interface_id, names, cleanup = self._plugins.pop(cap_id)
        self.arbiter.revoke_handlers(names)
        self.registry.unregister(interface_id)
        try:
            if self.bus_node is not None:
                self.bus_node.refresh()
        finally:
            cleanup.close()

    def connect_bus(self, bus: SomiBus) -> SomiNode:
        """Attach this runtime to a :class:`SomiBus` as a :class:`SomiNode`."""
        if self._closed:
            raise ConfigError("Runtime closed")
        if self.bus_node is not None:
            self.bus_node.close()
            self.bus_node = None
        self.bus_node = SomiNode(self, bus)
        return self.bus_node

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        node, self.bus_node = self.bus_node, None
        with ExitStack() as cleanup:
            cleanup.callback(self.backend.close)
            for cap_id in self._plugins:
                cleanup.callback(self.revoke_capability, cap_id)
            if self.brain is not None:
                cleanup.callback(self.brain.close)
            if node is not None:
                cleanup.callback(node.close)
            self.arbiter.shutdown()
