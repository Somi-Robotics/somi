"""Local-only browser interface for the built-in shared simulation."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from somi.core.errors import ConfigError
from somi.core.extensions.catalog import PluginCatalog
from somi.core.workspace import env_file, scene_space


def interface() -> Callable[..., None]:
    return launch


def launch(
    cat: PluginCatalog,
    scene: str,
    root: Path,
    port: int,
    browser: bool,
    online: bool,
    max_turns: int,
) -> None:
    from somi.plugins.brains.factory import resolve_brain_config
    from somi.plugins.scenes.dual_handover import build_dual_vx300s_runtimes, handover_session
    from somi.plugins.studio.server import serve

    reg = cat.get_scene(scene)
    if reg.id != "dual_handover" or reg.plugin.source != "builtin":
        raise ConfigError("Studio currently supports --scene dual_handover")
    config = resolve_brain_config("required" if online else "disabled", env_file(), max_turns)
    pair = build_dual_vx300s_runtimes(scene_space(reg.id, root), realtime=True)
    try:
        session = handover_session(pair, config)
    except BaseException:
        pair.close()
        raise
    try:
        serve(session, pair.world, cat, root.name, config.model if config else None, port, browser)
    finally:
        session.close()
