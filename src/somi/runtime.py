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
from somi.core.identity import IdentityScope, RobotIdentity
from somi.guard import Charter, Guard
from somi.hal import (
    BodyProfile,
    MuJoCoArm6DOFBackend,
    MuJoCoTabletopBackend,
    MuJoCoVX300SBackend,
    RobotBackend,
)
from somi.memory import ExperienceEngine, MemoryStore
from somi.memory.store import atomic_write
from somi.reflect import approve_experience
from somi.reflect.reflector import replayable
from somi.registry import CapabilityRegistry

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_DIR = REPO_ROOT / "somi_space_template"
CARTESIAN_IF = REPO_ROOT / "plugins" / "drivers" / "mujoco_tabletop" / "interface.yaml"
CARTESIAN_BODY = REPO_ROOT / "plugins" / "drivers" / "mujoco_tabletop" / "body.yaml"
ARM6DOF_IF = REPO_ROOT / "plugins" / "drivers" / "mujoco_arm6dof" / "interface.yaml"
ARM6DOF_BODY = REPO_ROOT / "plugins" / "drivers" / "mujoco_arm6dof" / "body.yaml"
VX300S_IF = REPO_ROOT / "plugins" / "drivers" / "mujoco_vx300s" / "interface.yaml"
VX300S_BODY = REPO_ROOT / "plugins" / "drivers" / "mujoco_vx300s" / "body.yaml"
VISION_IF = REPO_ROOT / "plugins" / "capabilities" / "vision_tabletop" / "interface.yaml"
EXP_ENGINE_IF = REPO_ROOT / "plugins" / "capabilities" / "experience_engine" / "interface.yaml"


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
    ) -> SomiRuntime:
        if body not in ("cartesian", "arm6dof", "vx300s"):
            raise ConfigError(
                f"unknown body: {body!r} (expected 'cartesian', 'arm6dof', or 'vx300s')",
                body=body,
            )
        ensure_vault(space_dir)

        brain_config: BrainConfig | None = None
        try:
            cfg = BrainConfig.from_env(dotenv_path=dotenv_path)
            brain_config = replace(cfg, max_turns=max_turns)
        except SomiError:
            if require_brain:
                raise
            brain_config = None

        if body == "vx300s":
            driver_if, body_yaml = VX300S_IF, VX300S_BODY
        elif body == "arm6dof":
            driver_if, body_yaml = ARM6DOF_IF, ARM6DOF_BODY
        else:
            driver_if, body_yaml = CARTESIAN_IF, CARTESIAN_BODY

        registry = CapabilityRegistry()
        if vision:
            registry.load_yaml(driver_if, exclude_tools={"get_scene_objects"})
            registry.load_yaml(VISION_IF)
        else:
            registry.load_yaml(driver_if)
        registry.load_yaml(EXP_ENGINE_IF)

        charter = Charter.from_yaml(space_dir / "charter.yaml")
        body_profile = BodyProfile.from_yaml(body_yaml)
        identity = IdentityScope(
            RobotIdentity.load(
                space_dir, body_profile.identity.embodiment_id, robot_id=robot_id, world_id=world_id
            )
        )
        audit = AuditLogger(space_dir / "audit" / audit_filename, identity)
        backend: RobotBackend
        if body == "vx300s":
            backend = MuJoCoVX300SBackend(gui=gui)
        elif body == "arm6dof":
            backend = MuJoCoArm6DOFBackend(gui=gui)
        else:
            backend = MuJoCoTabletopBackend(gui=gui)
        backend.identity = identity
        guard = Guard(charter, audit=audit, embodiment_id=backend.embodiment_id)
        arbiter = Arbiter(backend=backend, guard=guard, registry=registry, audit=audit)
        exp_engine = ExperienceEngine(
            space_dir, embodiment_id=backend.embodiment_id, identity=identity
        )
        arbiter.register_handlers(exp_engine.as_tool_handlers())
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
