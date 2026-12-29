"""Stable CLI paths. Discovery never creates files or searches the working directory."""

import os
import re
import shutil
from pathlib import Path
from typing import Any

import yaml

from somi.core.errors import ConfigError
from somi.core.resources import RESOURCE_ROOT, TEMPLATE_DIR
from somi.core.workspace.config import Settings
from somi.core.workspace.files import atomic_write


def home() -> Path:
    return Settings.from_env().home.resolve()


def project() -> Path | None:
    if os.getenv("SOMI_HOME") or not (RESOURCE_ROOT / "pyproject.toml").is_file():
        return None
    return RESOURCE_ROOT


def env_file() -> Path:
    if override := os.getenv("SOMI_ENV_FILE"):
        path = Path(override).expanduser().absolute()
        if not path.is_file():
            raise ConfigError(f"SOMI_ENV_FILE missing: {path}")
        return path
    path = home() / ".env"
    root = project()
    if not path.exists() and root and (root / ".env").is_file():
        return root / ".env"
    return path


def named_space(name: str) -> Path:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", name):
        raise ConfigError(
            "Invalid space name / 空间名须以字母或数字开头，仅允许字母、数字、下划线和短横线"
        )
    path = home() / "spaces" / name
    if path.is_symlink() or path.parent.is_symlink():
        raise ConfigError(f"Unexpected symbolic link: {path}")
    return path


def config() -> dict[str, Any]:
    path = home() / "config.yaml"
    if not path.exists():
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (yaml.YAMLError, UnicodeError):
        raise ConfigError(f"Invalid YAML: {path}") from None
    if data is None:
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("active_space", ""), str):
        raise ConfigError(f"Invalid configuration: {path}")
    return data


def is_vault(path: Path) -> bool:
    return all((path / f).is_file() for f in ("somi.yaml", "charter.yaml"))


def select_space(name: str | None) -> None:
    data = config()
    if name is None:
        data.pop("active_space", None)
    else:
        if not is_vault(named_space(name)):
            raise ConfigError(f"Missing vault / 请先创建工作空间: somi space create {name}")
        data["active_space"] = name
    home().mkdir(mode=0o700, parents=True, exist_ok=True)
    atomic_write(home() / "config.yaml", yaml.safe_dump(data, allow_unicode=True))


def resolve_space(explicit: Path | None = None) -> Path:
    if explicit is not None:
        return explicit.expanduser().absolute()
    if override := os.getenv("SOMI_SPACE"):
        return Path(override).expanduser().absolute()
    name = config().get("active_space")
    if name is not None:
        path = named_space(name)
        if not is_vault(path):
            raise ConfigError(f"Missing active space: {path} (somi space use --reset)")
        return path
    root = project()
    if root and is_vault(root / "somi_space"):
        return root / "somi_space"
    return named_space("default")


def ensure_vault(space_dir: Path) -> bool:
    """Initialize a missing or empty vault. Never repair a partial charter silently."""
    exists = space_dir.exists()
    if exists and (space_dir.is_symlink() or not space_dir.is_dir() or any(space_dir.iterdir())):
        return False
    shutil.copytree(TEMPLATE_DIR, space_dir, dirs_exist_ok=exists)
    return True


def scene_space(scene_id: str, root: Path | None = None) -> Path:
    """Initialize the parent vault before creating per-robot scene directories."""

    path = resolve_space(root)
    ensure_vault(path)
    return path / "scenes" / scene_id
