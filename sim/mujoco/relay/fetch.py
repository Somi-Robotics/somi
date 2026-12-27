"""Fetch pinned MuJoCo assets on demand, checking Git blob IDs before writing."""

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
LOCK = json.loads((ROOT / "menagerie.lock.json").read_text(encoding="utf-8"))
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


def selected_files(model: str) -> list[str]:
    prefixes = {"vx300s": "trossen_vx300s/", "g1": "unitree_g1/", "all": ""}
    files = [name for name in LOCK["files"] if name.startswith(prefixes[model])]
    if not files:
        raise ValueError(f"No pinned files found for {model}")
    return files


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", choices=("vx300s", "g1", "all"), default="all")
    model = parser.parse_args().model
    try:
        from somi.core.assets.menagerie import fetch_assets

        files = fetch_assets(model)
    except ImportError:
        files = selected_files(model)
        with ThreadPoolExecutor(max_workers=6) as pool:
            list(pool.map(fetch, files))
    print(f"Verified {len(files)} assets")
