"""Built-in Somi Relay four-robot MuJoCo preview scene plugin."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from somi.contracts.brain import BrainMode
from somi.contracts.driver import RobotBackend
from somi.plugins.scenes.relay.road import command


def check(*, quality: str = "fast", **_: Any) -> dict[str, Any]:
    import mujoco

    from somi.plugins.scenes.relay import assemble

    assemble.check_layouts(quality)
    model, data = assemble.load(quality=quality)
    mujoco.mj_step(model, data)
    return {
        "scene": "relay",
        "ok": True,
        "joints": int(model.njnt),
        "actuators": int(model.nu),
        "cameras": int(model.ncam),
    }


def launch(
    *,
    gui: bool = False,
    parked: bool = False,
    drive: bool = False,
    steps: int = 120,
    quality: str = "fast",
    hold_seconds: float | None = None,
    **_: Any,
) -> int:
    import mujoco

    from somi.plugins.scenes.relay import assemble

    if drive and not gui:
        assemble.trip(quality)
        return 0
    model, data = assemble.load(parked=parked, travel=drive, quality=quality)
    if gui:
        from somi.plugins.simulators.mujoco.viewer_support import launch_passive_viewer

        with launch_passive_viewer(model, data) as viewer:
            with viewer.lock():
                mujoco.mjv_defaultFreeCamera(model, viewer.cam)
            for _step in range(0 if drive else max(0, steps)):
                if not viewer.is_running():
                    break
                mujoco.mj_step(model, data)
                viewer.sync()
            deadline = None if hold_seconds is None else time.monotonic() + float(hold_seconds)
            start = time.monotonic()
            try:
                while viewer.is_running() and (deadline is None or time.monotonic() < deadline):
                    if drive:
                        until = min(time.monotonic() - start, data.time + 0.25)
                        while data.time < until:
                            command(data, data.time)
                            mujoco.mj_step(model, data)
                    viewer.sync()
                    time.sleep(0.016 if drive else 0.03)
            except KeyboardInterrupt:
                pass
    else:
        mujoco.mj_step(model, data, nstep=max(1, steps))
        print(
            f"[scene:relay] stepped {max(1, steps)} ticks "
            f"(joints={model.njnt}, actuators={model.nu}, cameras={model.ncam})"
        )
    return 0


def demo(
    *,
    gui: bool = False,
    hold_seconds: float | None = None,
    space: Any = None,
    llm: bool = False,
    max_turns: int = 40,
    task: str | None = None,
    **_: Any,
) -> int:
    from somi.core.workspace.paths import env_file, scene_space
    from somi.plugins.brains.factory import resolve_brain_config

    config = resolve_brain_config("required" if llm else "disabled", env_file(), max_turns)

    from somi.plugins.scenes.relay import assembly

    assembly.run(
        gui, space=scene_space("relay", space), hold_seconds=hold_seconds, config=config, task=task
    )
    return 0


def learning(*, gui: bool = False, space: Any = None, **_: Any) -> int:
    from somi.core.errors import ConfigError
    from somi.core.extensions.catalog import PluginCatalog
    from somi.core.workspace.paths import scene_space

    if gui:
        raise ConfigError("Offline camera comparison runs headlessly")
    from somi.plugins.scenes.relay import selection

    catalog = PluginCatalog.discover()
    root = scene_space("relay_learning", space)
    from somi.core.extensions.services import demo_services

    with demo_services(catalog, "relay_learning", root) as services:
        selection.compare(services["rl"], services["dream"])
    return 0


def _driver(role: str, world: Any) -> RobotBackend:
    from somi.core.errors import ConfigError

    if world is None:
        raise ConfigError("Shared Relay world required. Use somi demo run relay")
    from somi.plugins.scenes.relay.relay_control import RelayBackend

    return RelayBackend(role, world)


def cart_driver(*, world: Any = None, gui: bool = False) -> RobotBackend:
    return _driver("cart", world)


def g1_driver(*, world: Any = None, gui: bool = False) -> RobotBackend:
    return _driver("g1", world)


def build_session(
    *,
    space_dir: Path,
    gui: bool = False,
    brain_mode: BrainMode = "auto",
    dotenv_path: Path | None = None,
    max_turns: int = 40,
    realtime: bool = False,
    **_: Any,
) -> tuple[Any, Any]:
    from somi.plugins.brains.factory import resolve_brain_config

    config = resolve_brain_config(brain_mode, dotenv_path, max_turns)
    from somi.plugins.scenes.relay import assembly

    session, _cell = assembly.build(space_dir, gui, config, realtime=realtime)
    return session, config
