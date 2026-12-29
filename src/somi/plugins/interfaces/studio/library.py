"""Read-only workspace views scoped to the active session's robot members."""

from typing import Any

from somi.core.extensions.loader import builtin_provider
from somi.core.runtime.session import Member


def library_items(member: Member, section: str) -> list[dict[str, Any]]:
    if section != "guard" and (
        member._exp_engine is None or (section == "caches" and not member.reflection)
    ):
        return []
    items: list[dict[str, Any]] = []
    if section == "guard":
        charter = member.charter
        ws = charter.workspace
        limits = charter.limits
        return [
            dict(
                group="空间边界",
                title=ws.frame,
                lines=[
                    f"{name}   {axis.min_si():g} ~ {axis.max_si():g} m"
                    for name, axis in zip("XYZ", (ws.x, ws.y, ws.z), strict=True)
                ],
            ),
            dict(
                group="执行约束",
                title="运动与接管",
                lines=[
                    f"最大速度比例   {limits.max_speed_scale:.0%}",
                    f"最大夹持力   {limits.max_gripper_force.to_si().value:g} N",
                    "接管时同任务联停   "
                    + ("开启" if charter.coordination.peer_pause_on_takeover else "关闭"),
                    f"默认数据级别   {charter.privacy.default_data_level}",
                ],
            ),
            dict(
                group="空间边界",
                title=f"禁区 · {len(charter.forbidden_zones)}",
                lines=[f"{z.name} · {z.frame}" for z in charter.forbidden_zones] or ["未定义禁区"],
            ),
        ]
    if section in ("experience", "pending"):
        entries = (
            member.exp_engine.list_pending()
            if section == "pending"
            else member.exp_engine.list_all_entries()
        )
        for topic, entry in entries:
            items.append(
                dict(
                    group=topic,
                    title=entry.title,
                    status=entry.status,
                    approved=entry.human_approved,
                    lines=entry.lessons,
                    detail=f"成功 {entry.successes} · 失败 {entry.failures} · v{entry.revision}",
                    ref=f"{topic}/{entry.entry_id} · {entry.updated_at}",
                )
            )
    if section in ("caches", "pending"):
        store = builtin_provider("memory")(
            member.space_dir, exp_dir=member.space_dir / "cache" / "trajectories"
        )
        for note in store.list_experiences():
            m = note.meta
            if (
                not note.path
                or not member.exp_engine.owns_cache(m)
                or m.outcome == "failed"
                or m.status == "deprecated"
                or not builtin_provider("replayable")(m.steps)
            ):
                continue
            if m.status != "draft" and (section == "pending" or m.reviewed_digest != note.digest()):
                continue
            items.append(
                dict(
                    group="轨迹缓存",
                    title=m.task,
                    status=m.status,
                    approved=m.status == "reviewed",
                    detail=f"{len(m.steps)} 步 · {m.embodiment_id}",
                    ref="cache:" + note.path.stem.rsplit("_", 1)[-1],
                    lines=[f"{i}. {step['tool']}" for i, step in enumerate(m.steps, 1)],
                )
            )
    return items
