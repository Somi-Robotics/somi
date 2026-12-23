from __future__ import annotations

import json
from importlib import resources

from typer.testing import CliRunner

from somi import __version__, i18n
from somi.cli.main import app

runner = CliRunner()


def _keys(lang: str) -> set[str]:
    path = resources.files("somi.i18n").joinpath("locales").joinpath(f"{lang}.json")
    return set(json.loads(path.read_text(encoding="utf-8")))


def test_locales_have_same_keys() -> None:
    assert _keys("en") == _keys("zh-CN")


def test_translate_and_fallback() -> None:
    i18n.set_lang("zh-CN")
    assert i18n.t("cli.info.title") == "Somi 运行环境"
    assert i18n.t("missing.key") == "missing.key"


def test_cli_version() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert __version__ in result.stdout


def test_cli_lang_switch() -> None:
    result = runner.invoke(app, ["--lang", "zh-CN", "info"])
    assert result.exit_code == 0
    assert "Somi 运行环境" in result.stdout


def test_cli_rejects_bad_lang() -> None:
    result = runner.invoke(app, ["--lang", "fr", "version"])
    assert result.exit_code == 2
