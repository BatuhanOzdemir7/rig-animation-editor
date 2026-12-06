"""Serializable data models for Cutout Studio."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
import uuid
import re

from i18n import tr


def slugify_ascii(text: str, fallback: str = "item") -> str:
    """Convert a display name to a stable ASCII filename or folder slug."""
    translation = str.maketrans({
        "ç": "c", "Ç": "c", "ğ": "g", "Ğ": "g", "ı": "i", "I": "i",
        "İ": "i", "ö": "o", "Ö": "o", "ş": "s", "Ş": "s", "ü": "u", "Ü": "u",
    })
    normalized = str(text).translate(translation).casefold()
    slug = re.sub(r"[^a-z0-9]+", "_", normalized).strip("_")
    return slug or fallback


SLOT_PARENTS: dict[str, str | None] = {
    "govde": None,
    "kafa": "govde",
    "sol_goz": "kafa",
    "sag_goz": "kafa",
    "agiz": "kafa",
    "sol_kol": "govde",
    "sol_el": "sol_kol",
    "sag_kol": "govde",
    "sag_el": "sag_kol",
    "sol_bacak": "govde",
    "sol_ayak": "sol_bacak",
    "sag_bacak": "govde",
    "sag_ayak": "sag_bacak",
}

SLOT_LABELS: dict[str, str] = {
    "govde": "slots.govde", "kafa": "slots.kafa", "sol_goz": "slots.sol_goz",
    "sag_goz": "slots.sag_goz", "agiz": "slots.agiz", "sol_kol": "slots.sol_kol",
    "sol_el": "slots.sol_el", "sag_kol": "slots.sag_kol", "sag_el": "slots.sag_el",
    "sol_bacak": "slots.sol_bacak", "sol_ayak": "slots.sol_ayak",
    "sag_bacak": "slots.sag_bacak", "sag_ayak": "slots.sag_ayak",
}


def slot_label(slot: str) -> str:
    from i18n import tr
    if slot in SLOT_LABELS: return tr(SLOT_LABELS[slot])
    if slot.endswith("_ust"):
        parent = SLOT_LABELS.get(slot[:-4], slot[:-4])
        return tr("slots.split_upper", slot=tr(parent))
    if slot.endswith("_alt"):
        parent = SLOT_LABELS.get(slot[:-4], slot[:-4])
        return tr("slots.split_lower", slot=tr(parent))
    return slot.replace("_", " ").title()

# Normalized image coordinates make the joint stable across expression sprites
# with slightly different dimensions.
DEFAULT_PIVOTS: dict[str, tuple[float, float]] = {
    "govde": (.50, .55), "kafa": (.50, .88), "sol_goz": (.50, .50), "sag_goz": (.50, .50), "agiz": (.50, .15),
    "sol_kol": (.82, .12), "sol_el": (.78, .14), "sag_kol": (.18, .12), "sag_el": (.22, .14),
    "sol_bacak": (.72, .10), "sol_ayak": (.50, .20), "sag_bacak": (.28, .10), "sag_ayak": (.50, .20),
}

DEFAULT_Z: dict[str, int] = {
    "govde": 0, "kafa": 3, "sol_goz": 2, "sag_goz": 2, "agiz": 3,
    "sol_kol": -2, "sol_el": 2, "sag_kol": 2, "sag_el": 3,
    "sol_bacak": -1, "sol_ayak": -1, "sag_bacak": 1, "sag_ayak": 1,
}

SYMMETRIC_PAIRS: tuple[tuple[str, str], ...] = (
    ("sol_goz", "sag_goz"), ("sol_kol", "sag_kol"), ("sol_el", "sag_el"),
    ("sol_bacak", "sag_bacak"), ("sol_ayak", "sag_ayak"),
)
SYMMETRIC_SLOT: dict[str, str] = {side: other for left, right in SYMMETRIC_PAIRS for side, other in ((left, right), (right, left))}


def new_id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass
class ImageVariant:
    name: str
    path: str
    white_background: bool = False
    tolerance: int = 32
    flip_x: bool = False
    crop: tuple[float, float, float, float] | None = None

    def to_dict(self, asset_path: str | None = None) -> dict[str, Any]:
        return {"name": self.name, "path": asset_path if asset_path is not None else self.path,
                "white_background": self.white_background, "tolerance": self.tolerance,
                "flip_x": self.flip_x, "crop": list(self.crop) if self.crop else None}

    @classmethod
    def from_dict(cls, data: dict[str, Any], base: Path | None = None) -> "ImageVariant":
        raw = str(data.get("path", ""))
        p = Path(raw)
        if base is not None and raw and not p.is_absolute():
            p = base / p
        crop = data.get("crop")
        crop_value = tuple(float(x) for x in crop) if isinstance(crop, (list, tuple)) and len(crop) == 4 else None
        return cls(str(data.get("name") or Path(raw).stem or "normal"), str(p),
                   bool(data.get("white_background", False)), max(0, min(255, int(data.get("tolerance", 32)))),
                   bool(data.get("flip_x", False)), crop_value)


@dataclass
class PartDefinition:
    slot: str
    x: float = 0.0
    y: float = 0.0
    rotation: float = 0.0
    pivot_x: float = .5
    pivot_y: float = .5
    z_index: int = 0
    visible: bool = True
    variants: list[ImageVariant] = field(default_factory=list)
    active_variant: str = ""
    scale_x: float = 1.0
    scale_y: float = 1.0
    flip_x: bool = False

    def variant(self, name: str | None = None) -> ImageVariant | None:
        target = name if name is not None else self.active_variant
        for asset in self.variants:
            if asset.name == target:
                return asset
        return self.variants[0] if self.variants else None

    def to_dict(self, asset_paths: dict[str, str] | None = None) -> dict[str, Any]:
        asset_paths = asset_paths or {}
        return {"slot": self.slot, "x": self.x, "y": self.y, "rotation": self.rotation,
                "pivot": [self.pivot_x, self.pivot_y], "z_index": self.z_index,
                "visible": self.visible, "active_variant": self.active_variant,
                "scale_x": self.scale_x, "scale_y": self.scale_y, "flip_x": self.flip_x,
                "variants": [v.to_dict(asset_paths.get(v.name)) for v in self.variants]}

    @classmethod
    def from_dict(cls, slot: str, data: dict[str, Any], base: Path | None = None) -> "PartDefinition":
        pivot = data.get("pivot", DEFAULT_PIVOTS.get(slot, (.5, .5)))
        variants = [ImageVariant.from_dict(v, base) for v in data.get("variants", [])]
        active = str(data.get("active_variant", variants[0].name if variants else ""))
        return cls(slot=slot, x=float(data.get("x", 0)), y=float(data.get("y", 0)),
                   rotation=float(data.get("rotation", 0)), pivot_x=float(pivot[0]), pivot_y=float(pivot[1]),
                   z_index=int(data.get("z_index", DEFAULT_Z.get(slot, 0))),
                   visible=bool(data.get("visible", True)), variants=variants, active_variant=active,
                   scale_x=max(.05, float(data.get("scale_x", 1))), scale_y=max(.05, float(data.get("scale_y", 1))),
                   flip_x=bool(data.get("flip_x", False)))


@dataclass
class CharacterDefinition:
    name: str
    parts: dict[str, PartDefinition] = field(default_factory=dict)
    folder: str = ""
    hierarchy: dict[str, str | None] = field(default_factory=dict)
    # Serializable, named workshop presets. Transform values and expression
    # variant names are kept as plain data so rig.json remains versionable.
    pose_presets: dict[str, dict[str, dict[str, Any]]] = field(default_factory=dict)
    expression_sets: dict[str, dict[str, str]] = field(default_factory=dict)

    @classmethod
    def template(cls, name: str) -> "CharacterDefinition":
        parts = {slot: PartDefinition(slot=slot, pivot_x=DEFAULT_PIVOTS[slot][0],
                                      pivot_y=DEFAULT_PIVOTS[slot][1], z_index=DEFAULT_Z[slot])
                 for slot in SLOT_PARENTS}
        return cls(name=name.strip() or tr("app.default_character"), parts=parts)

    def ensure_slots(self) -> None:
        for slot, pivot in DEFAULT_PIVOTS.items():
            if slot not in self.parts:
                self.parts[slot] = PartDefinition(slot, pivot_x=pivot[0], pivot_y=pivot[1], z_index=DEFAULT_Z[slot])

    def parent_map(self) -> dict[str, str | None]:
        parents = dict(SLOT_PARENTS)
        parents.update(self.hierarchy)
        for slot in self.parts:
            parents.setdefault(slot, SLOT_PARENTS.get(slot))
        return {slot: parents.get(slot) for slot in self.parts}

    def to_dict(self, paths: dict[str, dict[str, str]] | None = None) -> dict[str, Any]:
        paths = paths or {}
        return {"version": 2, "name": self.name, "folder": self.folder,
                "parent_hierarchy": self.parent_map(),
                "pose_presets": self.pose_presets,
                "expression_sets": self.expression_sets,
                "parts": {slot: part.to_dict(paths.get(slot, {})) for slot, part in self.parts.items()}}

    @classmethod
    def from_dict(cls, data: dict[str, Any], base: Path | None = None) -> "CharacterDefinition":
        raw_parts = dict(data.get("parts", {}))
        parts = {slot: PartDefinition.from_dict(slot, raw_parts.get(slot, {}), base) for slot in SLOT_PARENTS}
        for slot, part_data in raw_parts.items():
            if slot not in parts:
                parts[slot] = PartDefinition.from_dict(slot, part_data, base)
        # Upgrade pre-pair rigs that had one bitmap containing both eyes. The two
        # new slots crop opposite halves and own independent variant records.
        if "goz" in raw_parts and "sol_goz" not in raw_parts and "sag_goz" not in raw_parts:
            legacy = PartDefinition.from_dict("goz", raw_parts["goz"], base)
            source_width = 0
            active = legacy.variant()
            if active:
                try:
                    from PIL import Image
                    with Image.open(active.path) as bitmap:
                        source_width = bitmap.width
                except (OSError, ValueError):
                    source_width = 0
            x0, y0, x1, y1 = active.crop if active and active.crop else (0.0, 0.0, 1.0, 1.0)
            mid = (x0+x1)*.5
            half_width = source_width * (x1-x0) * .5 if source_width else 0.0
            for slot, crop, offset in (("sol_goz", (x0, y0, mid, y1), 0.0),
                                       ("sag_goz", (mid, y0, x1, y1), half_width)):
                variants = [ImageVariant(v.name, v.path, v.white_background, v.tolerance,
                                         v.flip_x, (crop[0], crop[1], crop[2], crop[3]))
                            for v in legacy.variants]
                parts[slot] = PartDefinition(slot=slot, x=legacy.x+offset, y=legacy.y,
                    rotation=legacy.rotation, pivot_x=.5, pivot_y=legacy.pivot_y,
                    z_index=legacy.z_index, visible=legacy.visible, variants=variants,
                    active_variant=legacy.active_variant, scale_x=legacy.scale_x,
                    scale_y=legacy.scale_y, flip_x=legacy.flip_x)
        parents = {str(slot): (str(parent) if parent is not None else None)
                   for slot, parent in data.get("parent_hierarchy", SLOT_PARENTS).items() if str(slot) in parts}
        for slot in parts: parents.setdefault(slot, SLOT_PARENTS.get(slot))
        pose_presets = {}
        for name, poses in data.get("pose_presets", {}).items():
            if isinstance(poses, dict):
                pose_presets[str(name)] = {str(slot): dict(value) for slot, value in poses.items()
                                           if str(slot) in parts and isinstance(value, dict)}
        expression_sets = {}
        for name, values in data.get("expression_sets", {}).items():
            if isinstance(values, dict):
                expression_sets[str(name)] = {str(slot): str(variant) for slot, variant in values.items()
                                               if str(slot) in parts and parts[str(slot)].variant(str(variant))}
        return cls(str(data.get("name") or tr("app.default_character")), parts, str(data.get("folder", "")), parents,
                   pose_presets, expression_sets)


@dataclass
class Pose:
    x: float = 0.0
    y: float = 0.0
    rotation: float = 0.0
    variant: str = ""
    scale_x: float = 1.0
    scale_y: float = 1.0
    flip_x: bool = False

    def copy(self) -> "Pose":
        return Pose(self.x, self.y, self.rotation, self.variant, self.scale_x, self.scale_y, self.flip_x)

    def to_dict(self) -> dict[str, Any]:
        return {"x": self.x, "y": self.y, "rotation": self.rotation, "variant": self.variant,
                "scale_x": self.scale_x, "scale_y": self.scale_y, "flip_x": self.flip_x}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Pose":
        return cls(float(data.get("x", 0)), float(data.get("y", 0)),
                   float(data.get("rotation", 0)), str(data.get("variant", "")),
                   max(.05, float(data.get("scale_x", 1))), max(.05, float(data.get("scale_y", 1))),
                   bool(data.get("flip_x", False)))


@dataclass
class AnimationTrack:
    base: Pose = field(default_factory=Pose)
    keys: dict[int, Pose] = field(default_factory=dict)
    sprite_keys: dict[int, str] = field(default_factory=dict)

    def evaluate(self, frame: int, interpolation: str = "ease") -> Pose:
        frames = sorted(self.keys)
        pose = self.base.copy()
        if frames and frame >= frames[0]:
            lo = max(f for f in frames if f <= frame)
            left = self.keys[lo]
            if frame == lo or lo == frames[-1]:
                pose.x, pose.y, pose.rotation = left.x, left.y, left.rotation
            else:
                hi = min(f for f in frames if f > frame)
                right = self.keys[hi]
                t = (frame - lo) / (hi - lo)
                if interpolation == "step":
                    pose.x, pose.y, pose.rotation = left.x, left.y, left.rotation
                    pose.scale_x, pose.scale_y, pose.flip_x = left.scale_x, left.scale_y, left.flip_x
                else:
                    if interpolation in {"ease", "ease_in_out"}: t = t * t * (3 - 2 * t)
                    elif interpolation in {"ease_out", "ease-out"}: t = 1.0 - (1.0-t) ** 3
                    elif interpolation in {"overshoot", "back"}:
                        c1 = 1.70158
                        t -= 1.0
                        t = 1.0 + (c1+1.0)*t*t*t + c1*t*t
                    delta = (right.rotation - left.rotation + 180.0) % 360.0 - 180.0
                    pose.x = left.x + (right.x-left.x)*t
                    pose.y = left.y + (right.y-left.y)*t
                    pose.rotation = left.rotation + delta*t
                    pose.scale_x = left.scale_x + (right.scale_x-left.scale_x)*t
                    pose.scale_y = left.scale_y + (right.scale_y-left.scale_y)*t
                    pose.flip_x = left.flip_x
            if frame == lo or lo == frames[-1]:
                pose.scale_x, pose.scale_y, pose.flip_x = left.scale_x, left.scale_y, left.flip_x
        sprite_frames = [f for f in self.sprite_keys if f <= frame]
        if sprite_frames:
            pose.variant = self.sprite_keys[max(sprite_frames)]
        pose.scale_x = max(.05, min(8.0, pose.scale_x))
        pose.scale_y = max(.05, min(8.0, pose.scale_y))
        return pose

    def set_key(self, frame: int, pose: Pose) -> None:
        self.keys[int(frame)] = pose.copy()

    def set_sprite_key(self, frame: int, variant: str) -> None:
        self.sprite_keys[int(frame)] = str(variant)

    def delete_key(self, frame: int) -> bool:
        frame = int(frame)
        removed_pose = self.keys.pop(frame, None) is not None
        removed_sprite = self.sprite_keys.pop(frame, None) is not None
        return removed_pose or removed_sprite

    def to_dict(self) -> dict[str, Any]:
        return {"base": self.base.to_dict(), "keys": {str(f): p.to_dict() for f, p in sorted(self.keys.items())},
                "sprite_keys": {str(f): name for f, name in sorted(self.sprite_keys.items())}}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AnimationTrack":
        keys = {int(f): Pose.from_dict(p) for f, p in data.get("keys", {}).items()}
        sprite_keys = {int(f): str(name) for f, name in data.get("sprite_keys", {}).items()}
        # Read early project files which stored sprite names inside transform poses.
        if not sprite_keys:
            sprite_keys = {frame: pose.variant for frame, pose in keys.items() if pose.variant}
        return cls(Pose.from_dict(data.get("base", {})), keys, sprite_keys)


@dataclass
class SceneInstance:
    character_folder: str
    name: str
    x: float = 0.0
    y: float = 0.0
    tracks: dict[str, AnimationTrack] = field(default_factory=dict)
    id: str = field(default_factory=new_id)
    visible: bool = True
    locked: bool = False
    part_visibility: dict[str, bool] = field(default_factory=dict)
    part_locks: dict[str, bool] = field(default_factory=dict)
    part_z: dict[str, int] = field(default_factory=dict)
    audio_path: str = ""
    audio_start_frame: int = 0
    audio_original_path: str = ""
    audio_original_start_frame: int = -1
    audio_duration_sec: float = 0.0
    audio_lipsync_pose_frames: list[int] = field(default_factory=list)
    audio_lipsync_sprite_frames: list[int] = field(default_factory=list)
    flip_x: bool = False

    def __post_init__(self) -> None:
        if self.audio_path and not self.audio_original_path:
            self.audio_original_path = self.audio_path
        if self.audio_original_start_frame < 0:
            self.audio_original_start_frame = self.audio_start_frame

    def track(self, slot: str) -> AnimationTrack:
        if slot not in self.tracks:
            self.tracks[slot] = AnimationTrack()
        return self.tracks[slot]

    def to_dict(self, asset_root: str | Path | None = None) -> dict[str, Any]:
        audio_path = self.audio_path
        original_path = self.audio_original_path
        if asset_root and audio_path:
            try:
                audio_path = Path(audio_path).resolve().relative_to(Path(asset_root).resolve()).as_posix()
            except (OSError, ValueError):
                pass
        if asset_root and original_path:
            try:
                original_path = Path(original_path).resolve().relative_to(Path(asset_root).resolve()).as_posix()
            except (OSError, ValueError):
                pass
        return {"id": self.id, "character_folder": self.character_folder, "name": self.name,
                "x": self.x, "y": self.y,
                "visible": self.visible, "locked": self.locked,
                "part_visibility": self.part_visibility, "part_locks": self.part_locks, "part_z": self.part_z,
                "audio_path": audio_path, "audio_start_frame": self.audio_start_frame,
                "audio_original_path": original_path,
                "audio_original_start_frame": self.audio_original_start_frame,
                "audio_duration_sec": self.audio_duration_sec,
                "audio_lipsync_pose_frames": list(self.audio_lipsync_pose_frames),
                "audio_lipsync_sprite_frames": list(self.audio_lipsync_sprite_frames),
                "flip_x": self.flip_x,
                "tracks": {slot: track.to_dict() for slot, track in self.tracks.items()}}

    @classmethod
    def from_dict(cls, data: dict[str, Any], base: str | Path | None = None) -> "SceneInstance":
        audio_path = str(data.get("audio_path", ""))
        if base is not None and audio_path and not Path(audio_path).is_absolute():
            audio_path = str(Path(base) / audio_path)
        original_path = str(data.get("audio_original_path", audio_path))
        if base is not None and original_path and not Path(original_path).is_absolute():
            original_path = str(Path(base) / original_path)
        return cls(str(data.get("character_folder", "")), str(data.get("name", tr("app.default_character"))),
                   float(data.get("x", 0)), float(data.get("y", 0)),
                   {slot: AnimationTrack.from_dict(track) for slot, track in data.get("tracks", {}).items()},
                   str(data.get("id") or new_id()), bool(data.get("visible", True)), bool(data.get("locked", False)),
                   {str(k): bool(v) for k, v in data.get("part_visibility", {}).items()},
                   {str(k): bool(v) for k, v in data.get("part_locks", {}).items()},
                   {str(k): int(v) for k, v in data.get("part_z", {}).items()},
                   audio_path, max(0, int(data.get("audio_start_frame", 0))),
                   original_path,
                   max(0, int(data.get("audio_original_start_frame", data.get("audio_start_frame", 0)))),
                   max(0.0, float(data.get("audio_duration_sec", 0.0))),
                   [int(f) for f in data.get("audio_lipsync_pose_frames", [])],
                   [int(f) for f in data.get("audio_lipsync_sprite_frames", [])],
                   bool(data.get("flip_x", False)))


@dataclass
class SceneObject:
    """A background or prop as an independent top-level scene layer."""
    name: str
    path: str
    kind: str = "prop"
    white_background: bool = False
    tolerance: int = 32
    visible: bool = True
    locked: bool = False
    pivot_x: float = .5
    pivot_y: float = .5
    fit: bool = False
    track: AnimationTrack = field(default_factory=AnimationTrack)
    id: str = field(default_factory=new_id)
    attached_instance_id: str = ""
    attached_slot: str = ""
    visibility_keys: dict[int, bool] = field(default_factory=dict)

    def is_visible(self, frame: int) -> bool:
        keys=[key for key in self.visibility_keys if key<=int(frame)]
        return bool(self.visibility_keys[max(keys)]) if keys else self.visible

    def to_dict(self, asset_root: str | Path | None = None) -> dict[str, Any]:
        stored_path = self.path
        if asset_root:
            try:
                stored_path = Path(self.path).resolve().relative_to(Path(asset_root).resolve()).as_posix()
            except (OSError, ValueError):
                stored_path = self.path
        return {"id": self.id, "name": self.name, "path": stored_path, "kind": self.kind,
                "white_background": self.white_background, "tolerance": self.tolerance,
                "visible": self.visible, "locked": self.locked,
                "pivot": [self.pivot_x, self.pivot_y], "fit": self.fit,
                "attached_instance_id": self.attached_instance_id,
                "attached_slot": self.attached_slot,
                "visibility_keys": {str(frame): value for frame,value in sorted(self.visibility_keys.items())},
                "track": self.track.to_dict()}

    @classmethod
    def from_dict(cls, data: dict[str, Any], base: str | Path | None = None) -> "SceneObject":
        raw_path = str(data.get("path", ""))
        path = Path(raw_path)
        if base is not None and raw_path and not path.is_absolute():
            path = Path(base) / path
        pivot = data.get("pivot", [.5, .5])
        return cls(name=str(data.get("name", tr("app.default_prop"))), path=str(path),
                   kind=data.get("kind", "prop") if data.get("kind") in {"background", "prop"} else "prop",
                   white_background=bool(data.get("white_background", False)),
                   tolerance=max(0, min(255, int(data.get("tolerance", 32)))),
                   visible=bool(data.get("visible", True)), locked=bool(data.get("locked", False)),
                   pivot_x=float(pivot[0]), pivot_y=float(pivot[1]), fit=bool(data.get("fit", False)),
                   track=AnimationTrack.from_dict(data.get("track", {})), id=str(data.get("id") or new_id()),
                   attached_instance_id=str(data.get("attached_instance_id", "")),
                   attached_slot=str(data.get("attached_slot", "")),
                   visibility_keys={int(frame):bool(value) for frame,value in data.get("visibility_keys",{}).items()})


@dataclass
class Project:
    fps: int = 12
    frame_count: int = 120
    loop: bool = True
    interpolation: str = "ease"
    onion_skin: bool = True
    instances: list[SceneInstance] = field(default_factory=list)
    path: str = ""
    scene_objects: list[SceneObject] = field(default_factory=list)
    layer_order: list[str] = field(default_factory=list)

    def to_dict(self, library_root: str = "characters", asset_root: str | Path | None = None) -> dict[str, Any]:
        return {"format": "cutout-studio-project", "version": 1, "fps": self.fps,
                "frame_count": self.frame_count, "loop": self.loop,
                "interpolation": self.interpolation, "onion_skin": self.onion_skin,
                "library_root": library_root,
                "instances": [instance.to_dict(asset_root) for instance in self.instances],
                "scene_objects": [item.to_dict(asset_root) for item in self.scene_objects],
                "layer_order": list(self.layer_order)}

    @classmethod
    def from_dict(cls, data: dict[str, Any], base: str | Path | None = None) -> "Project":
        instances = [SceneInstance.from_dict(x, base) for x in data.get("instances", [])]
        scene_objects = [SceneObject.from_dict(x, base) for x in data.get("scene_objects", [])]
        valid_ids = {x.id for x in instances} | {x.id for x in scene_objects}
        saved_order = [str(x) for x in data.get("layer_order", []) if str(x) in valid_ids]
        if not saved_order:
            saved_order = [x.id for x in reversed(instances)] + [x.id for x in scene_objects if x.kind == "prop"] + [x.id for x in scene_objects if x.kind == "background"]
        saved_order.extend(x for x in [i.id for i in instances] + [o.id for o in scene_objects] if x not in saved_order)
        return cls(fps=max(1, min(60, int(data.get("fps", 12)))),
                   frame_count=max(2, min(36000, int(data.get("frame_count", 120)))),
                   loop=bool(data.get("loop", True)),
                   interpolation=data.get("interpolation", "ease") if data.get("interpolation") in {
                       "linear", "ease", "ease_in_out", "ease_out", "overshoot", "step"} else "ease",
                   onion_skin=bool(data.get("onion_skin", True)), instances=instances,
                   scene_objects=scene_objects, layer_order=saved_order)
