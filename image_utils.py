"""Pillow based image loading and Paint-style white background cleanup."""
from __future__ import annotations

from pathlib import Path
from functools import lru_cache

from PIL import Image, ImageChops
from PyQt6.QtGui import QImage


def open_rgba(path: str | Path, white_background: bool = False, tolerance: int = 32,
              crop: tuple[float, float, float, float] | None = None,
              flip_x: bool = False) -> Image.Image:
    """Load an image as RGBA and optionally remove near-white pixels.

    Existing transparency is preserved. A channel-distance mask is used, so
    tolerance has the same intuitive 0..255 range as a color-key slider.
    """
    with Image.open(path) as source:
        image = source.convert("RGBA")
    if white_background:
        tolerance = max(0, min(255, int(tolerance)))
        rgb = image.convert("RGB")
        white = Image.new("RGB", image.size, (255, 255, 255))
        red, green, blue = ImageChops.difference(rgb, white).split()
        distance = ImageChops.lighter(ImageChops.lighter(red, green), blue)
        keep = distance.point(lambda value: 0 if value <= tolerance else 255)
        image.putalpha(ImageChops.multiply(image.getchannel("A"), keep))
    if crop:
        left, top, right, bottom = crop
        width, height = image.size
        box = (max(0, min(width-1, round(left*width))), max(0, min(height-1, round(top*height))),
               max(1, min(width, round(right*width))), max(1, min(height, round(bottom*height))))
        if box[2] > box[0] and box[3] > box[1]:
            image = image.crop(box)
    if flip_x:
        image = image.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
    return image


def to_qimage(image: Image.Image) -> QImage:
    rgba = image.convert("RGBA")
    width, height = rgba.size
    raw = rgba.tobytes("raw", "RGBA")
    return QImage(raw, width, height, width * 4, QImage.Format.Format_RGBA8888).copy()


@lru_cache(maxsize=512)
def load_qimage_cached(path: str, white_background: bool, tolerance: int,
                       modified_ns: int, crop: tuple[float, float, float, float] | None = None,
                       flip_x: bool = False) -> QImage:
    """Load an immutable, cacheable QImage using only thread-safe raster operations."""
    return to_qimage(open_rgba(path, white_background, tolerance, crop, flip_x))


def load_qimage(path: str | Path, white_background: bool = False, tolerance: int = 32,
                crop: tuple[float, float, float, float] | None = None,
                flip_x: bool = False) -> QImage:
    return to_qimage(open_rgba(path, white_background, tolerance, crop, flip_x))


def load_qpixmap(path: str | Path, white_background: bool = False, tolerance: int = 32,
                 crop: tuple[float, float, float, float] | None = None,
                 flip_x: bool = False):
    from PyQt6.QtGui import QPixmap
    return QPixmap.fromImage(load_qimage(path, white_background, tolerance, crop, flip_x))

