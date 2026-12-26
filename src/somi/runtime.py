"""Unified runtime builder assembling Somi's HAL, Guard, Arbiter, Memory and Brain."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, replace
from pathlib import Path

from somi.arbiter import Arbiter
from somi.audit import AuditLogger
from somi.brain import BrainConfig, OpenAIBrain
from somi.bus import SomiBus, SomiNode
from somi.core.errors import ConfigError, PluginError, SomiError
from somi.core.identity import IdentityScope, MountPose, RobotIdentity
from somi.guard import Charter, Guard
from somi.hal import BodyProfile, RobotBackend
from somi.memory import ExperienceEngine, MemoryStore
from somi.memory.store import atomic_write
from somi.plugins.catalog import PluginCatalog
from somi.reflect import approve_experience
from somi.reflect.reflector import replayable
from somi.registry import CapabilityRegistry
from somi.resources import RESOURCE_ROOT

TEMPLATE_DIR = RESOURCE_ROOT / "somi_space_template"


def ensure_vault(space_dir: Path) -> bool:
    """Copy ``somi_space_template`` if ``space_dir`` does not exist yet."""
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
    memory: MemoryStore
    exp_engine: ExperienceEngine
    brain: OpenAIBrain | None
    brain_config: BrainConfig | None
    bus_node: SomiNode | None = None

    @classmethod
    def build(
        cls,
        *,
        space_dir: Path,
        body: str = "arm6dof",
        gui: bool = False,
        vision: bool = True,
        max_turns: int = 32,
        include_task_hints: bool = True,
        audit_filename: str = "session.jsonl",
        dotenv_path: Path | None = None,
        require_brain: bool = True,
        robot_id: str | None = None,
        world_id: str | None = None,
        backend_override: RobotBackend | None = None,
        mount_pose: MountPose | None = None,
        catalog: PluginCatalog | None = None,
    ) -> SomiRuntime:
        cat = catalog if catalog is not None else PluginCatalog.discover()
        robot = cat.get_robot(body)
        ensure_vault(space_dir)

        brain_config: BrainConfig | None = None
        try:
            cfg = BrainConfig.from_env(dotenv_path=dotenv_path)
            brain_config = replace(cfg, max_turns=max_turns)
        except SomiError:
            if require_brain:
                raise
            brain_config = None

        driver_if, body_yaml = robot.interface_path, robot.body_path
        body_profile = BodyProfile.from_yaml(body_yaml)
        has_rgbd = any(s.type == "rgbd" for s in body_profile.sensors)
        registry = CapabilityRegistry()
        registry.load_yaml(
            driver_if, exclude_tools={"get_scene_objects"} if vision and has_rgbd else None
        )
        # Only the selected robot may opt in to third-party executable capabilities.
        custom = []
        for cap in cat.capabilities.values():
            if cap.plugin.source != "builtin":
                continue
            kind = cap.spec.builtin_kind
            if kind == "experience" or (kind == "vision" and vision and has_rgbd):
                registry.load_yaml(cap.interface_path)
        for cap_id in robot.spec.capabilities:
            cap = cat.get_capability(cap_id)
            if cap.spec.builtin_kind != "custom" or not cap.spec.entrypoint:
                raise ConfigError(f"Expected a custom capability factory: {cap_id}")
            interface = registry.load_yaml(cap.interface_path)
            if interface.plugin.kind != "capability":
                raise ConfigError(f"Expected capability interface: {cap_id}")
            custom.append((cap, {tool.name for tool in interface.tools}))

        charter = Charter.from_yaml(space_dir / "charter.yaml")
        base_identity = RobotIdentity.load(
            space_dir, body_profile.identity.embodiment_id, robot_id=robot_id, world_id=world_id
        )
        if mount_pose is not None:
            base_identity = base_identity.model_copy(update={"mount_pose": mount_pose})
        identity = IdentityScope(base_identity)
        audit = AuditLogger(space_dir / "audit" / audit_filename, identity)
        backend: RobotBackend = (
            backend_override if backend_override is not None else robot.create_backend(gui=gui)
        )
        backend.identity = identity
        guard = Guard(charter, audit=audit, embodiment_id=backend.embodiment_id)
        arbiter = Arbiter(backend=backend, guard=guard, registry=registry, audit=audit)
        exp_engine = ExperienceEngine(
            space_dir, embodiment_id=backend.embodiment_id, identity=identity
        )
        arbiter.register_handlers(exp_engine.as_tool_handlers())
        try:
            for cap, expected in custom:
                handlers = cap.load_handlers(backend=backend)
                if (
                    not isinstance(handlers, dict)
                    or set(handlers) != expected
                    or not all(callable(fn) for fn in handlers.values())
                ):
                    raise ConfigError(f"Capability {cap.id!r} handlers must match its interface")
                arbiter.register_handlers(handlers)
        except BaseException:
            if backend_override is None:
                backend.close()
            raise
        memory = MemoryStore(space_dir)
        traj_dir = space_dir / "cache" / "trajectories"

        brain = (
            OpenAIBrain(
                config=brain_config,
                registry=registry,
                arbiter=arbiter,
                embodiment_id=backend.embodiment_id,
                memory=memory,
                body_profile=body_profile,
                charter=charter,
                include_task_hints=include_task_hints,
            )
            if brain_config is not None
            else None
        )

        return cls(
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

    def connect_bus(self, bus: SomiBus) -> SomiNode:
        """Attach this runtime to a :class:`SomiBus` as a :class:`SomiNode`."""
        if self.bus_node is not None:
            self.bus_node.close()
        self.bus_node = SomiNode(self, bus)
        return self.bus_node

    def close(self) -> None:
        if self.bus_node is not None:
            self.bus_node.close()
            self.bus_node = None
        self.backend.close()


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
