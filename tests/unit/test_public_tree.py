"""The release gate must scan staged bytes even when the working tree is clean."""

import subprocess
import sys
from pathlib import Path


def test_public_index_policy(tmp_path):
    script = Path(__file__).resolve().parents[2] / "scripts/check_public_tree.py"

    def git(*args):
        subprocess.run(["git", *args], cwd=tmp_path, check=True)

    def scan():
        return subprocess.run([sys.executable, str(script)], cwd=tmp_path, capture_output=True)

    git("init", "-q")
    policy = tmp_path / ".git" / "privacy"
    policy.mkdir()
    (policy / "terms").write_text("example-private-term", encoding="utf8")
    doc = tmp_path / "notes.md"
    for content in (
        "Example-Private-Term",
        "sk-" + "x" * 24,
        "/home" + "/tester/p",
        "x@" + "mail.invalid",
    ):
        doc.write_text(content, encoding="utf8")
        git("add", "notes.md")
        doc.write_text("ok", encoding="utf8")
        result = scan()
        assert result.returncode == 1 and b"notes.md" in result.stderr
        assert content.encode() not in result.stderr
    git("add", "notes.md")
    assert scan().returncode == 0
