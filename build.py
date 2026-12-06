"""Build a standalone desktop application with PyInstaller."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent


def build() -> int:
    locale_data = f"{ROOT / 'locales'}{os.pathsep}locales"
    command = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--windowed", "--onefile",
        "--name", "CutoutStudio",
        "--add-data", locale_data,
        "--collect-all", "imageio_ffmpeg",
        str(ROOT / "main.py"),
    ]
    try:
        return subprocess.run(command, cwd=ROOT, check=False).returncode
    except OSError as exc:
        print(f"Could not start PyInstaller: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(build())
