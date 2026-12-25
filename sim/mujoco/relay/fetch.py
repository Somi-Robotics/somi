"""Fetch pinned MuJoCo assets on demand, checking Git blob IDs before writing."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
LOCK = json.loads((ROOT / "menagerie.lock.json").read_text())
BASE = "https://raw.githubusercontent.com/google-deepmind/mujoco_menagerie/"


def fetch(name: str) -> None:
    path = ROOT / "vendor" / name
    if path.exists():
        data = path.read_bytes()
    else:
        with urlopen(f"{BASE}{LOCK['commit']}/{name}", timeout=45) as response:
            data = response.read()
    header = f"blob {len(data)}\0".encode()
    if hashlib.sha1(header + data).hexdigest() != LOCK["files"][name]:
        raise ValueError(f"Unexpected contents: {name}")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


if __name__ == "__main__":
    with ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(fetch, LOCK["files"]))
    print(f"Verified {len(LOCK['files'])} assets")
