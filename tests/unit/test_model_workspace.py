"""Offline model selection and bilingual workspace regressions."""

import asyncio
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from textual.widgets import Input, OptionList, Static
from typer.testing import CliRunner

from somi import i18n
from somi.cli.main import app
from somi.contracts.brain import BrainConfig
from somi.core.extensions.catalog import RegisteredDemo
from somi.core.runtime.assembly import SomiRuntime
from somi.core.runtime.session import SomiSession
from somi.core.workspace.models import effective_model
from somi.plugins.interfaces.tui.app import SomiTUI

runner = CliRunner()


@pytest.fixture(autouse=True)
def preferences(tmp_path, monkeypatch):
    old = i18n.get_lang()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SOMI_HOME", str(tmp_path / "home"))
    for key in ("SOMI_LANG", "SOMI_LLM_MODEL", "SOMI_LLM_API_KEY", "SOMI_LLM_BASE_URL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("SOMI_ENV_FILE", str(tmp_path / ".env"))
    Path(".env").write_text(
        "SOMI_LLM_API_KEY=offline-key\nSOMI_LLM_MODEL=file-model\n", encoding="utf-8"
    )
    yield
    i18n.set_lang(old)


def test_model_precedence_and_demo(monkeypatch):
    assert effective_model() == "file-model"
    assert runner.invoke(app, ["model", "alias", "short", "provider/model-v1"]).exit_code == 0
    assert runner.invoke(app, ["model", "use", "short"]).exit_code == 0
    assert effective_model() == "provider/model-v1"
    assert "offline-key" not in Path("home/models.json").read_text(encoding="utf-8")
    monkeypatch.setenv("SOMI_LLM_MODEL", "env-model")
    assert effective_model() == "env-model"
    seen = []

    def fake(self, **kwargs):
        seen.append(BrainConfig.from_env(Path(".env")).model)
        return 0

    monkeypatch.setattr(RegisteredDemo, "run", fake)
    assert (
        runner.invoke(app, ["demo", "run", "dual_handover", "--llm", "-m", "flash"]).exit_code == 0
    )
    assert seen == ["deepseek-flash"] and effective_model() == "env-model"
    assert runner.invoke(app, ["demo", "run", "dual_handover", "-m", "pro"]).exit_code == 2
    assert len(seen) == 1
    monkeypatch.delenv("SOMI_LLM_MODEL")
    assert runner.invoke(app, ["model", "use", "--reset"]).exit_code == 0
    assert effective_model() == "file-model"
    assert "本地模型别名" in runner.invoke(app, ["--lang", "zh-CN", "model", "list"]).stdout
    assert "机器人交互工作台" in runner.invoke(app, ["--lang", "zh-CN", "tui", "--help"]).stdout


def test_model_probe_redacts_provider_errors(monkeypatch):
    client = MagicMock()
    client.return_value.__enter__.return_value.chat.completions.create.side_effect = ValueError(
        "offline-key"
    )
    monkeypatch.setattr("openai.OpenAI", client)
    result = runner.invoke(app, ["model", "test", "flash"])
    assert result.exit_code == 1 and "offline-key" not in result.output
    assert "ValueError" in result.output


def test_tui_model_flag_and_language(monkeypatch):
    seen = []

    def capture(ui):
        seen.append((ui._model_name, i18n.get_lang()))

    monkeypatch.setattr(SomiTUI, "run", capture)
    r = runner.invoke(app, ["tui", "--body", "cartesian", "--lang", "zh-CN", "--model", "pro"])
    assert r.exit_code == 0, r.exception
    assert seen == [("deepseek-v4-pro", "zh-CN")]


def test_bilingual_interactions_preserve_state(tmp_path):
    i18n.set_lang("en")
    rt = SomiRuntime.build(space_dir=tmp_path / "vault", body="cartesian", dotenv_path=Path(".env"))
    ui = SomiTUI.from_session(SomiSession.single(rt), model_name="file-model")

    async def exercise():
        async with ui.run_test(size=(110, 26)) as pilot:
            inp = ui.query_one(Input)
            await pilot.press("f2", "f6")
            assert rt.arbiter.human_active
            assert "人工接管" in ui._status_text() and "输入" in inp.placeholder
            await pilot.press("f3")
            await pilot.press("/", "t", "a", "tab")
            assert not rt.arbiter.human_active and inp.value == "/takeover"
            inp.value = "/model"
            await pilot.pause()
            await pilot.press("enter")
            assert "当前生效模型" in ui._session_lines[-1]
            inp.value = "/model f"
            await pilot.pause()
            assert ui.query_one(OptionList).display
            await pilot.press("tab")
            assert inp.value == "/model flash" and ui._model_name == "file-model"
            await pilot.press("enter")
            assert ui._model_name == "deepseek-flash"
            ui._busy = True
            ui._execute_command("/model pro")
            ui._busy = False
            assert ui._model_name == "deepseek-flash"
            ui._execute_command("/lang en")
            assert "Enter" in inp.placeholder and "当前生效模型" in "\n".join(ui._session_lines)
            await pilot.resize_terminal(74, 20)
            await pilot.pause()
            assert not ui.query_one("#sidebar").display
            await pilot.press("f8", "f1")
            assert ui.query_one("#sidebar").display and "/lang" in ui._session_lines[-1]
            ui._execute_command("/clear")
            await pilot.pause()
            assert ui.query_one("#welcome", Static).display and not ui._session_lines

    asyncio.run(exercise())
