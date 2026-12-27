from __future__ import annotations

from pathlib import Path

import pytest

from somi.core.errors import PluginError
from somi.core.registry import CapabilityRegistry

SAMPLE_INTERFACE = """\
schema: somi.interface/v1
plugin:
  id: sim_arm_driver
  kind: driver
  version: 0.1.0
  embodiment_id: sim_6dof_arm
tools:
  - name: move_to_pose
    summary: Move end-effector to target pose in base_link frame
    capability: manipulation.move_to_pose
    params:
      x: { type: float, unit: m, frame: base_link, range: [-0.8, 0.8] }
      y: { type: float, unit: m, frame: base_link, range: [-0.8, 0.8] }
      z: { type: float, unit: m, frame: base_link, range: [0.02, 1.0] }
      speed_scale: { type: float, range: [0.05, 1.0], default: 0.3 }
    preconditions: [not in estop]
    side_effects: [moves arm]
    failure_modes:
      - { code: GUARD_REJECTED, hint: check charter workspace limits }
    safety: { risk: medium, requires_trust: L1 }
    examples:
      - { call: "move_to_pose(x=0.3, y=0.0, z=0.2)", note: pre-grasp }
"""


def test_load_yaml_and_export_schemas(tmp_path: Path) -> None:
    p = tmp_path / "interface.yaml"
    p.write_text(SAMPLE_INTERFACE, encoding="utf-8")

    reg = CapabilityRegistry()
    spec = reg.load_yaml(p)
    assert spec.plugin.id == "sim_arm_driver"
    assert reg.get_tool("move_to_pose").capability == "manipulation.move_to_pose"

    mcp_tools = reg.to_mcp_tools()
    assert len(mcp_tools) == 1
    assert mcp_tools[0]["name"] == "move_to_pose"
    assert "unit=m" in mcp_tools[0]["inputSchema"]["properties"]["x"]["description"]
    assert mcp_tools[0]["inputSchema"]["required"] == ["x", "y", "z"]
    assert "Preconditions:" in mcp_tools[0]["description"]

    openai_tools = reg.to_openai_tools()
    assert openai_tools[0]["type"] == "function"
    assert openai_tools[0]["function"]["name"] == "move_to_pose"


def test_duplicate_plugin_and_unknown_tool(tmp_path: Path) -> None:
    p = tmp_path / "interface.yaml"
    p.write_text(SAMPLE_INTERFACE, encoding="utf-8")

    reg = CapabilityRegistry()
    reg.load_yaml(p)
    with pytest.raises(PluginError):
        reg.load_yaml(p)
    with pytest.raises(PluginError):
        reg.get_tool("nonexistent")
