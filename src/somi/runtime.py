"""Unified runtime builder assembling Somi's HAL, Guard, Arbiter, Memory and Brain."""

from __future__ import annotations

import shutil
from dataclasses import dataclass, replace
from pathlib import Path

from somi.arbiter import Arbiter
from somi.audit import AuditLogger
from somi.brain import BrainConfig, OpenAIBrain
from somi.core.errors import ConfigError, SomiError
from somi.guard import Charter, Guard
from somi.hal import BodyProfile, MuJoCoArm6DOFBackend, MuJoCoTabletopBackend, RobotBackend
from somi.memory import ExperienceEngine, ExperienceNote, MemoryStore
from somi.memory.store import atomic_write
from somi.reflect import approve_experience
from somi.registry import CapabilityRegistry

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_DIR = REPO_ROOT / "somi_space_template"
CARTESIAN_IF = REPO_ROOT / "plugins" / "drivers" / "mujoco_tabletop" / "interface.yaml"
CARTESIAN_BODY = REPO_ROOT / "plugins" / "drivers" / "mujoco_tabletop" / "body.yaml"
ARM6DOF_IF = REPO_ROOT / "plugins" / "drivers" / "mujoco_arm6dof" / "interface.yaml"
ARM6DOF_BODY = REPO_ROOT / "plugins" / "drivers" / "mujoco_arm6dof" / "body.yaml"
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
    ) -> SomiRuntime:
        if body not in ("cartesian", "arm6dof"):
            raise ConfigError(
                f"unknown body: {body!r} (expected 'cartesian' or 'arm6dof')",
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

        driver_if = ARM6DOF_IF if body == "arm6dof" else CARTESIAN_IF
        body_yaml = ARM6DOF_BODY if body == "arm6dof" else CARTESIAN_BODY

        registry = CapabilityRegistry()
        if vision:
            registry.load_yaml(driver_if, exclude_tools={"get_scene_objects"})
            registry.load_yaml(VISION_IF)
        else:
            registry.load_yaml(driver_if)
        registry.load_yaml(EXP_ENGINE_IF)

        charter = Charter.from_yaml(space_dir / "charter.yaml")
        audit = AuditLogger(space_dir / "audit" / audit_filename)
        backend: RobotBackend = (
            MuJoCoArm6DOFBackend(gui=gui) if body == "arm6dof" else MuJoCoTabletopBackend(gui=gui)
        )
        guard = Guard(charter, audit=audit, embodiment_id=backend.embodiment_id)
        arbiter = Arbiter(backend=backend, guard=guard, registry=registry, audit=audit)
        exp_engine = ExperienceEngine(space_dir, embodiment_id=backend.embodiment_id)
        arbiter.register_handlers(exp_engine.as_tool_handlers())
        memory = MemoryStore(space_dir)
        traj_dir = space_dir / "cache" / "trajectories"
        body_profile = BodyProfile.from_yaml(body_yaml)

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

    def close(self) -> None:
        self.backend.close()


def handle_review_command(
    raw_cmd: str,
    exp_engine: ExperienceEngine,
    last_note_path: Path | None,
) -> tuple[list[str], Path | None]:
    """Handle ``/pending``, ``/approve [id|cache|all]`` and ``/reject <id|cache>``."""
    parts = raw_cmd.strip().split(maxsplit=1)
    verb = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    pending = exp_engine.list_pending()
    lines: list[str] = []

    if verb == "/pending":
        for topic, ent in pending:
            lines.append(f"• [{topic}] id={ent.entry_id} — {ent.title}")
            for les in ent.lessons:
                lines.append(f"    - {les}")
        if last_note_path is not None and last_note_path.is_file():
            lines.append(f"• [cache] {last_note_path.name}")
        if not lines:
            lines.append("No pending knowledge entries or trajectory cache.")
        return lines, last_note_path

    if verb == "/reject":
        if not arg:
            return ["Usage: /reject <entry_id|cache> (run /pending to inspect IDs)"], last_note_path
        if arg == "cache":
            if last_note_path is None or not last_note_path.is_file():
                return ["No draft trajectory cache to reject."], None
            note = ExperienceNote.from_markdown(
                last_note_path.read_text(encoding="utf-8"), path=last_note_path
            )
            note.meta = note.meta.model_copy(update={"status": "deprecated", "reviewed_digest": ""})
            atomic_write(last_note_path, note.to_markdown())
            return [f"✗ Rejected trajectory cache: {last_note_path.name}"], None
        topic, ent = exp_engine.reject_by_id(arg)
        return [f"✗ Rejected knowledge: [{topic}] {ent.entry_id} ({ent.title})"], last_note_path

    if verb == "/approve":
        has_cache = last_note_path is not None and last_note_path.is_file()
        total = len(pending) + (1 if has_cache else 0)
        if not arg:
            if total == 0:
                return ["Nothing pending approval."], last_note_path
            if total > 1:
                lines.append(
                    "Multiple items pending — choose '/approve <entry_id>', "
                    "'/approve cache', or '/approve all':"
                )
                for topic, ent in pending:
                    lines.append(f"  • {ent.entry_id}  ([{topic}] {ent.title})")
                if has_cache and last_note_path is not None:
                    lines.append(f"  • cache  ({last_note_path.name})")
                return lines, last_note_path
            # Exactly 1 item pending: approve it directly
            if pending:
                topic, ent = pending[0]
                exp_engine.approve_entry(topic, ent.entry_id)
                return [
                    f"✓ Approved knowledge: [{topic}] {ent.entry_id} ({ent.title})"
                ], last_note_path
            assert last_note_path is not None
            approve_experience(last_note_path)
            return [f"✓ Approved trajectory cache: {last_note_path.name}"], None

        if arg == "cache":
            if not has_cache or last_note_path is None:
                return ["No draft trajectory cache to approve."], last_note_path
            approve_experience(last_note_path)
            return [f"✓ Approved trajectory cache: {last_note_path.name}"], None

        if arg == "all":
            if total == 0:
                return ["Nothing pending approval."], last_note_path
            for topic, ent in pending:
                exp_engine.approve_entry(topic, ent.entry_id)
                lines.append(f"✓ Approved knowledge: [{topic}] {ent.entry_id} ({ent.title})")
            next_cache = last_note_path
            if has_cache and last_note_path is not None:
                approve_experience(last_note_path)
                lines.append(f"✓ Approved trajectory cache: {last_note_path.name}")
                next_cache = None
            return lines, next_cache

        topic, ent = exp_engine.approve_by_id(arg)
        return [f"✓ Approved knowledge: [{topic}] {ent.entry_id} ({ent.title})"], last_note_path

    return [f"Unknown review command: {verb}"], last_note_path
