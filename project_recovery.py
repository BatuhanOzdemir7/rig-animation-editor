"""Crash-recovery snapshots for Cutout Studio workspaces."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from i18n import tr
from paths import app_data_dir


class RecoveryStore:
    """Persist and inspect a single atomic recovery snapshot."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or app_data_dir() / ".autosave.json"

    def write(self, payload: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temporary.replace(self.path)

    def load(self) -> dict[str, Any]:
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError(tr("errors.recovery_format"))
        return payload

    def is_newer_than(self, saved_paths: Iterable[str | Path]) -> bool:
        try:
            snapshot_time = self.path.stat().st_mtime
        except OSError:
            return False
        saved_times = []
        for raw_path in saved_paths:
            if not raw_path:
                continue
            try:
                path = Path(raw_path)
                if path.is_file():
                    saved_times.append(path.stat().st_mtime)
            except OSError:
                continue
        return not saved_times or snapshot_time > max(saved_times)

    def remove(self) -> None:
        self.path.unlink(missing_ok=True)
