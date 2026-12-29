"""Official terminal interface. The host owns the robot session."""

from collections.abc import Callable

from somi.core.runtime.session import SomiSession


def interface() -> Callable[[SomiSession, str, bool], None]:
    from somi.plugins.interfaces.tui.app import SomiTUI

    def run(session: SomiSession, model_name: str, vision: bool) -> None:
        SomiTUI.from_session(session, model_name=model_name, vision_mode=vision).run()

    return run
