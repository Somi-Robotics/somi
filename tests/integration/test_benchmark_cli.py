import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from somi.cli.commands.benchmark import read_report
from somi.cli.main import app
from somi.core.errors import ConfigError

runner = CliRunner()


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setenv("SOMI_HOME", str(tmp_path))
    return tmp_path


def test_metadata_and_opt_in(root, monkeypatch):
    from somi.core.extensions.catalog import RegisteredDemo

    calls = []

    def capture(reg, **kwargs):
        calls.append((reg.id, kwargs))
        return 0

    monkeypatch.setattr(RegisteredDemo, "benchmark", capture)
    result = runner.invoke(app, ["benchmark", "list"])
    assert result.exit_code == 0
    for name in ("manipulation", "handover", "embodiment", "local_handover"):
        assert name in result.output
    for args in [
        ["compare", "experience"],
        ["run", "embodiment", "--llm"],
        ["run", "unknown"],
        ["run", "manipulation", "--model", "flash"],
        ["run", "handover", "--compare"],
    ]:
        assert runner.invoke(app, ["benchmark", *args]).exit_code == 2
    assert not calls
    for cmd in [["benchmark", "run", "handover"], ["demo", "test", "dual_handover"]]:
        assert runner.invoke(app, [*cmd, "--seed", "123"]).exit_code == 0
    assert calls[0] == calls[1] and not calls[0][1]["llm"]
    assert (
        runner.invoke(
            app, ["benchmark", "compare", "experience", "--model", "flash", "--runs", "2"]
        ).exit_code
        == 0
    )
    assert calls[-1][1]["compare"] and calls[-1][1]["llm"] and calls[-1][1]["runs"] == 2


def test_manipulation_and_latest(root):
    assert runner.invoke(app, ["benchmark", "report"]).exit_code == 2
    for _ in range(2):
        result = runner.invoke(
            app, ["benchmark", "run", "manipulation", "--runs", "2", "--seed", "12"]
        )
        assert result.exit_code == 0, result.output
    files = list(root.rglob("report.json"))
    assert len(files) == 2
    reports = [json.loads(f.read_text()) for f in files]
    assert [r["offset_m"] for r in reports[0]["rows"]] == [
        r["offset_m"] for r in reports[1]["rows"]
    ]
    assert reports[0]["rows"][0]["offset_m"] != reports[0]["rows"][1]["offset_m"]
    result = runner.invoke(app, ["benchmark", "report", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["status"] == "PASS" and data["attempted"] == data["planned"] == 2


def test_report_states(root: Path):
    path = root / "report.json"

    def status(**kwargs):
        path.write_text(json.dumps(dict(protocol="test/v1", **kwargs)))
        return read_report(path)["status"]

    assert status(planned=2, rows=[dict(passed=True)]) == "INCOMPLETE"
    assert (
        status(runs=1, compare=True, trials=[dict(passed=True)], pending=dict(seed=1))
        == "INCOMPLETE"
    )
    assert status(rows=[{}], summary=dict(passed=True, planned=1)) == "PASS"
    assert status(planned=1, rows=[dict(passed=False)]) == "FAIL"
    assert status(runs=1, trials=[dict(status="unverified", passed=False)]) == "UNVERIFIED"
    with pytest.raises(ConfigError):
        status(planned=-1, rows=[])


def test_external_benchmark_and_alias_conflict(root, monkeypatch):
    import yaml

    from somi.sdk import scaffold_plugin

    path = scaffold_plugin(root / "source", "local_arm")
    manifest = path / "plugin.yaml"
    spec = yaml.safe_load(manifest.read_text(encoding="utf-8"))
    demo = spec["demos"][0]
    demo.update(benchmark_aliases=["local_check"], benchmark_entrypoint="score.py:run")
    manifest.write_text(yaml.safe_dump(spec), encoding="utf-8")
    monkeypatch.setenv("SOMI_PLUGIN_PATH", str(path.parent))
    (path / "score.py").write_text(
        'def run(**kwargs):\n    print("scored", kwargs["runs"])\n    return 0\n'
    )
    result = runner.invoke(app, ["benchmark", "list"])
    assert "local_check" in result.output and "scored" not in result.output
    result = runner.invoke(app, ["benchmark", "run", "local_check", "--runs", "3"])
    assert result.exit_code == 0 and "scored 3" in result.output
    demo["benchmark_aliases"] = ["handover"]
    manifest.write_text(yaml.safe_dump(spec), encoding="utf-8")
    result = runner.invoke(app, ["benchmark", "list"])
    assert result.exit_code == 2 and "Duplicate benchmark" in result.output


def test_no_motion_cannot_pass():
    from contextlib import closing

    from somi.plugins.demos.manipulation import measure
    from somi.plugins.drivers.mujoco_tabletop.driver import MuJoCoTabletopBackend

    with closing(MuJoCoTabletopBackend()) as backend:
        result = measure(backend)
        assert result["passed"] is False and not result["supported"]


def test_report_hypotheses_are_read_only(root):
    item = {"reason": "claim", "status": "hypothesis", "lesson": "Check support."}
    path = root / "report.json"
    path.write_text(
        json.dumps(
            dict(
                protocol="generalization/v1",
                planned=1,
                rows=[dict(passed=False)],
                review_candidates=[item],
            )
        )
    )
    before = path.read_bytes()
    cmd = ["benchmark", "report", str(path)]
    assert "Check support." in runner.invoke(app, cmd).output
    assert json.loads(runner.invoke(app, [*cmd, "--json"]).output)["review_candidates"] == [item]
    assert path.read_bytes() == before
    assert not list(root.rglob("*.md"))


def test_model_claim_kinds():
    from somi.plugins.demos.claims import classify_claim

    assert classify_claim('{"goal":true}') == (True, "explicit")
    assert classify_claim('{"goal":false}') == (False, "explicit")
    assert classify_claim('{"goal":null}') == (None, "uncertain")
    assert classify_claim(" ") == (None, "empty")
    for raw in ('{"goal":0}', '{"goal":true,"goal":true}', "success", '{"goal":null,"other":1}'):
        assert classify_claim(raw) == (None, "invalid")
