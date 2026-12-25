"""Reject local-only entries in the public Git index, including links and gitlinks."""

import os
import subprocess
import sys


def main() -> int:
    paths = subprocess.check_output(["git", "ls-files", "-z"]).split(b"\0")
    private = ("internal", "docs/plan", "log", "somi_space", "outputs")
    for raw in paths:
        path = os.fsdecode(raw).casefold()
        name = path.rsplit("/", 1)[-1]
        if any(path == root or path.startswith(root + "/") for root in private) or (
            name == ".env" or (name.startswith(".env.") and name != ".env.example")
        ):
            print("Local-only entry in public Git index:", repr(path), file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
