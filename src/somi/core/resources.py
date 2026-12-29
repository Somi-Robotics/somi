"""Read-only package resources and an independent writable model cache."""

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = PACKAGE_DIR / "templates" / "workspace"
PLUGINS_DIR = PACKAGE_DIR / "plugins"
_checkout = PACKAGE_DIR.parent.parent
_source = PACKAGE_DIR.parent.name == "src" and (_checkout / "pyproject.toml").is_file()
RESOURCE_ROOT = _checkout if _source else PACKAGE_DIR
VENDOR_DIR = (
    _checkout / "assets" / "menagerie"
    if _source
    else Path(os.environ.get("SOMI_HOME") or "~/.somi").expanduser().resolve()
    / "assets"
    / "menagerie"
)
