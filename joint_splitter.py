"""Split a raster limb into overlapping upper and lower rig segments."""
from __future__ import annotations

from i18n import tr

import math
import uuid
from pathlib import Path

from PIL import Image, ImageDraw

from image_utils import open_rgba
from models import CharacterDefinition, ImageVariant, PartDefinition, SLOT_PARENTS, slugify_ascii


def _visible_bounds(image: Image.Image) -> tuple[int, int, int, int]:
    alpha = image.getchannel("A")
    bounds = alpha.getbbox()
    return bounds or (0, 0, image.width, image.height)


def _rounded_seam(image: Image.Image, edge: str, radius: int = 6) -> Image.Image:
    """Round just the exposed seam corners while retaining the central overlap."""
    if image.width < radius * 2 or image.height < radius * 2:
        return image
    alpha = image.getchannel("A")
    mask = Image.new("L", image.size, 255)
    draw = ImageDraw.Draw(mask)
    r = min(radius, image.width // 2, image.height // 2)
    if edge == "bottom":
        draw.rectangle((0, image.height-r, r, image.height), fill=0)
        draw.rectangle((image.width-r, image.height-r, image.width, image.height), fill=0)
        draw.pieslice((0, image.height-2*r, 2*r, image.height), 0, 90, fill=255)
        draw.pieslice((image.width-2*r, image.height-2*r, image.width, image.height), 90, 180, fill=255)
    else:
        draw.rectangle((0, 0, r, r), fill=0)
        draw.rectangle((image.width-r, 0, image.width, r), fill=0)
        draw.pieslice((0, 0, 2*r, 2*r), 270, 360, fill=255)
        draw.pieslice((image.width-2*r, 0, image.width, 2*r), 180, 270, fill=255)
    image.putalpha(Image.composite(alpha, Image.new("L", image.size, 0), mask))
    return image


def _origin_offset(pivot_x: float, pivot_y: float, scale_x: float, scale_y: float,
                   flip_x: bool, rotation: float) -> tuple[float, float]:
    sx = -scale_x if flip_x else scale_x
    radians = math.radians(rotation)
    vx, vy = -pivot_x * sx, -pivot_y * scale_y
    return (pivot_x + vx * math.cos(radians) - vy * math.sin(radians),
            pivot_y + vx * math.sin(radians) + vy * math.cos(radians))


def _map_local(x: float, y: float, pivot_x: float, pivot_y: float,
               scale_x: float, scale_y: float, flip_x: bool, rotation: float) -> tuple[float, float]:
    sx = -scale_x if flip_x else scale_x
    vx, vy = (x-pivot_x)*sx, (y-pivot_y)*scale_y
    radians = math.radians(rotation)
    return (pivot_x + vx*math.cos(radians)-vy*math.sin(radians),
            pivot_y + vx*math.sin(radians)+vy*math.cos(radians))


def split_limb(character: CharacterDefinition, slot: str, fraction: float,
               output_root: str | Path, overlap: int = 8) -> tuple[str, str]:
    """Create `<slot>_ust` and `<slot>_alt` assets and connect their rig hierarchy.

    The fraction is measured top-to-bottom through the alpha bounds (0..1).
    Files are written beneath output_root and can be persisted by CharacterLibrary.
    """
    if slot not in {"sol_kol", "sag_kol", "sol_bacak", "sag_bacak"}:
        raise ValueError(tr("ui.joint_splitter.170e21e0fce7"))
    if slot not in character.parts:
        raise ValueError(tr("ui.joint_splitter.34d1e8f97b6b"))
    source = character.parts[slot]
    if not source.variants:
        raise ValueError(tr("ui.joint_splitter.fc19799c3f21"))
    upper_slot, lower_slot = f"{slot}_ust", f"{slot}_alt"
    if upper_slot in character.parts or lower_slot in character.parts:
        raise ValueError(tr("ui.joint_splitter.865f8c6f2e0a"))
    fraction = max(.15, min(.85, float(fraction)))
    overlap = max(6, min(8, int(overlap)))
    folder = Path(output_root) / f"limb_split_{uuid.uuid4().hex[:10]}"
    folder.mkdir(parents=True, exist_ok=True)

    upper_variants: list[ImageVariant] = []
    lower_variants: list[ImageVariant] = []
    active_geometry: tuple[int, int, int, int, int, int, int] | None = None
    for index, variant in enumerate(source.variants):
        image = open_rgba(variant.path, variant.white_background, variant.tolerance,
                          variant.crop, variant.flip_x)
        left, top, right, bottom = _visible_bounds(image)
        if right <= left or bottom <= top:
            raise ValueError(tr("errors.variant_no_visible_pixels", name=variant.name))
        joint_y = max(top + 1, min(bottom - 1, round(top + (bottom-top) * fraction)))
        seam_pad = max(3, overlap//2)
        upper_bottom = min(bottom, joint_y + seam_pad)
        lower_top = max(top, joint_y - seam_pad)
        upper = image.crop((left, top, right, upper_bottom))
        lower = image.crop((left, lower_top, right, bottom))
        upper = _rounded_seam(upper, "bottom", overlap)
        lower = _rounded_seam(lower, "top", overlap)
        safe_name = slugify_ascii(variant.name, f"variant_{index}")
        upper_path = folder / f"{safe_name}_ust.png"
        lower_path = folder / f"{safe_name}_alt.png"
        upper.save(upper_path, "PNG")
        lower.save(lower_path, "PNG")
        upper_variants.append(ImageVariant(variant.name, str(upper_path)))
        lower_variants.append(ImageVariant(variant.name, str(lower_path)))
        if variant.name == source.active_variant:
            active_geometry = (left, top, right, bottom, joint_y, upper_bottom, lower_top)

    if active_geometry is None:
        image = open_rgba(source.variants[0].path, source.variants[0].white_background,
                          source.variants[0].tolerance, source.variants[0].crop, source.variants[0].flip_x)
        left, top, right, bottom = _visible_bounds(image)
        joint_y = max(top+1, min(bottom-1, round(top+(bottom-top)*fraction)))
        seam_pad = max(3, overlap//2)
        active_geometry = (left, top, right, bottom, joint_y, min(bottom, joint_y+seam_pad), max(top, joint_y-seam_pad))
    left, top, right, bottom, joint_y, upper_bottom, lower_top = active_geometry
    active = source.variant()
    active_image = open_rgba(active.path, active.white_background, active.tolerance,
                              active.crop, active.flip_x) if active else None
    if active_image is None:
        raise ValueError(tr("ui.joint_splitter.383cc9b5073d"))
    source_width, source_height = active_image.size
    old_pivot = (source.pivot_x*source_width, source.pivot_y*source_height)
    upper_width, upper_height = right-left, upper_bottom-top
    upper_pivot_px = (max(0.0, min(upper_width, old_pivot[0]-left)),
                      max(0.0, min(upper_height, old_pivot[1]-top)))
    upper_pivot = (upper_pivot_px[0]/max(1, upper_width), upper_pivot_px[1]/max(1, upper_height))
    lower_height = bottom-lower_top
    lower_pivot = (.5, max(0.0, min(1.0, (joint_y-lower_top)/max(1, lower_height))))

    parent_slot = character.parent_map().get(slot, SLOT_PARENTS.get(slot))
    upper = PartDefinition(upper_slot, source.x+left, source.y+top, source.rotation,
        upper_pivot[0], upper_pivot[1], source.z_index, source.visible,
        upper_variants, source.active_variant, source.scale_x, source.scale_y, source.flip_x)
    lower = PartDefinition(lower_slot, 0.0, float(lower_top-top), 0.0,
        lower_pivot[0], lower_pivot[1], source.z_index+1, source.visible,
        lower_variants, source.active_variant, 1.0, 1.0, False)

    # Preserve the visible top-left under the source part's current transform after cropping.
    new_pivot = (upper_pivot[0]*upper_width, upper_pivot[1]*upper_height)
    new_offset = _origin_offset(*new_pivot, source.scale_x, source.scale_y, source.flip_x, source.rotation)
    cropped_origin = _map_local(left, top, *old_pivot, source.scale_x, source.scale_y,
                                source.flip_x, source.rotation)
    upper.x = source.x + cropped_origin[0]-new_offset[0]
    upper.y = source.y + cropped_origin[1]-new_offset[1]

    old_child_slots = [child for child, parent in character.parent_map().items() if parent == slot]
    source.visible = False
    character.parts[upper_slot] = upper
    character.parts[lower_slot] = lower
    character.hierarchy[upper_slot] = parent_slot
    character.hierarchy[lower_slot] = upper_slot
    for child in old_child_slots:
        character.hierarchy[child] = lower_slot
        child_part = character.parts[child]
        child_part.x -= left
        child_part.y -= lower_top
    return upper_slot, lower_slot
