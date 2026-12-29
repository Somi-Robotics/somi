"""Local model names and per-command selection. No credentials are persisted here."""

from __future__ import annotations

import json
import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

from somi.core.errors import ConfigError
from somi.core.workspace.config import Settings
from somi.core.workspace.files import atomic_write
from somi.core.workspace.paths import env_file
from somi.i18n import t

_OVERRIDE: ContextVar[str | None] = ContextVar("model_override", default=None)
BUILTINS = {"flash": "deepseek-flash", "pro": "deepseek-v4-pro"}


def dotenv_values(path: Path | None) -> dict[str, str]:
    result: dict[str, str] = {}
    if path is not None and path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            name, sep, value = line.partition("=")
            if name.strip() and not name.lstrip().startswith("#") and sep:
                result.setdefault(name.strip(), value.strip().strip('"').strip("'"))
    return result


def _file() -> Path:
    return Settings.from_env().home / "models.json"


def validate_model_id(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./:+@-]{0,199}", value):
        raise ConfigError(t("cli.model_error"))
    return value


def preferences() -> tuple[str | None, dict[str, str]]:
    path = _file()
    if not path.is_file():
        return None, {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        default = data.get("default")
        aliases = {
            validate_model_id(k): validate_model_id(v) for k, v in data.get("aliases", {}).items()
        }
        return validate_model_id(default) if default is not None else None, aliases
    except (ValueError, TypeError, AttributeError, ConfigError) as exc:
        raise ConfigError(t("cli.model_settings", path=path)) from exc


def aliases() -> dict[str, str]:
    return BUILTINS | preferences()[1]


def resolve(name: str) -> str:
    name = validate_model_id(name.strip())
    return aliases().get(name, name)


def save_choice(default: str | None, custom: dict[str, str]) -> None:
    path = _file()
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps({"default": default, "aliases": custom}, indent=2) + "\n")


def effective_model() -> str:
    return model_from_file(env_file())


def model_from_file(path: Path | None) -> str:
    selected = _OVERRIDE.get()
    if selected:
        return selected
    env = os.environ.get("SOMI_LLM_MODEL", "").strip()
    if env:
        return resolve(env)
    default, _ = preferences()
    if default:
        return default
    return resolve(dotenv_values(path).get("SOMI_LLM_MODEL") or "deepseek-chat")


@contextmanager
def model_choice(name: str | None) -> Iterator[None]:
    token = _OVERRIDE.set(resolve(name) if name is not None else _OVERRIDE.get())
    try:
        yield
    finally:
        _OVERRIDE.reset(token)


def complete_model(incomplete: str) -> list[str]:
    try:
        names = aliases()
        return sorted(
            n for n in {*names, *names.values(), effective_model()} if n.startswith(incomplete)
        )
    except (ConfigError, OSError):
        return []
