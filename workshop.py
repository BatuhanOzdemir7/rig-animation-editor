"""Pure data helpers used by the character rig workshop."""
from __future__ import annotations

from copy import deepcopy

from models import CharacterDefinition, PartDefinition


def capture_pose(character: CharacterDefinition) -> dict[str, dict]:
    """Capture part transforms and current sprite names for a named pose."""
    return {slot: {"x": part.x, "y": part.y, "rotation": part.rotation,
                   "variant": part.active_variant, "scale_x": part.scale_x,
                   "scale_y": part.scale_y, "flip_x": part.flip_x}
            for slot, part in character.parts.items()}


def apply_pose(character: CharacterDefinition, pose: dict[str, dict]) -> dict[str, PartDefinition]:
    """Return a detached part snapshot with the pose applied."""
    result = deepcopy(character.parts)
    for slot, values in pose.items():
        part = result.get(slot)
        if not part:
            continue
        for key in ("x", "y", "rotation", "scale_x", "scale_y", "flip_x"):
            if key in values:
                setattr(part, key, values[key])
        variant = str(values.get("variant", ""))
        if part.variant(variant):
            part.active_variant = variant
    return result


def capture_expression(character: CharacterDefinition) -> dict[str, str]:
    return {slot: character.parts[slot].active_variant
            for slot in ("sol_goz", "sag_goz", "agiz", "kafa")
            if slot in character.parts and character.parts[slot].variant()}


def apply_expression(character: CharacterDefinition, expression: dict[str, str]) -> dict[str, PartDefinition]:
    result = {slot: deepcopy(character.parts[slot]) for slot in expression if slot in character.parts}
    for slot, variant in expression.items():
        if slot in result and result[slot].variant(variant):
            result[slot].active_variant = variant
    return result
