"""Shared, ownership-safe assembly of local interactive sessions."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from somi.contracts.brain import BrainConfig, BrainMode
from somi.core.errors import ConfigError
from somi.core.extensions.catalog import PluginCatalog
from somi.core.runtime.assembly import SomiRuntime
from somi.core.runtime.session import SomiSession
from somi.core.workspace.paths import env_file, scene_space
from somi.i18n import t


@contextmanager
def open_session(
    cat: PluginCatalog,
    root: Path,
    *,
    scene: str | None,
    body: str | None,
    mode: BrainMode,
    gui: bool = False,
    vision: bool = True,
    max_turns: int = 40,
    cameras: list[str] | None = None,
    signals: list[str] | None = None,
    task_hints: bool = True,
    realtime: bool = False,
) -> Iterator[tuple[SomiSession, BrainConfig | None]]:
    if scene and body:
        raise ConfigError(t("cli.exclusive"))
    reg = cat.get_scene(scene) if scene else None
    if not reg and body and body not in cat.robots:
        reg = cat.try_get_scene(body)
    if reg:
        if not reg.spec.interactive:
            raise ConfigError(t("cli.unsupported", scene=reg.id))
        if reg.spec.vision_required and not vision:
            raise ConfigError(t("cli.vision_required", scene=reg.id))
        session, config = reg.build_session(
            space_dir=scene_space(reg.id, root),
            gui=gui,
            vision=vision,
            max_turns=max_turns,
            include_task_hints=task_hints,
            dotenv_path=env_file(),
            brain_mode=mode,
            realtime=realtime,
        )
    else:
        rt = SomiRuntime.build(
            space_dir=root,
            body=body or "arm6dof",
            gui=gui,
            vision=vision,
            max_turns=max_turns,
            include_task_hints=task_hints,
            audit_filename="tui_session.jsonl" if mode == "auto" else "studio_session.jsonl",
            dotenv_path=env_file(),
            brain_mode=mode,
            catalog=cat,
        )
        try:
            session = SomiSession.single(rt)
        except BaseException:
            rt.close()
            raise
        config = rt.brain_config
    try:
        session.configure_cameras(cameras or [])
        session.configure_signals(signals or [])
        yield session, config
    finally:
        session.close()
