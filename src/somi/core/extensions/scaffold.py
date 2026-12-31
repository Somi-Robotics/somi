"""Plugin scaffold generator creating a ready-to-install external Somi robot plugin."""

from __future__ import annotations

import re
from pathlib import Path

from somi.core.errors import ConfigError

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def scaffold_plugin(target_root: Path, plugin_id: str) -> Path:
    """Generate a minimal external robot + demo plugin under ``target_root / plugin_id``."""
    if not _ID_RE.match(plugin_id):
        raise ConfigError(
            f"Invalid plugin id {plugin_id!r} (use lowercase letters, digits, '-' or '_')",
            plugin_id=plugin_id,
        )
    dest = target_root / plugin_id
    if dest.exists():
        raise ConfigError(f"Target directory already exists: {dest}", path=str(dest))
    dest.mkdir(parents=True, exist_ok=True)

    embodiment_id = f"ext_{plugin_id}_v1"
    (dest / "plugin.yaml").write_text(
        f"""schema: somi.plugin/v1
sdk_api: somi.sdk/v1
id: {plugin_id}
kind: bundle
version: 0.1.0
name: {plugin_id.replace("_", " ").replace("-", " ").title()}
summary: External simulated 3-DOF Somi robot plugin
robots:
  - id: {plugin_id}
    embodiment_id: {embodiment_id}
    name: {plugin_id}
    robot_type: External Sim Arm
    dof: 3
    body: body.yaml
    interface: interface.yaml
    entrypoint: backend.py:create_backend
    summary: Lightweight external robot driver
demos:
  - id: {plugin_id}_demo
    robots: 1
    supports_llm: false
    default_body: {plugin_id}
    entrypoint: demo.py:run
    summary: Move {plugin_id} to a safe pose through Guard and Arbiter
""",
        encoding="utf-8",
    )

    (dest / "body.yaml").write_text(
        f"""schema: somi.body/v1
identity:
  embodiment_id: {embodiment_id}
  type: cartesian_gantry
  environment: simulation
structure:
  degrees_of_freedom: 3
  base_frame: base_link
  end_effector: parallel_gripper
  gripper_max_opening_m: 0.08
  max_payload_kg: 0.5
sensors: []
motion:
  control_mode: cartesian_position
  inverse_kinematics: false
  orientation_control: false
capabilities:
  - manipulation.move_to_pose
  - manipulation.stop_motion
  - proprioception.get_body_state
notes:
  - Generated external Somi plugin template (no core code changes required).
""",
        encoding="utf-8",
    )

    (dest / "interface.yaml").write_text(
        f"""schema: somi.interface/v1
plugin:
  id: {plugin_id}_driver
  kind: driver
  version: 0.1.0
  embodiment_id: {embodiment_id}
tools:
  - name: move_to_pose
    summary: Move the simulated end-effector to (x, y, z) in base_link frame
    capability: manipulation.move_to_pose
    params:
      x: {{ type: float, unit: m, frame: base_link, range: [-0.5, 0.5] }}
      y: {{ type: float, unit: m, frame: base_link, range: [-0.5, 0.5] }}
      z: {{ type: float, unit: m, frame: base_link, range: [0.02, 0.5] }}
      speed_scale: {{ type: float, range: [0.05, 1.0], default: 0.3 }}
    safety: {{ risk: medium, requires_trust: L1 }}
  - name: stop_motion
    summary: Immediately halt motion
    capability: manipulation.stop_motion
    params: {{}}
    safety: {{ risk: low, requires_trust: L1 }}
  - name: get_body_state
    summary: Query current end-effector position and estop status
    capability: proprioception.get_body_state
    params: {{}}
    safety: {{ risk: low, requires_trust: L1, read_only: true }}
""",
        encoding="utf-8",
    )

    (dest / "backend.py").write_text(
        f'''"""Simulated external RobotBackend for plugin {plugin_id!r}."""

from __future__ import annotations

from typing import Any

from somi.sdk import IdentityScope, PluginError, RobotBackend


class ExternalSimBackend(RobotBackend):
    def __init__(self, *, gui: bool = False) -> None:
        self.identity = IdentityScope()
        self._pos = [0.0, 0.0, 0.15]
        self._estopped = False
        self._gui = gui

    @property
    def embodiment_id(self) -> str:
        return "{embodiment_id}"

    def estop(self) -> None:
        self._estopped = True

    def state(self) -> dict[str, Any]:
        return {{
            "embodiment_id": self.embodiment_id,
            **self.identity.current.model_dump(),
            "ee_pos_m": list(self._pos),
            "frame": "base_link",
            "estopped": self._estopped,
        }}

    def execute(self, tool_name: str, args: dict[str, Any]) -> dict[str, Any]:
        if tool_name == "get_body_state":
            return self.state()
        if tool_name == "stop_motion":
            self.estop()
            return {{"estopped": True, "pos_m": list(self._pos)}}
        if tool_name == "move_to_pose":
            self.check_cancelled()
            self._estopped = False
            self._pos = [float(args["x"]), float(args["y"]), float(args["z"])]
            return {{"reached_pos_m": list(self._pos), "frame": "base_link", "estopped": False}}
        raise PluginError(f"unsupported tool: {{tool_name!r}}", tool=tool_name)

    def close(self) -> None:
        return None


def create_backend(*, gui: bool = False) -> RobotBackend:
    return ExternalSimBackend(gui=gui)
''',
        encoding="utf-8",
    )

    (dest / "demo.py").write_text(
        f'''"""Demo runner for external plugin {plugin_id!r}."""

from __future__ import annotations

import tempfile
from pathlib import Path

from somi.sdk import SomiRuntime


def run(
    *,
    body: str | None = None,
    gui: bool = False,
    space: Path | None = None,
    **_: object,
) -> int:
    space_dir = space or (Path(tempfile.mkdtemp(prefix="somi_ext_")) / "vault")
    rt = SomiRuntime.build(
        space_dir=space_dir,
        body=body or "{plugin_id}",
        gui=gui,
        vision=False,
        brain_mode="disabled",
    )
    try:
        res = rt.arbiter.dispatch("move_to_pose", {{"x": 0.1, "y": 0.1, "z": 0.2}}, actor="demo")
        print(f"[{plugin_id}_demo] reached={{res['reached_pos_m']}}")
        return 0
    finally:
        rt.close()
''',
        encoding="utf-8",
    )

    (dest / "README.md").write_text(
        f"# {plugin_id}\n\n"
        "Edit `body.yaml` and `interface.yaml` alongside `backend.py`. "
        "Run the following from the parent directory in a trusted local environment.\n\n"
        f"```sh\nsomi plugin check {plugin_id}\nsomi plugin install {plugin_id}\n"
        f"somi demo run {plugin_id}_demo\n```\n",
        encoding="utf8",
    )
    (dest / "resources").mkdir()
    (dest / "resources" / "defaults.yaml").write_text("{}\n", encoding="utf8")
    return dest
