from __future__ import annotations

import asyncio
from pathlib import Path

from somi.core.audit import AuditLogger
from somi.core.registry import CapabilityRegistry
from somi.core.resources import TEMPLATE_DIR
from somi.plugins.drivers.mujoco_arm6dof.driver import MuJoCoArm6DOFBackend
from somi.plugins.interfaces.tui.app import SomiTUI
from somi.plugins.memory import MemoryStore
from somi.safety.arbiter import Arbiter
from somi.safety.guard import Charter, Guard

ROOT = Path(__file__).resolve().parents[2]
ARM6DOF_YAML = ROOT / "src/somi/plugins" / "drivers" / "mujoco_arm6dof" / "interface.yaml"
VISION_YAML = ROOT / "src/somi/plugins" / "perception" / "vision_tabletop" / "interface.yaml"
CHARTER_YAML = TEMPLATE_DIR / "charter.yaml"


def test_tui_mounts_and_takeover_binding(tmp_path: Path) -> None:
    reg = CapabilityRegistry()
    reg.load_yaml(ARM6DOF_YAML, exclude_tools={"get_scene_objects"})
    reg.load_yaml(VISION_YAML)
    charter = Charter.from_yaml(CHARTER_YAML)
    audit = AuditLogger(tmp_path / "tui.jsonl")
    backend = MuJoCoArm6DOFBackend(gui=False)
    guard = Guard(charter, audit=audit, embodiment_id=backend.embodiment_id)
    arbiter = Arbiter(backend=backend, guard=guard, registry=reg, audit=audit)
    memory = MemoryStore(tmp_path)

    tui = SomiTUI(
        backend=backend,
        registry=reg,
        charter=charter,
        arbiter=arbiter,
        memory=memory,
        brain=None,
        space_dir=tmp_path,
        model_name="test-model",
        vision_mode=True,
        gui=False,
    )

    async def _run() -> None:
        async with tui.run_test() as pilot:
            await pilot.press("f2")
            assert arbiter.human_active
            await pilot.press("f3")
            assert not arbiter.human_active

            # Slash command popup: type "/" -> Enter selects /takeover
            await pilot.press("/")
            await pilot.press("enter")
            assert arbiter.human_active

            # A queued refresh may arrive after the screen loses its children.
            await tui.query_one("#status-bar").remove()
            tui._refresh_status()

    asyncio.run(_run())
    tui._refresh_status()


def test_camera_commands_change_runtime_permissions(tmp_path: Path) -> None:
    from somi.core.runtime.assembly import SomiRuntime
    from somi.core.runtime.session import SomiSession

    rt = SomiRuntime.build(
        space_dir=tmp_path / "vault", body="arm6dof", vision=True, brain_mode="disabled"
    )
    session = SomiSession.single(rt)
    tui = SomiTUI(session=session, model_name="offline", vision_mode=True)

    async def run() -> None:
        async with tui.run_test():
            tui._session_command(f"/cameras {session.focus}=side_cam")
            assert rt.cameras.allowed == ("side_cam",)
            tui._session_command("/sensors")
            tui._session_command(f"/cameras {session.focus}=none")
            assert not rt.cameras.allowed
            tui._session_command(f"/cameras {session.focus}=all")
            assert rt.cameras.allowed == rt.cameras.installed

    try:
        asyncio.run(run())
    finally:
        session.close()
