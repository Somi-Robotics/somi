"""Smoke-test an installed minimal wheel outside the checkout, without network access."""

import os
import sys
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory


def main() -> None:
    for package in (
        "mujoco",
        "openai",
        "textual",
        "torch",
        "cv2",
        "jax",
        "tensorflow",
        "gymnasium",
    ):
        assert find_spec(package) is None, package

    def offline(event: str, args: tuple[object, ...]) -> None:
        if event in {"socket.connect", "socket.getaddrinfo"}:
            raise AssertionError(event)

    sys.addaudithook(offline)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        os.environ["SOMI_HOME"] = str(root / "home")
        os.environ.pop("SOMI_PLUGIN_PATH", None)
        os.environ["SOMI_LLM_API_KEY"] = "dummy"
        from somi.common.station import StationPose
        from somi.core.errors import GuardRejectionError
        from somi.core.extensions import PluginCatalog, install_plugin, scaffold_plugin
        from somi.safety.guard.shared_zone import SharedZoneCoordinator
        from somi.sdk import SomiRuntime

        for retired in ("hal", "runtime", "session", "brain", "guard", "memory"):
            assert find_spec("somi." + retired) is None, retired
        assert not SharedZoneCoordinator().has_zones()
        assert StationPose().world_to_local_pos([1, 2, 3]).tolist() == [1, 2, 3]
        assert "mujoco" in PluginCatalog.discover().get_robot("cartesian").status
        assert "handover" in PluginCatalog.discover().benchmarks
        assert PluginCatalog.discover().get_plugin("tui").missing_modules == ["textual"]
        assert "somi.plugins.interfaces.tui.app" not in sys.modules
        install_plugin(scaffold_plugin(root / "source", "minimal_arm"))
        rt = SomiRuntime.build(space_dir=root / "space", body="minimal_arm", minimal=True)
        try:
            assert rt.brain is None
            assert rt._exp_engine is None and rt._memory is None
            assert not any("experience" in tool.name for tool in rt.registry.list_tools())
            target = {"x": 0.1, "y": 0.1, "z": 0.2}
            assert rt.arbiter.dispatch("move_to_pose", target)["reached_pos_m"] == [0.1, 0.1, 0.2]
            for takeover in (False, True):
                if takeover:
                    rt.arbiter.takeover()
                try:
                    rt.arbiter.dispatch("move_to_pose", target if takeover else dict(target, x=9))
                except GuardRejectionError:
                    continue
                raise AssertionError("Unexpected movement")
            events = list(rt.audit.read_all())
            assert any(e.event_type == "human_takeover" for e in events)
            assert any(e.tool == "move_to_pose" and e.outcome == "ok" for e in events)
        finally:
            rt.close()
        assert not any(name.startswith("somi.plugins.") for name in sys.modules)
        print("Minimal runtime OK")


if __name__ == "__main__":
    main()
