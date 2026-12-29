from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from somi.contracts.brain import BrainConfig
from somi.contracts.control import Priority
from somi.contracts.note import ExperienceMeta, ExperienceNote
from somi.core import GuardRejectionError
from somi.core.audit import AuditLogger
from somi.core.registry import CapabilityRegistry
from somi.core.resources import TEMPLATE_DIR
from somi.plugins.brains.openai_brain import OpenAIBrain
from somi.plugins.drivers.mujoco_tabletop.driver import MuJoCoTabletopBackend
from somi.plugins.memory import MemoryStore
from somi.safety.arbiter import Arbiter
from somi.safety.guard import Charter, Guard

ROOT = Path(__file__).resolve().parents[2]
INTERFACE_YAML = ROOT / "src/somi/plugins" / "drivers" / "mujoco_tabletop" / "interface.yaml"
CHARTER_YAML = TEMPLATE_DIR / "charter.yaml"


class _FakeCompletions:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.seen_messages: list[list[dict[str, Any]]] = []

    def create(self, **kwargs: Any) -> Any:
        self.seen_messages.append(list(kwargs["messages"]))
        return self._responses.pop(0)


def _tool_response(call_id: str, name: str, args: dict[str, Any]) -> Any:
    tc = SimpleNamespace(
        id=call_id,
        function=SimpleNamespace(name=name, arguments=json.dumps(args)),
    )
    msg = SimpleNamespace(content="", tool_calls=[tc])
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def _text_response(text: str) -> Any:
    msg = SimpleNamespace(content=text, tool_calls=[])
    return SimpleNamespace(choices=[SimpleNamespace(message=msg)])


def test_arbiter_human_takeover_blocks_brain(tmp_path: Path) -> None:
    registry = CapabilityRegistry()
    registry.load_yaml(INTERFACE_YAML)
    charter = Charter.from_yaml(CHARTER_YAML)
    audit = AuditLogger(tmp_path / "audit.jsonl")
    backend = MuJoCoTabletopBackend(gui=False)
    guard = Guard(charter, audit=audit, embodiment_id=backend.embodiment_id)
    arbiter = Arbiter(backend=backend, guard=guard, registry=registry, audit=audit)

    try:
        arbiter.takeover("user grabbed controls")
        assert arbiter.human_active
        with pytest.raises(GuardRejectionError) as exc_info:
            arbiter.dispatch("move_to_pose", {"x": 0.1, "y": 0.0, "z": 0.2})
        assert exc_info.value.rule == "arbiter.human_preempted"

        # Human still has full control
        res = arbiter.dispatch("get_scene_objects", {}, actor="human", priority=Priority.HUMAN)
        assert "objects" in res

        arbiter.release()
        assert not arbiter.human_active
        res2 = arbiter.dispatch("get_scene_objects", {}, actor="brain", priority=Priority.BRAIN)
        assert "objects" in res2
    finally:
        backend.close()


def test_memory_store_embodiment_tagging(tmp_path: Path) -> None:
    store = MemoryStore(tmp_path)
    note = ExperienceNote(
        meta=ExperienceMeta(
            schema_id="somi.experience/v1",
            task="pour water",
            status="reviewed",
            embodiment_id="arm_a",
            used_tools=["move_to_pose"],
            outcome="success",
        ),
        body="- tilt slowly at 45 deg",
    )
    saved = store.save_experience(note)
    assert saved.exists()

    same_ctx = store.build_context("arm_a")
    assert "same body" in same_ctx
    other_ctx = store.build_context("arm_b")
    assert "reference only" in other_ctx


def test_openai_brain_self_corrects_after_guard_rejection(tmp_path: Path) -> None:
    registry = CapabilityRegistry()
    registry.load_yaml(INTERFACE_YAML)
    charter = Charter.from_yaml(CHARTER_YAML)
    audit = AuditLogger(tmp_path / "audit.jsonl")
    backend = MuJoCoTabletopBackend(gui=False)
    guard = Guard(charter, audit=audit, embodiment_id=backend.embodiment_id)
    arbiter = Arbiter(backend=backend, guard=guard, registry=registry, audit=audit)
    memory = MemoryStore(tmp_path)

    fake_completions = _FakeCompletions(
        [
            # Turn 1: unsafe move rejected by Guard
            _tool_response("c1", "move_to_pose", {"x": 0.1, "y": 0.0, "z": -0.05}),
            # Turn 2: safe move accepted
            _tool_response("c2", "move_to_pose", {"x": 0.1, "y": 0.0, "z": 0.15}),
            # Turn 3: final answer
            _text_response("Moved safely to (0.1, 0.0, 0.15)."),
        ]
    )
    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=fake_completions))

    brain = OpenAIBrain(
        config=BrainConfig(api_key="test-key"),
        registry=registry,
        arbiter=arbiter,
        embodiment_id=backend.embodiment_id,
        memory=memory,
        client=fake_client,
    )

    try:
        result = brain.run("move above table", save_experience=True)
        assert result.turns == 3
        assert result.tool_calls[0]["payload"]["ok"] is False
        assert result.tool_calls[0]["payload"]["error"]["code"] == "GUARD_REJECTED"
        assert result.tool_calls[1]["payload"]["ok"] is True
        assert result.experience_path is not None and result.experience_path.exists()
    finally:
        backend.close()


def test_openai_brain_streams_deltas_and_preserves_reasoning_content(tmp_path: Path) -> None:
    registry = CapabilityRegistry()
    registry.load_yaml(INTERFACE_YAML)
    charter = Charter.from_yaml(CHARTER_YAML)
    backend = MuJoCoTabletopBackend(gui=False)
    guard = Guard(charter, embodiment_id=backend.embodiment_id)
    arbiter = Arbiter(backend=backend, guard=guard, registry=registry)

    def _chunk(
        *,
        reasoning: str | None = None,
        content: str | None = None,
        tool_calls: list[Any] | None = None,
    ) -> Any:
        delta = SimpleNamespace(
            reasoning_content=reasoning,
            content=content,
            tool_calls=tool_calls,
        )
        return SimpleNamespace(choices=[SimpleNamespace(delta=delta)])

    class _Stream:
        def __init__(self, items: list[Any]) -> None:
            self._items = items
            self.closed = False

        def __iter__(self) -> Any:
            return iter(self._items)

        def close(self) -> None:
            self.closed = True

    s1 = _Stream(
        [
            _chunk(reasoning="Check "),
            _chunk(reasoning="pose."),
            _chunk(content="Moving "),
            _chunk(content="now."),
            _chunk(
                tool_calls=[
                    SimpleNamespace(
                        index=0,
                        id="tc_1",
                        function=SimpleNamespace(name="move_to_", arguments='{"x": 0.1, '),
                    )
                ]
            ),
            _chunk(
                tool_calls=[
                    SimpleNamespace(
                        index=0,
                        id=None,
                        function=SimpleNamespace(name="pose", arguments='"y": 0.0, "z": 0.15}'),
                    )
                ]
            ),
        ]
    )
    s2 = _Stream([_chunk(content="Done.")])
    fake_completions = _FakeCompletions([s1, s2])
    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=fake_completions))
    events: list[tuple[str, dict[str, Any]]] = []

    brain = OpenAIBrain(
        config=BrainConfig(api_key="test-key"),
        registry=registry,
        arbiter=arbiter,
        embodiment_id=backend.embodiment_id,
        client=fake_client,
    )
    try:
        result = brain.run(
            "move safely",
            on_event=lambda kind, payload: events.append((kind, payload)),
        )
        assert s1.closed is True and s2.closed is True
        assert result.turns == 2
        assert result.reply == "Done."
        assert result.tool_calls[0]["tool"] == "move_to_pose"
        assert result.tool_calls[0]["args"] == {"x": 0.1, "y": 0.0, "z": 0.15}
        assert result.tool_calls[0]["payload"]["ok"] is True

        deltas = [(p["kind"], p["text"]) for k, p in events if k == "stream_delta"]
        assert deltas == [
            ("reasoning", "Check "),
            ("reasoning", "pose."),
            ("content", "Moving "),
            ("content", "now."),
            ("content", "Done."),
        ]
        # Turn 2 must receive Turn 1's assistant reasoning_content scratchpad.
        turn2_messages = fake_completions.seen_messages[1]
        assistant_msg = next(m for m in turn2_messages if m["role"] == "assistant")
        assert assistant_msg["reasoning_content"] == "Check pose."
    finally:
        backend.close()


def test_tip_warning_skips_queued_release_and_allows_reassessment() -> None:
    import inspect
    from threading import Event
    from unittest.mock import MagicMock

    from somi.contracts.feedback import make_feedback

    brain_src = inspect.getsource(inspect.getmodule(OpenAIBrain))
    for hw_token in ("tip_only", "grasp_lost", "grasp_state", "peer_collision_risk"):
        assert hw_token not in brain_src

    control = MagicMock(token=Event())
    control.dispatch.side_effect = [
        {
            "execution_feedback": make_feedback(
                code="demo.reassess",
                severity="warning",
                requires_reassessment=True,
                message="reassessment requested by plugin",
            )
        },
        {"state": {}},
    ]
    batch = _tool_response("1", "arm_right__set_gripper", {"state": "close"})
    queued = _tool_response("2", "arm_left__set_gripper", {"state": "open"})
    batch.choices[0].message.tool_calls.extend(queued.choices[0].message.tool_calls)
    responses = _FakeCompletions(
        [batch, _tool_response("3", "arm_right__get_body_state", {}), _text_response("inspect")]
    )
    brain = OpenAIBrain(
        config=BrainConfig(api_key="mock"),
        registry=CapabilityRegistry(),
        arbiter=control,
        embodiment_id="dual",
        client=SimpleNamespace(chat=SimpleNamespace(completions=responses)),
    )
    result = brain.run("inspect")
    assert [c.args[0] for c in control.dispatch.call_args_list] == [
        "arm_right__set_gripper",
        "arm_right__get_body_state",
    ]
    assert (
        result.tool_calls[1]["payload"]["error"]["details"]["failure_kind"] == "batch_interrupted"
    )


@pytest.mark.parametrize(
    "observation,z,accepted",
    [
        ("get_body_state", 0.15, True),
        ("move_to_pose", 0.15, False),
        ("get_body_state", -0.1, False),
    ],
)
def test_overlap_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, observation: str, z: float, accepted: bool
) -> None:
    from threading import Event

    registry = CapabilityRegistry()
    registry.load_yaml(INTERFACE_YAML)
    audit = AuditLogger(tmp_path / "audit.jsonl")
    backend = MuJoCoTabletopBackend(gui=False)
    guard = Guard(Charter.from_yaml(CHARTER_YAML), audit=audit, embodiment_id=backend.embodiment_id)
    arbiter = Arbiter(backend=backend, guard=guard, registry=registry, audit=audit)
    called = Event()
    moving = Event()
    original = arbiter.dispatch

    def dispatch(name: str, *args: Any, **kwargs: Any) -> Any:
        if name == "move_to_pose":
            moving.set()
            assert called.wait(2)
        return original(name, *args, **kwargs)

    monkeypatch.setattr(arbiter, "dispatch", dispatch)

    class Model(_FakeCompletions):
        def create(self, **kwargs: Any) -> Any:
            if len(self.seen_messages) == 1:
                assert moving.wait(2)
                assert all(t["function"]["name"] == "get_body_state" for t in kwargs["tools"])
                called.set()
            return super().create(**kwargs)

    model = Model(
        [
            _tool_response("1", "move_to_pose", {"x": 0.1, "y": 0.0, "z": z}),
            _tool_response("2", observation, {}),
            _text_response("done"),
        ]
    )
    try:
        brain = OpenAIBrain(
            config=BrainConfig(api_key="test", max_turns=3, overlap_observation=True),
            registry=registry,
            arbiter=arbiter,
            embodiment_id=backend.embodiment_id,
            client=SimpleNamespace(chat=SimpleNamespace(completions=model)),
        )
        result = brain.run("move")
        assert result.turns == 3 and result.completed
        assert [r["tool"] for r in result.tool_calls] == ["move_to_pose"] + (
            ["get_body_state"] if accepted else []
        )
        assert '"pending"' not in str(model.seen_messages[-1])
    finally:
        backend.close()
