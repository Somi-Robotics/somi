"""OpenAI-compatible LLM Brain (works with DeepSeek, OpenAI, Ollama, etc.)."""

from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor, wait
from contextvars import copy_context
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any

from somi.contracts.body import BodyProfile
from somi.contracts.brain import BrainConfig, BrainControl, RunResult
from somi.contracts.control import Priority
from somi.contracts.feedback import extract_reassessment_reason
from somi.contracts.memory import BrainMemory
from somi.contracts.note import ExperienceMeta, ExperienceNote
from somi.core.errors import ConfigError, SomiError
from somi.core.registry.registry import CapabilityRegistry
from somi.core.workspace.models import resolve
from somi.plugins.brains.context import ObservationHistory, encode, provider_usage, request_sizes
from somi.safety.guard.charter import Charter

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
8. Installed cameras may be disabled. Check get_body_state.cameras for current access per robot.
   Specify an allowed camera explicitly. If none are allowed, report the limitation.
"""

_TASK_HINT_PICK_PLACE = (
    "Task hint — for pick-and-place: open gripper -> hover above object -> descend -> "
    "close gripper -> lift -> move above target -> descend -> open gripper -> lift clear."
)


class OpenAIBrain:
    """Runs an observe-plan-act tool-calling loop via an OpenAI-compatible API."""

    def __init__(
        self,
        config: BrainConfig,
        registry: CapabilityRegistry,
        arbiter: BrainControl,
        *,
        embodiment_id: str,
        memory: BrainMemory | None = None,
        body_profile: BodyProfile | None = None,
        charter: Charter | None = None,
        include_task_hints: bool = True,
        client: Any = None,
        session_description: str | None = None,
    ) -> None:
        self._config = config
        self._planner = ThreadPoolExecutor(max_workers=1) if config.overlap_observation else None
        self._session_description = session_description
        self._registry = registry
        self._arbiter = arbiter
        self._embodiment_id = embodiment_id
        self._memory = memory
        self._body_profile = body_profile
        self._charter = charter
        self._include_task_hints = include_task_hints
        self._owns_client = client is None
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

    def close(self) -> None:
        if self._planner:
            self._planner.shutdown(wait=False, cancel_futures=True)
        if self._owns_client:
            self._owns_client = False
            self._client.close()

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
            if self._config.collect_usage and on_event and getattr(item, "usage", None) is not None:
                fields = provider_usage(item)
                if "total_tokens" in fields:
                    on_event("usage", {"turn": turn, **fields})

        if self._config.collect_usage and on_event:
            on_event("turn", {"turn": turn, **request_sizes(messages, tools)})
        response = self._client.chat.completions.create(
            model=self._config.model,
            messages=messages,
            **({"tools": tools} if tools else {}),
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
        history = ObservationHistory() if self._config.compact_history else None
        recorded_calls: list[dict[str, Any]] = []
        reply = ""

        config = self._config
        reads = (
            {
                spec.name
                for spec in self._registry.list_tools()
                if spec.safety.read_only
                and spec.name.rsplit("__", 1)[-1] in {"get_body_state", "detect_objects_vision"}
                and not (config.report_policy or config.action_review or config.reply_review)
            }
            if config.overlap_observation
            else set()
        )
        read_tools = [t for t in tools if t["function"]["name"] in reads] if reads else []
        reserved = 0
        planned: tuple[str, str, list[Any]] | None = None
        revision = False
        for turn in range(1, self._config.max_turns + 1):
            policy = self._config.report_policy
            report_reason = (
                policy(recorded_calls, turn == self._config.max_turns) if policy else None
            )
            if policy and turn == self._config.max_turns - 4 and not report_reason:
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Five turns remain including this one. Allow time to finish safely "
                            "and give a final answer. If uncertain, report uncertainty."
                        ),
                    }
                )
            if report_reason:
                self._arbiter.ensure_active(token)
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            "Final response only. No more tools. Follow the requested "
                            "answer format. Report uncertainty if the available evidence "
                            "cannot confirm the goal. Ending planning does not imply success."
                        ),
                    }
                )
                if on_event:
                    on_event("finalize", {"turn": turn, "reason": report_reason})
            if turn == reserved:
                self._arbiter.ensure_active(token)
                if planned is None:
                    continue
                reasoning, raw_content, tool_calls = planned
            else:
                reasoning, raw_content, tool_calls = self._complete_turn(
                    messages, [] if report_reason or revision else tools, turn, token, on_event
                )
            if (report_reason or revision) and tool_calls:
                return RunResult(
                    "Unexpected tool request during final response.",
                    recorded_calls,
                    turn,
                    completed=False,
                )
            thought = raw_content.strip()

            if on_event is not None and (reasoning or thought):
                on_event("thought", {"turn": turn, "reasoning": reasoning, "content": thought})

            if not tool_calls:
                review = self._config.reply_review
                if review and not revision and turn < self._config.max_turns:
                    reminder = review(recorded_calls, thought)
                    if reminder:
                        revision = True
                        messages.append({"role": "assistant", "content": thought})
                        messages.append({"role": "user", "content": reminder})
                        continue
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
                    if (
                        read_tools
                        and len(tool_calls) == 1
                        and name.rsplit("__", 1)[-1] == "move_to_pose"
                        and turn + 1 < config.max_turns
                    ):
                        reserved = turn + 1
                        planned = None
                        pending = [
                            *messages,
                            {
                                "role": "tool",
                                "tool_call_id": tc.id,
                                "content": '{"status":"pending"}',
                            },
                            {
                                "role": "user",
                                "content": "Select one read-only observation for AFTER "
                                "this motion succeeds. Do not assume success or issue any "
                                "movement.",
                            },
                        ]

                        # Keep motion on the caller thread. Never publish speculative text.
                        def progress(kind: str, data: dict[str, Any]) -> None:
                            if on_event and not token.is_set() and kind in {"turn", "usage"}:
                                on_event(kind, data)

                        assert self._planner is not None
                        future = self._planner.submit(
                            copy_context().run,
                            self._complete_turn,
                            pending,
                            read_tools,
                            reserved,
                            token,
                            progress,
                        )
                        try:
                            result = self._arbiter.dispatch(
                                name, args, actor="brain", priority=Priority.BRAIN, token=token
                            )
                            while not wait([future], timeout=0.05).done:
                                self._arbiter.ensure_active(token)
                            try:
                                _, _, requests = future.result()
                            except Exception:
                                self._arbiter.ensure_active(token)
                                requests = []
                                if on_event:
                                    on_event("observation_plan_failed", {"turn": reserved})
                            self._arbiter.ensure_active(token)
                            if (
                                len(requests) == 1
                                and requests[0].function.name in reads
                                and extract_reassessment_reason(result) is None
                            ):
                                planned = ("", "", requests)
                        finally:
                            future.cancel()
                    else:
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
                        "content": encode(payload),
                    }
                )

                if history is not None:
                    history.track(messages, turn, name, payload)

            if self._config.action_review and turn < self._config.max_turns:
                reminder = self._config.action_review(recorded_calls)
                if reminder:
                    messages.append({"role": "user", "content": reminder})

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
