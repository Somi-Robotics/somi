"""Optional simulator check for locally verified models."""

from pathlib import Path


def compile_and_step(xml_path: Path) -> None:
    import mujoco

    model = mujoco.MjModel.from_xml_path(str(xml_path))
    mujoco.mj_step(model, mujoco.MjData(model))
