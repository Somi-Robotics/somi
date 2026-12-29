"""Install a non-arm SDK fixture in a temporary home, outside the source tree."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from somi.sdk import SomiRuntime, install_plugin, scaffold_plugin


def install(root: Path) -> None:
    os.environ["SOMI_HOME"] = str(root / "home")
    os.environ.pop("SOMI_PLUGIN_PATH", None)
    plugin = scaffold_plugin(root, "weather_mast")
    for name in ("plugin", "interface", "body"):
        file = plugin / f"{name}.yaml"
        spec = yaml.safe_load(file.read_text(encoding="utf8"))
        if name == "plugin":
            spec.pop("demos")
            spec["robots"][0].update(robot_type="Weather mast", dof=1)
            spec["summary"] = "Stationary probe"
        elif name == "body":
            spec["identity"]["type"] = "custom"
            spec["structure"] = dict(degrees_of_freedom=1, end_effector="none")
            spec["motion"]["control_mode"] = "passive"
            spec["capabilities"] = spec["capabilities"][-1:]
        else:
            spec["tools"] = spec["tools"][-1:]
        file.write_text(yaml.safe_dump(spec), encoding="utf8")
    (plugin / "backend.py").write_text(
        """from somi.sdk import RobotBackend, Signal, IdentityScope
class Mast(RobotBackend):
    embodiment_id="ext_weather_mast_v1"
    def __init__(self):
        self.identity=IdentityScope()
    def display_signals(self):
        return (Signal(field="heat",group="temperature",label="Temperature",unit="K"),
                Signal(field="wind",group="wind",label="Wind",unit="m/s",axes=("E","N")))
    def state(self):
        return {"temperature":290.5,"wind":[2.,3.]}
    display_state=state
    def execute(self,tool_name,args):
        assert tool_name=="get_body_state"
        return self.state()
    def estop(self): pass
    def close(self): pass
def create_backend(*,gui=False):
    return Mast()
""",
        encoding="utf8",
    )
    install_plugin(plugin)


if __name__ == "__main__":
    with TemporaryDirectory() as d:
        base = Path(d)
        install(base)
        rt = SomiRuntime.build(space_dir=base / "space", body="weather_mast", minimal=True)
        try:
            assert rt.arbiter.dispatch("get_body_state", {})["wind"] == [2, 3]
            rt.backend.signal_access.select(["wind"])
            assert "temperature" not in rt.arbiter.dispatch("get_body_state", {})
        finally:
            rt.close()
