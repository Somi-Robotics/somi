"""OpenAI-compatible LLM Brain (works with DeepSeek, OpenAI, Ollama, etc.)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from somi.arbiter.arbiter import Arbiter, Priority
from somi.core.errors import ConfigError, SomiError
from somi.memory.store import ExperienceMeta, ExperienceNote, MemoryStore
from somi.registry.registry import CapabilityRegistry

_SYSTEM_PROMPT = """\
You are Somi, an embodied AI assistant controlling a robot through self-describing tools.
Rules:
1. Always inspect the scene (e.g. get_scene_objects) before moving to unknown targets.
2. Respect all physical units, coordinate frames and safety limits in tool descriptions.
3. If a tool call is rejected by the Guard, read the reason/rule and adjust safely.
4. For pick-and-place: open gripper -> hover above object -> descend -> close gripper ->
   lift -> move above target -> descend -> open gripper -> lift clear.
5. Before calling tools, briefly explain your reasoning/next step in 1-2 sentences.
6. Be concise when reporting completion to the user.
"""


def load_dotenv(path: Path) -> None:
    """Minimal ``.env`` loader (does not overwrite existing environment variables)."""
    if not path.is_file():
        return
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class BrainConfig:
    api_key: str
    base_url: str = "https://api.deepseek.com"
    model: str = "deepseek-chat"
    max_turns: int = 32

    @classmethod
    def from_env(cls, dotenv_path: Path | None = None) -> BrainConfig:
        if dotenv_path is not None:
            load_dotenv(dotenv_path)
        api_key = os.environ.get("SOMI_LLM_API_KEY", "").strip()
        if not api_key or api_key == "your-api-key-here":
            raise ConfigError(
                "SOMI_LLM_API_KEY is not set; copy .env.example to .env and add your key"
            )
        return cls(
            api_key=api_key,
            base_url=os.environ.get("SOMI_LLM_BASE_URL", "https://api.deepseek.com").strip(),
            model=os.environ.get("SOMI_LLM_MODEL", "deepseek-chat").strip(),
        )


@dataclass
class RunResult:
    reply: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    turns: int = 0
    experience_path: Path | None = None


class OpenAIBrain:
    """Runs an observe-plan-act tool-calling loop via an OpenAI-compatible API."""

    def __init__(
        self,
        config: BrainConfig,
        registry: CapabilityRegistry,
        arbiter: Arbiter,
        *,
        embodiment_id: str,
        memory: MemoryStore | None = None,
        client: Any = None,
    ) -> None:
        self._config = config
        self._registry = registry
        self._arbiter = arbiter
        self._embodiment_id = embodiment_id
        self._memory = memory
        if client is not None:
            self._client = client
        else:
            from openai import OpenAI

            self._client = OpenAI(api_key=config.api_key, base_url=config.base_url)

    def build_system_prompt(self) -> str:
        parts = [_SYSTEM_PROMPT, f"Current embodiment_id: {self._embodiment_id}"]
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
    ) -> RunResult:
        """Execute a natural-language task until completion or ``max_turns``."""
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self.build_system_prompt()},
            {"role": "user", "content": task},
        ]
        tools = self._registry.to_openai_tools()
        recorded_calls: list[dict[str, Any]] = []
        reply = ""

        for turn in range(1, self._config.max_turns + 1):
            response = self._client.chat.completions.create(
                model=self._config.model,
                messages=messages,
                tools=tools,
            )
            msg = response.choices[0].message
            reasoning = getattr(msg, "reasoning_content", None) or ""
            thought = str(msg.content or "").strip()
            tool_calls = getattr(msg, "tool_calls", None) or []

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

            messages.append(
                {
                    "role": "assistant",
                    "content": msg.content or "",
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
            )

            for tc in tool_calls:
                name = str(tc.function.name)
                args: dict[str, Any] = json.loads(tc.function.arguments or "{}")
                try:
                    result = self._arbiter.dispatch(
                        name, args, actor="brain", priority=Priority.BRAIN
                    )
                    payload: dict[str, Any] = {"ok": True, "result": result}
                except SomiError as exc:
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
                schema_id="somi.experience/v1",
                task=task,
                status="draft",
                embodiment_id=self._embodiment_id,
                used_tools=used,
                outcome="success",
            ),
            body="\n".join(lines),
        )
        return self._memory.save_experience(note)
