"""Unified runtime builder assembling Somi's HAL, Guard, Arbiter, Memory and Brain."""

from __future__ import annotations

import shutil
from contextlib import ExitStack
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from somi.contracts.body import BodyProfile
from somi.contracts.brain import Brain, BrainConfig, BrainContext, BrainFactory, BrainMode
from somi.contracts.driver import RobotBackend
from somi.contracts.memory import BrainMemory, ExperienceScorer, TopicStore
from somi.contracts.perception import RGBDDetector
from somi.core.audit import AuditEvent, AuditLogger
from somi.core.bus import SomiBus, SomiNode
from somi.core.controller import MotionController
from somi.core.errors import ConfigError, PluginError
from somi.core.evidence import EvidenceStore
from somi.core.extensions.catalog import PluginCatalog
from somi.core.extensions.lifecycle import ManagedCapability
from somi.core.extensions.permissions import CapabilityHost, authorize, load_grants
from somi.core.extensions.process import process_handlers
from somi.core.files import atomic_write
from somi.core.hardware import TelemetryBackend
from somi.core.identity import IdentityScope, MountPose, RobotIdentity
from somi.core.leases import Leases
from somi.core.lifecycle import startup
from somi.core.memory import ExperienceEngine, MemoryStore
from somi.core.reflect import approve_experience
from somi.core.reflect.reflector import replayable
from somi.core.registry import CapabilityRegistry
from somi.core.resources import TEMPLATE_DIR
from somi.core.skills import Skills
from somi.plugins.brains.factory import build_brain, resolve_brain_config
from somi.safety.arbiter import Arbiter
from somi.safety.guard import Charter, Guard


def ensure_vault(space_dir: Path) -> bool:
    """Copy the bundled workspace template if ``space_dir`` does not exist yet."""
    if space_dir.exists():
        return False
    shutil.copytree(TEMPLATE_DIR, space_dir)
    return True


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
    memory: BrainMemory
    exp_engine: ExperienceEngine
    brain: Brain | None
    brain_config: BrainConfig | None
    bus_node: SomiNode | None = None
    _closed: bool = field(default=False, init=False)
    _plugins: dict[str, tuple[str, set[str], ExitStack]] = field(default_factory=dict, init=False)

    @cached_property
    def skills(self) -> Skills:
        return Skills(self.exp_engine)

    @property
    def leases(self) -> Leases:
        return self.arbiter.leases

    @cached_property
    def evidence(self) -> EvidenceStore:
        return EvidenceStore(self.identity.robot.world_id, self.identity.robot.robot_id)

    @cached_property
    def controller(self) -> MotionController:
        return MotionController(self)

    @classmethod
    def build(
        cls,
        *,
        space_dir: Path,
        body: str = "arm6dof",
        gui: bool = False,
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
        ensure_vault(space_dir)

        mode: BrainMode = (
            brain_mode if brain_mode is not None else ("required" if require_brain else "auto")
        )
        if mode not in ("required", "auto", "disabled"):
            raise ConfigError(f"Invalid brain mode: {mode}")
        brain_config = (
            None
            if brain_factory is not None
            else resolve_brain_config(mode, dotenv_path, max_turns)
        )

        driver_if, body_yaml = robot.interface_path, robot.body_path
        body_profile = BodyProfile.from_yaml(body_yaml)
        has_rgbd = any(s.type == "rgbd" for s in body_profile.sensors)
        registry = CapabilityRegistry()
        registry.load_yaml(
            driver_if, exclude_tools={"get_scene_objects"} if vision and has_rgbd else None
        )
        telemetry = body_profile.identity.environment == "hardware"
        if telemetry:
            if (
                type(backend_override) is not TelemetryBackend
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
        elif isinstance(backend_override, TelemetryBackend):
            raise ConfigError("Telemetry requires a hardware profile")
        selected = []
        experience_tools: set[str] = set()
        for cap in cat.capabilities.values():
            if telemetry or cap.plugin.source != "builtin":
                continue
            if cap.spec.builtin_kind == "experience":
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

        charter = Charter.from_yaml(space_dir / "charter.yaml")
        base_identity = RobotIdentity.load(
            space_dir, body_profile.identity.embodiment_id, robot_id=robot_id, world_id=world_id
        )
        if isinstance(backend_override, TelemetryBackend) and (
            backend_override.robot_id != base_identity.robot_id
            or backend_override.embodiment_id != body_profile.identity.embodiment_id
            or backend_override.joint_count != body_profile.structure.degrees_of_freedom
            or body_profile.structure.base_frame != "base_link"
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
            guard = Guard(charter, audit=audit, embodiment_id=backend.embodiment_id)
            arbiter = Arbiter(backend=backend, guard=guard, registry=registry, audit=audit)
            exp_engine = ExperienceEngine(
                space_dir,
                embodiment_id=backend.embodiment_id,
                identity=identity,
                topic_store=topic_store,
                scorer=experience_scorer,
            )
            if experience_tools:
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
                    host = CapabilityHost(cap, backend, audit, exp_engine)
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
                if isinstance(instance, ManagedCapability):
                    cleanup.callback(instance.close)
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
                if isinstance(instance, ManagedCapability) and instance.start:
                    instance.start()
                arbiter.register_handlers(handlers)
                plugins[cap.id] = (interface_id, expected, cleanup)
            memory = brain_memory if brain_memory is not None else MemoryStore(space_dir)
            traj_dir = space_dir / "cache" / "trajectories"

            brain = None
            if mode != "disabled":
                brain = build_brain(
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
                    brain_factory,
                )
                if brain is not None:
                    rollback.callback(brain.close)

            runtime = cls(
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
                memory=memory,
                exp_engine=exp_engine,
                brain=brain,
                brain_config=brain_config,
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


def handle_review_command(
    raw_cmd: str,
    exp_engine: ExperienceEngine,
    last_note_path: Path | None,
) -> tuple[list[str], Path | None]:
    """Resolve reviews from disk across sessions. A short ID must be unique."""
    parts = raw_cmd.strip().split(maxsplit=1)
    verb = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    root = exp_engine.experience_dir.parent
    store = MemoryStore(root, exp_dir=root / "cache" / "trajectories")
    caches = {
        n.path: n for n in store.list_experiences() if n.path and n.meta.status != "deprecated"
    }
    drafts = [
        p
        for p, n in caches.items()
        if n.meta.status == "draft"
        and n.meta.outcome != "failed"
        and replayable(n.meta.steps)
        and exp_engine.owns_cache(n.meta)
    ]
    pending = exp_engine.list_pending()
    lines: list[str] = []

    def cache_id(p: Path) -> str:
        return "cache:" + p.stem.rsplit("_", 1)[-1]

    def describe(p: Path) -> str:
        n = caches[p]
        invalid = (
            n.meta.outcome == "failed"
            or not replayable(n.meta.steps)
            or (n.meta.status == "reviewed" and n.meta.reviewed_digest != n.digest())
        )
        foreign = not exp_engine.owns_cache(n.meta)
        warning = " [not replayable]" if invalid or foreign else ""
        return (
            f"{cache_id(p)} {n.meta.status} {n.meta.embodiment_id} "
            f"{n.meta.world_id or 'legacy'}/{n.meta.robot_id or 'legacy'} "
            f"{n.meta.task} ({len(n.meta.steps)} steps){warning}"
        )

    if verb == "/caches":
        return [describe(p) for p in caches] or ["No trajectory caches."], last_note_path
    if verb == "/pending":
        for topic, entry in pending:
            lines.append(f"{topic}/{entry.entry_id} v{entry.revision} — {entry.title}")
            lines.extend(f"  - {lesson}" for lesson in entry.lessons)
        for p in drafts:
            lines.append(describe(p))
            lines.extend(f"  {step['tool']} {step['args']}" for step in caches[p].meta.steps)
        return lines or ["Nothing pending approval."], last_note_path
    if verb not in ("/approve", "/reject"):
        raise PluginError("Unknown review command")
    approving = verb == "/approve"
    if not arg:
        if not approving:
            return ["Usage: /reject topic/id or /reject cache:ID"], last_note_path
        total = len(pending) + len(drafts)
        if not total:
            return ["Nothing pending approval."], last_note_path
        if total > 1:
            return [
                "Multiple items pending. Run /pending and choose topic/id or cache:ID."
            ], last_note_path
        if drafts and drafts[0] != last_note_path:
            return [
                "Use /pending and select /approve cache:ID for an earlier session."
            ], last_note_path
        arg = "cache" if drafts else f"{pending[0][0]}/{pending[0][1].entry_id}"
    if arg == "all" and approving:
        for topic, entry in pending:
            exp_engine.approve_entry(topic, entry.entry_id)
            lines.append(f"Approved {topic}/{entry.entry_id}")
        # A bulk knowledge review must not authorize historical robot motions.
        if drafts:
            lines.append("Review trajectories individually with /approve cache:ID.")
        return lines or ["Nothing pending approval."], last_note_path
    if arg == "cache" or arg.startswith("cache:"):
        if arg == "cache":
            selected = [last_note_path] if last_note_path in drafts else drafts
        else:
            selected = [p for p in caches if cache_id(p) == arg]
        if len(selected) != 1 or selected[0] is None:
            raise PluginError("Missing or ambiguous cache. Use /caches then cache:ID.")
        path = selected[0]
        note = caches[path]
        if not exp_engine.owns_cache(note.meta):
            raise PluginError("Trajectory belongs to another robot, world or body")
        if approving:
            if path not in drafts:
                raise PluginError("Only replayable drafts may be approved")
            approve_experience(path)
        else:
            note.meta = note.meta.model_copy(update={"status": "deprecated", "reviewed_digest": ""})
            atomic_write(path, note.to_markdown())
        return [f"{'Approved' if approving else 'Revoked'} {cache_id(path)}"], (
            None if path == last_note_path else last_note_path
        )
    op = exp_engine.approve_by_id if approving else exp_engine.reject_by_id
    topic, entry = op(arg)
    return [f"{'Approved' if approving else 'Rejected'} {topic}/{entry.entry_id}"], last_note_path


def scene_space(scene_id: str, root: Path | None = None) -> Path:
    """Initialize the parent vault before creating per-robot scene directories."""
    from somi.core.workspace import resolve_space

    path = resolve_space(root)
    ensure_vault(path)
    return path / "scenes" / scene_id
