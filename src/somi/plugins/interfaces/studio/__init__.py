"""Local browser workspace for an already assembled session."""

from collections.abc import Callable
from pathlib import Path

from somi.core.extensions.catalog import PluginCatalog
from somi.core.runtime.session import SomiSession


def interface() -> Callable[..., None]:
    return launch


def launch(
    session: SomiSession,
    cat: PluginCatalog,
    root: Path,
    port: int,
    browser: bool,
    model: str | None,
) -> None:
    from somi.plugins.interfaces.studio.server import serve

    source = session.current.backend.view_source()
    serve(session, source, cat, root.name, model, port, browser)
