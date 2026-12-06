"""Serializable dialogue and episode scene models."""
from __future__ import annotations

import copy
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from PyQt6.QtGui import QUndoStack

from models import Project, SceneInstance, SceneObject, Pose

def _id() -> str:
    return uuid.uuid4().hex[:12]


@dataclass
class ScriptLine:
    character_id: str = ""
    action: str = "dur"
    text: str = ""
    audio_path: str = ""
    source_audio_path: str = ""
    pitch_semitones: int = 0
    start_frame: int = 0
    duration_sec: float = 2.0
    expression: str = ""
    direction: str = "right"
    target_x: float = 120.0
    repeat_count: int = 2
    subtitle_enabled: bool = False
    generated_pose_keys: dict[str,list[int]] = field(default_factory=dict)
    generated_sprite_keys: dict[str,list[int]] = field(default_factory=dict)
    pose_key_backup: dict[str,dict[str,dict]] = field(default_factory=dict)
    sprite_key_backup: dict[str,dict[str,str]] = field(default_factory=dict)
    target_y: float = 0.0
    prop_id: str = ""
    generated_visibility_keys: dict[str,list[int]] = field(default_factory=dict)
    visibility_key_backup: dict[str,dict[str,bool]] = field(default_factory=dict)
    post_roll_sec: float = 0.0
    amplitude: float = 8.0
    bounce_height: float = 7.0

    def to_dict(self, base: Path | None = None) -> dict:
        result = {"character_id": self.character_id, "action": self.action, "text": self.text,
                  "audio_path": self.audio_path, "source_audio_path": self.source_audio_path,
                  "pitch_semitones": self.pitch_semitones, "start_frame": self.start_frame,
                  "duration_sec": self.duration_sec, "expression": self.expression,
                  "direction": self.direction, "target_x": self.target_x,
                  "target_y": self.target_y,
                  "repeat_count": self.repeat_count, "subtitle_enabled": self.subtitle_enabled,
                  "generated_pose_keys": self.generated_pose_keys,
                  "generated_sprite_keys": self.generated_sprite_keys,
                  "prop_id": self.prop_id,
                  "generated_visibility_keys": self.generated_visibility_keys,
                  "pose_key_backup": self.pose_key_backup,"sprite_key_backup": self.sprite_key_backup}
        result["visibility_key_backup"] = self.visibility_key_backup
        result["post_roll_sec"] = self.post_roll_sec
        result["amplitude"] = self.amplitude
        result["bounce_height"] = self.bounce_height
        if base:
            for field_name in ("audio_path", "source_audio_path"):
                raw = result[field_name]
                if raw:
                    try: result[field_name] = Path(raw).resolve().relative_to(base.resolve()).as_posix()
                    except (OSError, ValueError): pass
        return result

    @classmethod
    def from_dict(cls, data: dict, base: Path) -> "ScriptLine":
        paths = []
        for key in ("audio_path", "source_audio_path"):
            value = str(data.get(key, ""))
            p = Path(value) if value else Path()
            if value and not p.is_absolute(): p = base / p
            paths.append(str(p) if value else "")
        direction_value = str(data.get("direction", "right"))
        direction = "left" if direction_value in {"left", "\u0073\u006f\u006c\u0061"} else "right"
        return cls(str(data.get("character_id", "")), str(data.get("action", "dur")),
                   str(data.get("text", "")), paths[0], paths[1],
                   max(-12, min(12, int(data.get("pitch_semitones", 0)))),
                   max(0, int(data.get("start_frame", 0))),
                   (max(0.1, float(data.get("duration_sec", 2.0)))
                    if float(data.get("duration_sec", 2.0)) > 0 else 2.0),
                   str(data.get("expression", "")),
                   direction,
                   max(-640.0, min(640.0, float(data.get("target_x", 120.0)))),
                   max(1, min(8, int(data.get("repeat_count", 2)))),
                   bool(data.get("subtitle_enabled", False)),
                   {str(slot):[int(f) for f in frames] for slot,frames in data.get("generated_pose_keys",{}).items()},
                   {str(slot):[int(f) for f in frames] for slot,frames in data.get("generated_sprite_keys",{}).items()},
                   copy.deepcopy(data.get("pose_key_backup",{})),copy.deepcopy(data.get("sprite_key_backup",{})),
                   max(-400.0,min(400.0,float(data.get("target_y",0.0)))),
                   str(data.get("prop_id","")),
                   {str(slot):[int(f) for f in frames] for slot,frames in data.get("generated_visibility_keys",{}).items()},
                   copy.deepcopy(data.get("visibility_key_backup",{})),
                   max(0.0,min(30.0,float(data.get("post_roll_sec",0.0)))),
                   max(0.0,min(30.0,float(data.get("amplitude",8.0)))),
                   max(0.0,min(100.0,float(data.get("bounce_height",7.0)))))


@dataclass
class EpisodeScene:
    name: str
    project: Project
    id: str = field(default_factory=_id)
    transition_in: str = "cut"
    lines: list[ScriptLine] = field(default_factory=list)
    undo_stack: QUndoStack = field(default_factory=QUndoStack, repr=False, compare=False)

    def __deepcopy__(self, memo):
        duplicate = EpisodeScene(self.name, copy.deepcopy(self.project, memo), self.id,
                                 self.transition_in, copy.deepcopy(self.lines, memo))
        memo[id(self)] = duplicate
        return duplicate


