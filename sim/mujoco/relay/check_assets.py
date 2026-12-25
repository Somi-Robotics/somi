"""Local compilation and gravity smoke checks, without rendering or network."""

from pathlib import Path

import mujoco
import numpy as np
from fixture import bench

root = Path(__file__).resolve().parent
for scene in (
    "trossen_vx300s/scene.xml",
    "unitree_g1/scene.xml",
    "unitree_g1/scene_with_hands.xml",
):
    model = mujoco.MjModel.from_xml_path(str(root / "vendor" / scene))
    data = mujoco.MjData(model)
    mujoco.mj_step(model, data)
    print(scene, model.njnt, model.nu, model.ncam)

for size in (31, 34, 40):
    for aligned in (False, True):
        model = mujoco.MjModel.from_xml_string(bench(size, aligned=aligned))
        data = mujoco.MjData(model)
        mujoco.mj_step(model, data, nstep=2000)
        bottom = data.body("peg").xpos[2] - 0.06
        expected = data.body("cup").xpos[2] + 0.005 if aligned else 0
        np.testing.assert_allclose(bottom, expected, atol=0.0005)
        print(size, aligned, round(bottom, 6))
