"""Read-only built-ins and a writable asset store for installed wheels."""

import os
from pathlib import Path

TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "templates" / "workspace"
_BUNDLED = Path(__file__).resolve().parents[1] / "_resources"
RESOURCE_ROOT = _BUNDLED if _BUNDLED.is_dir() else Path(__file__).resolve().parents[3]
RELAY_DIR = RESOURCE_ROOT / "sim" / "mujoco" / "relay"
VENDOR_DIR = (
    Path(os.environ.get("SOMI_HOME") or "~/.somi").expanduser().resolve() / "assets" / "menagerie"
    if _BUNDLED.is_dir()
    else RELAY_DIR / "vendor"
)
