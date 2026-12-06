"""Persistent character library stored in characters/<character>/rig.json."""
from __future__ import annotations

from i18n import tr

import json
import shutil
from pathlib import Path

from models import CharacterDefinition, SLOT_PARENTS, slugify_ascii


def safe_name(value: str, fallback: str = "karakter") -> str:
    return slugify_ascii(value, fallback)[:64] or fallback


class CharacterLibrary:
    def __init__(self, project_root: str | Path):
        self.root = Path(project_root).expanduser().resolve()
        self.characters_dir = self.root / "characters"

    def set_root(self, project_root: str | Path, copy_existing: bool = True) -> None:
        new_root = Path(project_root).expanduser().resolve()
        if new_root == self.root:
            self.characters_dir.mkdir(parents=True, exist_ok=True)
            return
        destination = new_root / "characters"
        if copy_existing and self.characters_dir.exists():
            destination.mkdir(parents=True, exist_ok=True)
            for child in self.characters_dir.iterdir():
                target = destination / child.name
                if child.is_dir() and not target.exists():
                    shutil.copytree(child, target)
                elif child.is_file() and not target.exists():
                    shutil.copy2(child, target)
        self.root = new_root
        self.characters_dir = destination

    def save(self, character: CharacterDefinition) -> Path:
        self.characters_dir.mkdir(parents=True, exist_ok=True)
        folder_name = character.folder or safe_name(character.name)
        if not character.folder:
            base_name = folder_name
            suffix = 2
            while (self.characters_dir / folder_name).exists():
                folder_name = f"{base_name}_{suffix}"
                suffix += 1
        folder = self.characters_dir / folder_name
        # Keep folder names inside the library even if a project file was edited by hand.
        if folder.resolve().parent != self.characters_dir.resolve():
            raise ValueError(tr("ui.library.3c114232d788"))
        folder.mkdir(parents=True, exist_ok=True)
        assets_root = folder / "assets"
        paths: dict[str, dict[str, str]] = {}
        for slot, part in character.parts.items():
            paths[slot] = {}
            for index, variant in enumerate(part.variants):
                source = Path(variant.path).expanduser()
                if not source.is_file():
                    raise FileNotFoundError(tr("errors.image_missing", path=source))
                extension = source.suffix.lower() if source.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"} else ".png"
                variant_name = safe_name(variant.name, f"varyasyon_{index + 1}")
                relative = Path("assets") / slot / f"{variant_name}{extension}"
                target = folder / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                if source.resolve() != target.resolve():
                    shutil.copy2(source, target)
                paths[slot][variant.name] = relative.as_posix()
                # Future saves use the library copy as the source of truth.
                variant.path = str(target)
        character.folder = folder_name
        character.ensure_slots()
        payload = character.to_dict(paths)
        temp = folder / "rig.json.tmp"
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(folder / "rig.json")
        return folder / "rig.json"

    def load_all(self) -> tuple[list[CharacterDefinition], list[str]]:
        result: list[CharacterDefinition] = []
        errors: list[str] = []
        if not self.characters_dir.exists():
            return result, errors
        for rig_file in sorted(self.characters_dir.glob("*/rig.json")):
            try:
                payload = json.loads(rig_file.read_text(encoding="utf-8"))
                character = CharacterDefinition.from_dict(payload, rig_file.parent)
                character.folder = rig_file.parent.name
                character.ensure_slots()
                result.append(character)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                errors.append(f"{rig_file.parent.name}: {exc}")
        return result, errors

    def find(self, folder_name: str) -> CharacterDefinition | None:
        path = (self.characters_dir / folder_name / "rig.json").resolve()
        if path.parent.parent != self.characters_dir.resolve() or not path.is_file():
            return None
        try:
            character = CharacterDefinition.from_dict(json.loads(path.read_text(encoding="utf-8")), path.parent)
            character.folder = path.parent.name
            character.ensure_slots()
            return character
        except (OSError, ValueError, TypeError, KeyError):
            return None

