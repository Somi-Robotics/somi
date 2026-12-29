"""Human review commands shared by the TUI and CLI."""

from pathlib import Path

from somi.contracts.memory import Experience
from somi.core.errors import PluginError
from somi.core.extensions.loader import builtin_provider
from somi.core.workspace.files import atomic_write


def handle_review_command(
    raw_cmd: str,
    exp_engine: Experience,
    last_note_path: Path | None,
) -> tuple[list[str], Path | None]:
    """Resolve reviews from disk across sessions. A short ID must be unique."""
    parts = raw_cmd.strip().split(maxsplit=1)
    verb = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""
    root = exp_engine.experience_dir.parent
    replayable = builtin_provider("replayable")
    store = builtin_provider("memory")(root, exp_dir=root / "cache" / "trajectories")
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
            from somi.plugins.memory.reflect import approve_experience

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
