"""Offline workspace discovery, persistence and isolation."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from somi.cli.main import app
from somi.core.workspace import paths as workspace
from somi.core.workspace.models import effective_model
from somi.core.workspace.paths import ensure_vault, scene_space

runner = CliRunner()


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ("SOMI_SPACE", "SOMI_ENV_FILE", "SOMI_LLM_API_KEY", "SOMI_LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SOMI_HOME", str(tmp_path / "home"))


def cli(*args):
    result = runner.invoke(app, list(args))
    assert result.exit_code == 0, (result.output, result.exception)
    return result.stdout.strip()


def test_checkout_from_any_directory(tmp_path, monkeypatch):
    monkeypatch.delenv("SOMI_HOME")
    monkeypatch.setenv("HOME", str(tmp_path))
    repo = tmp_path / "somi"
    ensure_vault(repo / "somi_space")
    (repo / "pyproject.toml").touch()
    (repo / ".env").write_text(
        "SOMI_LLM_API_KEY=test-secret\nSOMI_LLM_MODEL=fixture", encoding="utf-8"
    )
    monkeypatch.setattr(workspace, "RESOURCE_ROOT", repo)
    (tmp_path / ".env").write_text("SOMI_LLM_MODEL=unrelated", encoding="utf-8")
    for cwd in (tmp_path, repo, repo / "somi_space"):
        monkeypatch.chdir(cwd)
        assert cli("space", "path") == str(repo / "somi_space")
        info = cli("space", "info")
        assert str(repo / ".env") in info and "test-secret" not in info
        assert effective_model() == "fixture"
    assert not (tmp_path / "somi_space").exists()
    assert not (tmp_path / ".somi").exists()


def test_named_space(tmp_path, monkeypatch):
    home = tmp_path / "home"
    default = home / "spaces/default"
    assert cli("space", "path") == str(default)
    assert "default" in cli("space", "list")
    assert not home.exists()
    cli("init")
    assert workspace.is_vault(default)
    path = Path(cli("space", "create", "research"))
    assert workspace.is_vault(path)
    assert cli("space", "path") == str(default)
    assert cli("space", "use", "research") == str(path)
    assert "research" in cli("space", "list")
    assert cli("space", "path") == str(path)
    monkeypatch.setenv("SOMI_SPACE", str(tmp_path / "alternate"))
    assert workspace.resolve_space(Path("manual")) == tmp_path / "manual"
    assert cli("space", "path") == str(tmp_path / "alternate")
    monkeypatch.delenv("SOMI_SPACE")
    assert cli("space", "use", "--reset") == str(default)
    for args in (["create", "../bad"], ["create", "research"], ["use", "missing"]):
        assert runner.invoke(app, ["space", *args]).exit_code == 2
    (home / "config.yaml").write_text("active_space: [", encoding="utf-8")
    assert runner.invoke(app, ["space", "path"]).exit_code == 2


def test_scene_first_and_env_override(tmp_path, monkeypatch):
    path = scene_space("dual_handover")
    assert workspace.is_vault(path.parent.parent)
    assert not (tmp_path / "somi_space").exists()
    (tmp_path / "home/.env").write_text("SOMI_LLM_MODEL=global", encoding="utf-8")
    assert effective_model() == "global"
    env = tmp_path / "custom"
    env.write_text("SOMI_LLM_MODEL=custom", encoding="utf-8")
    monkeypatch.setenv("SOMI_ENV_FILE", str(env))
    assert effective_model() == "custom"
