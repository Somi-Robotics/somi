"""First-person tabletop survey. No scene coordinates or simulator object reads."""

from collections.abc import Callable
from statistics import median
from threading import Event
from typing import Any

from somi.core.runtime.session import SomiSession

LABELS = {
    "red_cube": "红色块体",
    "tray": "绿色托盘",
    "blue_cube": "蓝色块体",
    "yellow_cup": "黄色杯状物",
}


def observe(
    session: SomiSession, token: Event, post: Callable[[str, str], None], *, move: bool
) -> str:
    def call(arm: str, tool: str, **args: Any) -> dict[str, Any]:
        return session.dispatch(arm + "__" + tool, args, token=token)

    def look(arm: str, samples: dict[str, list[list[float]]], uncertain: set[str]) -> None:
        frame = call(arm, "detect_objects_vision", camera="wrist_cam")
        uncertain.update(frame["ambiguous"])
        for key, obj in frame["objects"].items():
            samples.setdefault(key, []).append(obj["pos_m"])
        names = "、".join(LABELS.get(k, k) for k in frame["objects"])
        post("tool", f"{arm} · wrist_cam · {names or '未检出已知目标'}")

    allowed = []
    for arm in session.members:
        state = call(arm, "get_body_state")
        if "wrist_cam" not in state["cameras"]:
            if move:
                return f"{arm} 的腕部相机已屏蔽，巡看未启动。"
            continue
        allowed.append(arm)
        if move:
            grip = state["gripper"]
            if grip["holding_object"] or grip["opening_m"] < 0.08:
                return "巡看未启动。请先确认两臂空爪并张开夹爪。"
    lines = ["## 腕部观察报告", "各臂使用自己的基座坐标，单位 mm。仅统计可见表面。"]
    for arm in session.members:
        if arm not in allowed:
            lines.append(f"### {arm} · 腕部相机已屏蔽")
            continue
        samples: dict[str, list[list[float]]] = {}
        uncertain: set[str] = set()

        look(arm, samples, uncertain)
        if move:
            # Inspect the side indicated by local pixels first, then the opposite side.
            first = next(iter(samples.values()), None)
            offset = -0.16 if first and first[0][0] < 0 else 0.16
            for x, y in [(0.0, 0.14), (offset, 0.19), (-offset, 0.19), (0.0, 0.14)]:
                if "wrist_cam" not in call(arm, "get_body_state")["cameras"]:
                    return f"{arm} 的腕部相机已屏蔽，停止后续巡看。"
                call(arm, "move_to_pose", x=x, y=y, z=0.31, speed_scale=0.35)
                look(arm, samples, uncertain)
        lines.append(f"### {arm} · wrist_cam")
        for key, points in samples.items():
            label = LABELS.get(key, key)
            if len(points) == 1 and move:
                lines.append(f"- {label} · 仅一次检出，需复查")
                continue
            center = [median(axis) * 1000 for axis in zip(*points, strict=True)]
            xy = ", ".join(f"{v:.0f}" for v in center[:2])
            lines.append(f"- **{label}** · {len(points)} 次检出 · 估计平面位置 ({xy})")
        if not samples:
            lines.append("- 未检出已知目标，不能排除遮挡。")
        if uncertain:
            lines.append("- 存在歧义，需要复查：" + "、".join(sorted(uncertain)))
    lines.append("以上为颜色和深度估计，未验证物体身份或抓取可行性。")
    return "\n".join(lines)
