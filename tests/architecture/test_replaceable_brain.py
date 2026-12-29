"""Exercise the public brain contract with a local policy and scaffolded drivers."""

from contextlib import ExitStack
from threading import Event
from typing import Any

import pytest

from somi.contracts.brain import BrainContext, RunResult
from somi.core.bus import BusToolRouter, InMemoryBus
from somi.core.errors import GuardRejectionError
from somi.core.extensions import install_plugin, scaffold_plugin
from somi.core.runtime.assembly import SomiRuntime
from somi.core.runtime.session import SomiSession


class PositionPolicy:
    """Go to the same local target on each discovered arm, then verify by reading back."""

    def __init__(self, context: BrainContext):
        self.context = context
        self.closed = False

    def select_model(self, name: str) -> str:
        raise ValueError("Fixed local policy")

    def close(self) -> None:
        self.closed = True

    def run(
        self,
        task: str,
        *,
        save_experience: bool = False,
        on_event: Any = None,
        token: Event | None = None,
        replay_feedback: str = "",
    ) -> RunResult:
        control = self.context.arbiter
        token = token or control.token
        target = dict(zip(("x", "y", "z"), map(float, task.split()), strict=True))
        calls = []
        for spec in self.context.registry.list_tools():
            if spec.name.rsplit("__", 1)[-1] != "move_to_pose":
                continue
            prefix = spec.name.removesuffix("move_to_pose")
            for name, args in ((spec.name, target), (prefix + "get_body_state", {})):
                control.ensure_active(token)
                result = control.dispatch(name, args, token=token)
                calls.append({"tool": name, "result": result})
                if on_event:
                    on_event("tool", calls[-1])
            if result["ee_pos_m"] != list(target.values()):
                return RunResult("position mismatch", calls, 1, completed=False)
        return RunResult("verified" if calls else "no arm", calls, 1, completed=bool(calls))


@pytest.mark.parametrize("shared", [False, True])
def test_policy_replacement(tmp_path, monkeypatch, shared):
    monkeypatch.setenv("SOMI_HOME", str(tmp_path / "home"))
    install_plugin(scaffold_plugin(tmp_path / "src", "local_arm"))
    with ExitStack() as stack:
        members = []
        bus = InMemoryBus()
        for name in ["left", "right"] if shared else ["left"]:
            rt = SomiRuntime.build(
                space_dir=tmp_path / name,
                robot_id=name,
                world_id="lab",
                body="local_arm",
                brain_mode="disabled" if shared else "required",
                brain_factory=None if shared else PositionPolicy,
            )
            stack.callback(rt.close)
            members.append(rt)
            if shared:
                rt.connect_bus(bus)
        if shared:
            session = SomiSession.shared(
                "lab",
                members,
                BusToolRouter(bus, world_id="lab", caller_id="coordinator"),
                bus.close,
                None,
                brain_factory=PositionPolicy,
            )
        else:
            session = SomiSession.single(members[0])
        stack.callback(session.close)
        brain = session.brain
        assert isinstance(brain, PositionPolicy)
        ids = session.identity.new_run()
        with session.task(ids, session.token):
            result = brain.run("0.1 0.1 0.2", token=session.token)
        assert result.completed and result.reply == "verified"
        assert len(result.tool_calls) == 2 * len(members)
        for member in members:
            records = [
                e
                for e in member.audit.read_all()
                if e.task_id == ids.task_id and e.event_type == "tool_call"
            ]
            assert [e.tool for e in records] == ["move_to_pose", "get_body_state"]
            assert all(e.run_id == ids.run_id for e in records)
        with (
            session.task(session.identity.new_run(), session.token),
            pytest.raises(GuardRejectionError),
        ):
            brain.run("0.1 0.1 -1", token=session.token)

        def interrupt(kind, event):
            members[0].arbiter.takeover()

        token = session.token
        with session.task(session.identity.new_run(), token), pytest.raises(GuardRejectionError):
            brain.run("0.2 0.1 0.2", token=token, on_event=interrupt)
        assert token.is_set()
        if shared:
            assert members[1].backend.state()["ee_pos_m"] == [0.1, 0.1, 0.2]
    assert brain.closed
