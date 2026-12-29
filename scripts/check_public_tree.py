"""Screen the staged public snapshot. Never print matched text or local terms."""

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

PRIVATE = ("internal", "docs/plan", "log", "somi_space", "outputs")
SENSITIVE = re.compile(
    rb"(?:sk-|gh[pousr]_|github_pat_)[a-zA-Z0-9_-]{20,}"
    rb"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    rb"|(?:/(?:home|Users)/|[A-Za-z]:[\\/]Users[\\/])[^/\\\s]+[/\\]"
    rb"|[\w.+-]+@(?!users\.noreply\.github\.com\b|example\.(?:org|net|com)\b)[\w.-]+\.[a-z]{2,}",
    re.I,
)


def check(path: str, mode: str, content: bytes, terms: tuple[str, ...]) -> str:
    key = path.casefold()
    name = key.rsplit("/", 1)[-1]
    if mode not in {"100644", "100755"}:
        return "unexpected file mode"
    if any(key == root or key.startswith(root + "/") for root in PRIVATE) or (
        name == ".env" or (name.startswith(".env.") and name != ".env.example")
    ):
        return "private path"
    if SENSITIVE.search(os.fsencode(path)) or SENSITIVE.search(content):
        return "review personal path, email or credential"
    if terms:
        text = content.decode("utf-8", errors="ignore").casefold()
        if any(t in key or t in text for t in terms):
            return "local exclusion"
    return ""


def check_range(revisions: str, terms: tuple[str, ...]) -> int:
    """Check even transient blobs deleted before the final commit."""
    if (
        not re.fullmatch(
            r"[A-Za-z0-9_][A-Za-z0-9_./~^-]*\.\.[A-Za-z0-9_][A-Za-z0-9_./~^-]*", revisions
        )
        or "..." in revisions
    ):
        raise SystemExit("Expected BASE..HEAD")
    commits = subprocess.check_output(
        ["git", "rev-list", "--end-of-options", revisions]
    ).splitlines()
    seen = set()
    failed = False
    for raw in commits:
        commit = raw.decode("ascii")
        message = subprocess.check_output(["git", "show", "-s", "--format=%B", commit])
        if check("message", "100644", message, terms):
            print(f"Review commit message {commit[:12]}", file=sys.stderr)
            failed = True
        for row in subprocess.check_output(["git", "ls-tree", "-rz", commit]).split(b"\0"):
            if not row or row in seen:
                continue
            seen.add(row)
            info, path = row.split(b"\t", 1)
            mode, kind, oid = info.decode().split()
            data = (
                subprocess.check_output(["git", "cat-file", "blob", oid]) if kind == "blob" else b""
            )
            reason = check(os.fsdecode(path), mode, data, terms)
            if reason:
                print(f"Review {commit[:12]} object {oid[:12]} ({reason})", file=sys.stderr)
                failed = True
    return int(failed)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--range", metavar="BASE..HEAD")
    args = parser.parse_args()
    git_dir = Path(
        subprocess.check_output(["git", "rev-parse", "--git-common-dir"], text=True).strip()
    )
    policy = git_dir / "privacy" / "terms"
    terms = (
        tuple(
            line.strip().casefold()
            for line in policy.read_text(encoding="utf8").splitlines()
            if line.strip()
        )
        if policy.exists()
        else ()
    )
    if args.range:
        return check_range(args.range, terms)
    entries = subprocess.check_output(["git", "ls-files", "--stage", "-z"]).split(b"\0")
    failed = False
    for entry in entries:
        if not entry:
            continue
        info, raw = entry.split(b"\t", 1)
        mode, oid, stage = info.decode().split()
        path = os.fsdecode(raw)
        content = (
            subprocess.check_output(["git", "cat-file", "blob", oid])
            if mode.startswith("100")
            else b""
        )
        reason = check(path, mode, content, terms) if stage == "0" else "unmerged entry"
        if reason:
            print(f"Public index blocked ({reason}): {path!r}", file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
