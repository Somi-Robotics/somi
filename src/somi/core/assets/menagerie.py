"""Manage pinned Google DeepMind MuJoCo Menagerie assets."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.request import urlopen

from somi.core.errors import ConfigError
from somi.core.resources import VENDOR_DIR

LOCK_FILE = Path(__file__).with_name("menagerie.lock.json")
MENAGERIE_RAW_BASE = "https://raw.githubusercontent.com/google-deepmind/mujoco_menagerie/"

_MODEL_META: dict[str, dict[str, str]] = {
    "vx300s": {
        "title": "Trossen ViperX 300S (6-DOF arm + parallel gripper)",
        "prefix": "trossen_vx300s/",
        "license": "BSD-3-Clause",
        "smoke_xml": "trossen_vx300s/vx300s.xml",
    },
    "g1": {
        "title": "Unitree G1 with Hands (humanoid upper body + dexterous hands)",
        "prefix": "unitree_g1/",
        "license": "BSD-3-Clause",
        "smoke_xml": "unitree_g1/g1_with_hands.xml",
    },
}


@dataclass(frozen=True)
class AssetStatus:
    id: str
    title: str
    license: str
    file_count: int
    present_count: int
    verified_local: bool

    @property
    def ready(self) -> bool:
        return self.present_count == self.file_count and self.file_count > 0


def _load_lock() -> dict[str, Any]:
    if not LOCK_FILE.is_file():
        raise ConfigError(f"Asset lock file missing: {LOCK_FILE}", path=str(LOCK_FILE))
    data: dict[str, Any] = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
    return data


def _select_files(model: str, lock: dict[str, Any]) -> list[str]:
    if model == "all":
        files = list(lock.get("files", {}).keys())
    elif model in _MODEL_META:
        prefix = _MODEL_META[model]["prefix"]
        files = [name for name in lock.get("files", {}) if name.startswith(prefix)]
    else:
        known = ", ".join((*_MODEL_META, "all"))
        raise ConfigError(f"Unknown asset model: {model!r} (expected: {known})", model=model)
    if not files:
        raise ConfigError(f"No pinned files found for asset {model!r}", model=model)
    return files


def asset_files(model: str) -> tuple[str, ...]:
    """Pinned paths relative to the model cache, without any network access."""
    if model not in _MODEL_META:
        raise ConfigError(f"Unknown asset model: {model!r}")
    return tuple(_select_files(model, _load_lock()))


def _git_blob_sha1(data: bytes) -> str:
    header = f"blob {len(data)}\0".encode()
    return hashlib.sha1(header + data).hexdigest()


def list_asset_ids() -> list[str]:
    return [*_MODEL_META.keys(), "all"]


def list_assets() -> list[AssetStatus]:
    """Summarize pinned Menagerie asset groups and local presence."""
    lock = _load_lock()
    all_files = lock.get("files", {})
    statuses: list[AssetStatus] = []
    for asset_id, meta in _MODEL_META.items():
        prefix = meta["prefix"]
        files = [name for name in all_files if name.startswith(prefix)]
        present = sum(1 for name in files if (VENDOR_DIR / name).is_file())
        statuses.append(
            AssetStatus(
                id=asset_id,
                title=meta["title"],
                license=meta["license"],
                file_count=len(files),
                present_count=present,
                verified_local=(present == len(files) and len(files) > 0),
            )
        )
    return statuses


def is_asset_ready(model: str) -> bool:
    """Fast non-network check whether all pinned files for ``model`` exist locally."""
    if model not in _MODEL_META and model != "all":
        return False
    lock = _load_lock()
    try:
        files = _select_files(model, lock)
    except ConfigError:
        return False
    return all((VENDOR_DIR / name).is_file() for name in files)


def _fetch_one(name: str, expected_sha1: str, commit: str) -> None:
    path = VENDOR_DIR / name
    if path.exists():
        data = path.read_bytes()
    else:
        with urlopen(f"{MENAGERIE_RAW_BASE}{commit}/{name}", timeout=45) as response:
            data = response.read()
    if _git_blob_sha1(data) != expected_sha1:
        raise ConfigError(f"Asset hash mismatch: {name}", asset=name)
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def fetch_assets(model: str = "all", *, max_workers: int = 6) -> list[str]:
    """Download missing pinned files for ``model`` and verify Git blob SHA-1."""
    lock = _load_lock()
    files = _select_files(model, lock)
    file_hashes = lock["files"]
    commit = str(lock["commit"])
    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = [pool.submit(_fetch_one, name, str(file_hashes[name]), commit) for name in files]
        for fut in futures:
            fut.result()
    return files


def verify_assets(
    model: str = "all", *, compile_model: Callable[[Path], None] | None = None
) -> dict[str, Any]:
    """Verify SHA-1 hashes of present pinned files and optionally compile in MuJoCo."""
    lock = _load_lock()
    files = _select_files(model, lock)
    file_hashes = lock["files"]
    missing: list[str] = []
    mismatched: list[str] = []
    for name in files:
        path = VENDOR_DIR / name
        if not path.is_file():
            missing.append(name)
            continue
        if _git_blob_sha1(path.read_bytes()) != str(file_hashes[name]):
            mismatched.append(name)

    compiled: dict[str, bool] = {}
    if compile_model is not None and not missing and not mismatched:
        targets = list(_MODEL_META.keys()) if model == "all" else [model]
        for target in targets:
            xml_path = VENDOR_DIR / _MODEL_META[target]["smoke_xml"]
            compile_model(xml_path)
            compiled[target] = True

    ok = not missing and not mismatched
    return {
        "model": model,
        "total": len(files),
        "missing": missing,
        "mismatched": mismatched,
        "compiled": compiled,
        "ok": ok,
    }
