import json

import pytest

from somi.plugins.demos.history_speed import run


def test_tracking_pairs_use_only_prior_real_feedback(tmp_path):
    assert run(output=tmp_path, fixed=True) == 0
    report = json.loads(next(tmp_path.glob("*/report.json")).read_text())
    assert len(report["rows"]) == report["planned"] == 4
    assert len(report["warmup"]) == 12
    for row in report["rows"]:
        case = row["case"]
        prior = [w["adaptive"] for w in report["warmup"] if w["case"] == case]
        assert all(w["speed"] == 0.3 for w in prior)
        adaptive = row["adaptive"]
        assert set(adaptive["history"]) == {w["run_id"] for w in prior}
        ref = row["normal" if case == "clean" else "slow"]
        assert adaptive["speed"] == ref["speed"]
        assert adaptive["error_mm"] == pytest.approx(ref["error_mm"])
        assert adaptive["success"] == (case in {"clean", "weak"})
        if case == "weak":
            assert not row["normal"]["success"]
            assert row["normal"]["after_300ms_mm"] < 16
            assert adaptive["sim_s"] > row["normal"]["sim_s"]
