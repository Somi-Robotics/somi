"""OpenAI-compatible LLM Brain (works with DeepSeek, OpenAI, Ollama, etc.)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any, Protocol

from somi.arbiter.arbiter import Priority
from somi.core.errors import ConfigError, SomiError
from somi.core.feedback import extract_reassessment_reason
from somi.core.identity import IdentityScope
from somi.core.models import dotenv_values, model_from_file, resolve
from somi.guard.charter import Charter
from somi.hal.body_profile import BodyProfile
from somi.memory.store import ExperienceMeta, ExperienceNote, MemoryStore
from somi.registry.registry import CapabilityRegistry

_SYSTEM_PROMPT_BASE = """\
You are Somi, an embodied AI assistant controlling a robot through self-describing tools.
Rules:
1. Always inspect the scene and body state before moving to unknown targets.
2. Respect all physical units, coordinate frames and safety limits in tool descriptions and charter.
3. If a tool call is rejected by the Guard or fails, read the reason/rule and adjust safely.
4. Before calling tools, briefly explain your reasoning/next step in 1-2 sentences.
5. After manipulation (pick/place), always verify the physical outcome with vision or
   get_body_state() before reporting completion. Absence of detection alone is NOT proof of success.
6. If search_experience is available, search relevant topics before unfamiliar manipulation;
   only call propose_experience when a generalizable rule was learned (never for routine runs).
7. Always think, explain your reasoning, and reply in the same language as the user's message.
"""

_TASK_HINT_PICK_PLACE = (
    "Task hint — for pick-and-place: open gripper -> hover above object -> descend -> "
    "close gripper -> lift -> move above target -> descend -> open gripper -> lift clear."
)


def load_dotenv(path: Path) -> None:
    """Minimal ``.env`` loader (does not overwrite existing environment variables)."""
    for key, value in dotenv_values(path).items():
        os.environ.setdefault(key, value)


@dataclass(frozen=True)
class BrainConfig:
    api_key: str
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-chat"
    max_turns: int = 32
    collect_usage: bool = False

    @classmethod
    def from_env(cls, dotenv_path: Path | None = None) -> BrainConfig:
        values = dotenv_values(dotenv_path) | dict(os.environ)
        api_key = values.get("SOMI_LLM_API_KEY", "").strip()
        if not api_key or api_key == "your-api-key-here":
            raise ConfigError(
                "SOMI_LLM_API_KEY is not set; run somi space info to locate the active .env"
            )
        return cls(
            api_key=api_key,
            base_url=values.get("SOMI_LLM_BASE_URL", "").strip() or "https://api.deepseek.com",
            model=model_from_file(dotenv_path),
        )


@dataclass
class RunResult:
    reply: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    turns: int = 0
    experience_path: Path | None = None
    completed: bool = True


class BrainControl(Protocol):
    identity: IdentityScope

    @property
    def token(self) -> Event: ...
    def ensure_active(self, token: Event, *, manual: bool = False) -> None: ...
    def dispatch(
        self,
        tool_name: str,
        args: dict[str, Any],
        *,
        actor: str = "brain",
        priority: Priority = Priority.BRAIN,
        token: Event | None = None,
    ) -> dict[str, Any]: ...


class OpenAIBrain:
    """Runs an observe-plan-act tool-calling loop via an OpenAI-compatible API."""

    def __init__(
        self,
        config: BrainConfig,
        registry: CapabilityRegistry,
        arbiter: BrainControl,
        *,
        embodiment_id: str,
        memory: MemoryStore | None = None,
        body_profile: BodyProfile | None = None,
        charter: Charter | None = None,
        include_task_hints: bool = True,
        client: Any = None,
        session_description: str | None = None,
    ) -> None:
        self._config = config
        self._session_description = session_description
        self._registry = registry
        self._arbiter = arbiter
        self._embodiment_id = embodiment_id
        self._memory = memory
        self._body_profile = body_profile
        self._charter = charter
        self._include_task_hints = include_task_hints
        if client is not None:
            self._client = client
        else:
            try:
                from openai import OpenAI
            except ImportError as err:
                raise ConfigError(
                    "openai package is required for OpenAIBrain; run 'pip install openai'"
                ) from err

            self._client = OpenAI(api_key=config.api_key, base_url=config.base_url)

    def select_model(self, name: str) -> str:
        """Switch the next task on this client without changing endpoint or key."""
        self._config = replace(self._config, model=resolve(name))
        return self._config.model

    def build_system_prompt(self) -> str:
        if self._session_description:
            return _SYSTEM_PROMPT_BASE + "\n" + self._session_description
        robot = self._arbiter.identity.robot
        parts = [
            _SYSTEM_PROMPT_BASE,
            f"Robot: {robot.robot_id}, world: {robot.world_id}. Coordinates: base_link.",
        ]
        if self._include_task_hints:
            parts.append(_TASK_HINT_PICK_PLACE)
        if self._body_profile is not None:
            parts.append(self._body_profile.to_prompt_summary())
        else:
            parts.append(f"Current embodiment_id: {self._embodiment_id}")
        if self._charter is not None:
            parts.append(self._charter.to_prompt_summary())
        if self._memory is not None:
            ctx = self._memory.build_context(self._embodiment_id)
            if ctx:
                parts.append(ctx)
        return "\n\n".join(parts)

    def run(
        self,
        task: str,
        *,
        save_experience: bool = False,
        on_event: Any = None,
        token: Event | None = None,
        replay_feedback: str = "",
    ) -> RunResult:
        """Execute a natural-language task until completion or ``max_turns``."""
        with self._arbiter.identity.ensure_run():
            return self._run(task, save_experience, on_event, token, replay_feedback)

    def _complete_turn(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        turn: int,
        token: Event,
        on_event: Any,
    ) -> tuple[str, str, list[Any]]:
        self._arbiter.ensure_active(token)

        def usage(item: Any) -> None:
            total = getattr(getattr(item, "usage", None), "total_tokens", None)
            if self._config.collect_usage and on_event and isinstance(total, int):
                on_event("usage", {"turn": turn, "total_tokens": total})

        if self._config.collect_usage and on_event:
            on_event("turn", {"turn": turn})
        response = self._client.chat.completions.create(
            model=self._config.model,
            messages=messages,
            tools=tools,
            stream=True,
            **({"stream_options": {"include_usage": True}} if self._config.collect_usage else {}),
        )
        # Preserve compatibility with non-streaming test doubles returning choices directly.
        if isinstance(getattr(response, "choices", None), list):
            self._arbiter.ensure_active(token)
            usage(response)
            msg = response.choices[0].message
            reasoning = str(getattr(msg, "reasoning_content", None) or "")
            raw_content = str(msg.content or "")
            tool_calls = list(getattr(msg, "tool_calls", None) or [])
            return reasoning, raw_content, tool_calls

        reasoning_parts: list[str] = []
        content_parts: list[str] = []
        tc_acc: dict[int, dict[str, str]] = {}
        try:
            for chunk in response:
                self._arbiter.ensure_active(token)
                usage(chunk)
                choices = getattr(chunk, "choices", None)
                if not choices:
                    continue
                delta = choices[0].delta
                r_piece = getattr(delta, "reasoning_content", None)
                if r_piece:
                    r_text = str(r_piece)
                    reasoning_parts.append(r_text)
                    if on_event is not None:
                        on_event(
                            "stream_delta",
                            {"turn": turn, "kind": "reasoning", "text": r_text},
                        )
                c_piece = getattr(delta, "content", None)
                if c_piece:
                    c_text = str(c_piece)
                    content_parts.append(c_text)
                    if on_event is not None:
                        on_event(
                            "stream_delta",
                            {"turn": turn, "kind": "content", "text": c_text},
                        )
                for tc_delta in getattr(delta, "tool_calls", None) or []:
                    idx = int(getattr(tc_delta, "index", 0))
                    entry = tc_acc.setdefault(idx, {"id": "", "name": "", "arguments": ""})
                    tc_id = getattr(tc_delta, "id", None)
                    if tc_id:
                        entry["id"] = str(tc_id)
                    fn = getattr(tc_delta, "function", None)
                    if fn is not None:
                        fn_name = getattr(fn, "name", None)
                        if fn_name:
                            entry["name"] += str(fn_name)
                        fn_args = getattr(fn, "arguments", None)
                        if fn_args:
                            entry["arguments"] += str(fn_args)
        finally:
            close_fn = getattr(response, "close", None)
            if callable(close_fn):
                close_fn()

        self._arbiter.ensure_active(token)
        tool_calls = [
            SimpleNamespace(
                id=entry["id"],
                function=SimpleNamespace(name=entry["name"], arguments=entry["arguments"]),
            )
            for _, entry in sorted(tc_acc.items())
        ]
        return "".join(reasoning_parts), "".join(content_parts), tool_calls

    def _run(
        self,
        task: str,
        save_experience: bool,
        on_event: Any,
        token: Event | None,
        replay_feedback: str,
    ) -> RunResult:
        token = token or self._arbiter.token
        self._arbiter.ensure_active(token)
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.build_system_prompt()},
            {"role": "user", "content": task},
        ]
        if replay_feedback:
            messages.append({"role": "user", "content": replay_feedback})
        tools = self._registry.to_openai_tools()
        recorded_calls: list[dict[str, Any]] = []
        reply = ""

        for turn in range(1, self._config.max_turns + 1):
            reasoning, raw_content, tool_calls = self._complete_turn(
                messages, tools, turn, token, on_event
            )
            thought = raw_content.strip()

            if on_event is not None and (reasoning or thought):
                on_event("thought", {"turn": turn, "reasoning": reasoning, "content": thought})

            if not tool_calls:
                reply = thought
                exp_path = self._maybe_save(task, recorded_calls, reply, save_experience)
                return RunResult(
                    reply=reply,
                    tool_calls=recorded_calls,
                    turns=turn,
                    experience_path=exp_path,
                )

            assistant_msg: dict[str, Any] = {
                "role": "assistant",
                "content": raw_content,
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in tool_calls
                ],
            }
            if reasoning:
                assistant_msg["reasoning_content"] = reasoning
            messages.append(assistant_msg)

            interrupted: str | None = None
            for tc in tool_calls:
                name = str(tc.function.name)
                args: dict[str, Any] = {}
                try:
                    try:
                        parsed = json.loads(tc.function.arguments or "{}")
                    except (TypeError, ValueError) as err:
                        raise SomiError("Invalid JSON arguments") from err
                    if not isinstance(parsed, dict):
                        raise SomiError("Expected a JSON object")
                    args = parsed
                    if interrupted and name.rsplit("__", 1)[-1] != "stop_motion":
                        raise SomiError(
                            "Skipped queued tool; reassess after " + interrupted,
                            failure_kind="batch_interrupted",
                        )
                    result = self._arbiter.dispatch(
                        name, args, actor="brain", priority=Priority.BRAIN, token=token
                    )
                    payload: dict[str, Any] = {"ok": True, "result": result}
                    fb_reason = extract_reassessment_reason(result)
                    if fb_reason is not None:
                        interrupted = fb_reason
                except SomiError as exc:
                    self._arbiter.ensure_active(token)
                    fb_reason = extract_reassessment_reason(exc.details)
                    if fb_reason is not None:
                        interrupted = fb_reason
                    payload = {"ok": False, "error": exc.to_dict()}
                recorded_calls.append({"tool": name, "args": args, "payload": payload})
                if on_event is not None:
                    on_event("tool", {"turn": turn, "tool": name, "args": args, "payload": payload})
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": json.dumps(payload, ensure_ascii=False),
                    }
                )

        reply = "Reached maximum planning turns without final response."
        exp_path = self._maybe_save(task, recorded_calls, reply, save_experience)
        return RunResult(
            reply=reply,
            tool_calls=recorded_calls,
            turns=self._config.max_turns,
            completed=False,
            experience_path=exp_path,
        )

    def _maybe_save(
        self,
        task: str,
        calls: list[dict[str, Any]],
        reply: str,
        save: bool,
    ) -> Path | None:
        if not save or self._memory is None:
            return None
        used = list(dict.fromkeys(c["tool"] for c in calls))
        lines = [f"- Summary: {reply}" if reply else "- Summary: completed"]
        for c in calls:
            status = "ok" if c["payload"].get("ok") else c["payload"]["error"]["code"]
            lines.append(f"- `{c['tool']}({c['args']})` -> {status}")
        note = ExperienceNote(
            meta=ExperienceMeta(
                **self._arbiter.identity.current.model_dump(),
                schema_id="somi.experience/v1",
                task=task,
                status="draft",
                embodiment_id=self._embodiment_id,
                used_tools=used,
                outcome="failed" if any(not c["payload"]["ok"] for c in calls) else "partial",
            ),
            body="\n".join(lines),
        )
        return self._memory.save_experience(note)
