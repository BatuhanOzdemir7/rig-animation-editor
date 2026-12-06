"""Runtime resource and writable data paths."""
from __future__ import annotations

import os
import sys
from pathlib import Path


def resource_path(relative_path: str | os.PathLike[str]) -> Path:
    """Resolve a bundled read-only resource in source and frozen builds."""
    bundle_root = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return (bundle_root / relative_path).resolve()


def app_data_dir() -> Path:
    """Return the per-user writable application data directory."""
    if sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    directory = root / "CutoutStudio"
    directory.mkdir(parents=True, exist_ok=True)
    return directory
