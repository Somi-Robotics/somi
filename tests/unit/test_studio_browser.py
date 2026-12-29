"""Check launch routing without opening a real browser."""

import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from somi.plugins.interfaces.studio import browser


@pytest.mark.parametrize("wsl", [True, False])
def test_linux_browser(monkeypatch, capsys, wsl):
    monkeypatch.setattr(browser.sys, "platform", "linux")
    monkeypatch.delenv("BROWSER", raising=False)
    monkeypatch.delenv("WSL_DISTRO_NAME", raising=False)
    monkeypatch.setattr(
        browser.platform, "release", lambda: "microsoft-standard-WSL2" if wsl else "linux"
    )
    monkeypatch.setattr(browser.shutil, "which", lambda name: None if name == "wslview" else name)
    run = Mock(return_value=SimpleNamespace(returncode=0 if wsl else 3))
    monkeypatch.setattr(browser.subprocess, "run", run)
    url = "http://127.0.0.1:8765/#example"
    browser.open_browser(url)
    expected = ["rundll32.exe", "url.dll,FileProtocolHandler"] if wsl else ["xdg-open"]
    assert run.call_args.args[0] == [*expected, url]
    assert run.call_args.kwargs["stderr"] == subprocess.DEVNULL
    out = capsys.readouterr().out
    assert len(out.splitlines()) == (0 if wsl else 1)
    assert url not in out
