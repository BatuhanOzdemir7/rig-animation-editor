"""JSON-backed localization with dynamic locale discovery and safe fallbacks."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from PyQt6.QtCore import QSettings
from PyQt6.QtCore import QObject

from paths import app_data_dir, resource_path


class LocalizationManager:
    """Load locale dictionaries and resolve dotted translation keys."""

    def __init__(self, locale_dir: Path | None = None) -> None:
        self.locale_dir = locale_dir or resource_path("locales")
        self.locale_dirs = tuple(dict.fromkeys((
            self.locale_dir,
            Path.cwd() / "locales",
            Path(sys.executable).resolve().parent / "locales",
            app_data_dir() / "locales",
        )))
        self.catalogs: dict[str, dict[str, Any]] = {}
        self.locale_names: dict[str, str] = {}
        self.settings = QSettings("CutoutStudio", "CutoutStudio")
        self.active_code = "en"
        self.discover()
        saved = str(self.settings.value("language", "tr"))
        self.set_language(saved, persist=False)

    def discover(self) -> dict[str, str]:
        catalogs: dict[str, dict[str, Any]] = {}
        names: dict[str, str] = {}
        candidates = []
        for directory in self.locale_dirs:
            try:
                candidates.extend(sorted(directory.glob("*.json")))
            except OSError:
                continue
        for path in candidates:
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                metadata = payload.get("_meta", {})
                code = str(metadata.get("code", path.stem)).strip().lower()
                name = str(metadata.get("name", code)).strip() or code
                if code and isinstance(payload, dict) and code not in catalogs:
                    catalogs[code] = payload
                    names[code] = name
            except (OSError, UnicodeError, json.JSONDecodeError, AttributeError, TypeError):
                continue
        self.catalogs = catalogs
        self.locale_names = names
        return dict(names)

    def set_language(self, code: str, persist: bool = True) -> bool:
        self.discover()
        normalized = str(code).strip().lower()
        if normalized not in self.catalogs:
            return False
        self.active_code = normalized
        if persist:
            self.settings.setValue("language", normalized)
        return True

    @staticmethod
    def _lookup(catalog: dict[str, Any], key: str) -> Any:
        value: Any = catalog
        for component in key.split("."):
            if not isinstance(value, dict) or component not in value:
                return None
            value = value[component]
        return value

    def translate(self, key: str, **kwargs: Any) -> str:
        candidates = (self.active_code, "en", "tr")
        value = None
        for code in candidates:
            catalog = self.catalogs.get(code, {})
            value = self._lookup(catalog, key)
            if isinstance(value, str):
                break
            value = None
        if value is None:
            value = key
        try:
            return value.format_map(_SafeFormat(kwargs))
        except (ValueError, TypeError):
            return value

    def find_exact_key(self, text: str, code: str) -> str | None:
        catalog = self.catalogs.get(code, {})
        matches: list[str] = []

        def walk(value: Any, prefix: str = "") -> None:
            if not isinstance(value, dict):
                return
            for name, child in value.items():
                if name == "_meta":
                    continue
                key = f"{prefix}.{name}" if prefix else name
                if isinstance(child, str) and child == text:
                    matches.append(key)
                elif isinstance(child, dict):
                    walk(child, key)

        walk(catalog)
        return matches[0] if matches else None


class _SafeFormat(dict[str, Any]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


_manager = LocalizationManager()


def tr(key: str, **kwargs: Any) -> str:
    """Return the active translation, using English and Turkish fallbacks."""
    return _manager.translate(key, **kwargs)


def available_locales() -> dict[str, str]:
    return _manager.discover()


def set_language(code: str, persist: bool = True) -> bool:
    return _manager.set_language(code, persist)


def current_language() -> str:
    return _manager.active_code


def retranslate_widget_tree(root: QObject, previous_code: str) -> None:
    """Refresh static widget labels that came from the previous locale."""
    for widget in root.findChildren(QObject):
        for getter_name, setter_name in (
            ("text", "setText"), ("title", "setTitle"), ("windowTitle", "setWindowTitle"),
            ("placeholderText", "setPlaceholderText"), ("toolTip", "setToolTip"),
            ("statusTip", "setStatusTip"), ("accessibleName", "setAccessibleName"),
            ("whatsThis", "setWhatsThis"),
        ):
            getter = getattr(widget, getter_name, None)
            setter = getattr(widget, setter_name, None)
            if not callable(getter) or not callable(setter):
                continue
            try:
                old_text = getter()
            except (RuntimeError, TypeError):
                continue
            if not isinstance(old_text, str) or not old_text:
                continue
            key = _manager.find_exact_key(old_text, previous_code)
            if key:
                try:
                    setter(tr(key))
                except (RuntimeError, TypeError):
                    pass
        item_count = getattr(widget, "count", None)
        item_text = getattr(widget, "itemText", None)
        set_item_text = getattr(widget, "setItemText", None)
        if callable(item_count) and callable(item_text) and callable(set_item_text):
            try:
                count = item_count()
            except RuntimeError:
                continue
            for index in range(count):
                try:
                    old_text = item_text(index)
                    key = _manager.find_exact_key(old_text, previous_code)
                    if key:
                        set_item_text(index, tr(key))
                except (RuntimeError, TypeError):
                    continue
