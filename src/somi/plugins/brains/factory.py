"""Shared assembly for single and multi-robot brains."""

from dataclasses import replace
from pathlib import Path

from somi.contracts.brain import Brain, BrainConfig, BrainContext, BrainFactory, BrainMode
from somi.core.errors import ConfigError


def resolve_brain_config(mode: BrainMode, path: Path | None, max_turns: int) -> BrainConfig | None:
    if mode == "disabled":
        return None
    if mode not in ("auto", "required"):
        raise ConfigError(f"Invalid brain mode: {mode}")
    try:
        config = BrainConfig.from_env(path)
    except ConfigError:
        if mode == "auto":
            return None
        raise
    if mode == "auto":
        try:
            import openai  # noqa: F401
        except ModuleNotFoundError as exc:
            if exc.name != "openai":
                raise
            return None
    return replace(config, max_turns=max_turns)


def build_brain(context: BrainContext, factory: BrainFactory | None = None) -> Brain | None:
    if factory is not None:
        return factory(context)
    if context.config is None:
        return None
    from somi.plugins.brains.openai_brain import OpenAIBrain

    return OpenAIBrain(
        context.config,
        context.registry,
        context.arbiter,
        embodiment_id=context.embodiment_id,
        memory=context.memory,
        body_profile=context.body_profile,
        charter=context.charter,
        include_task_hints=context.include_task_hints,
        session_description=context.session_description,
        client=context.client,
    )
