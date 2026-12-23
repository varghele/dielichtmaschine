"""Looks with content of their own: a text or a still picture on a colour
block (docs/matrix-plan.md, stage 6).

Like the other looks (effects/looks.py) they are functions of place and beat
without a state. What does not change from frame to frame, the letters or
the picture in the size of the grid, is worked out once in ``look_content``
and kept, so a frame reads one array and no file. Content lies on the rows
and columns of the grid, not on the metres of the stage: a gap between two
panels does not cut a letter in two. Qt-free.
"""
from __future__ import annotations

import base64
import binascii
import functools
import io
import math
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageOps

from effects.looks import LOOK_REPEATS_BEATS, Picture, Places, between
from effects.pixel_font import HEIGHT, SMALL_HEIGHT, text_pixels

# Pillow loads its formats at the first picture. That can be a frame on the
# output thread, and nothing may read files there.
Image.preinit()

TEXT, PICTURE = "text", "picture"
CONTENT_LOOKS = (TEXT, PICTURE)
#: Look id of a saved text or picture on the Live tab: this and its name in
#: ``Configuration.look_pool``.
POOL_PREFIX = "pool:"

#: Fewer rows cannot show a letter.
TEXT_MIN_ROWS = SMALL_HEIGHT
TEXT_MAX_LENGTH = 200
#: A running text moves by so many pixels of its letters in a beat: one
#: letter with its gap.
TEXT_PIXELS_PER_BEAT = 6

#: A picture is stored with at most so many pixels a side.
PICTURE_MAX_SIDE = 128
PICTURE_MAX_BYTES = 30_000_000
PICTURE_MAX_PIXELS = 64_000_000
PICTURE_FORMATS = ("PNG", "JPEG", "BMP", "GIF", "WEBP")


@dataclass(frozen=True, eq=False)
class TextContent:
    lit: np.ndarray             # [row of the grid, column of the text]
    cols: int
    zoom: int                   # cells for each pixel of a letter
    cycle_beats: int            # at speed 1; 0: it fits and stands still

    def picture(self, places: Places, beat: float, two: bool) -> Picture:
        width = self.lit.shape[1]
        if self.cycle_beats:
            step = math.floor(beat * TEXT_PIXELS_PER_BEAT + 1e-6) \
                % (self.cycle_beats * TEXT_PIXELS_PER_BEAT)
            x = places.col - self.cols + step * self.zoom
        else:
            x = places.col - (self.cols - width) // 2
        lit = np.zeros(len(places.col), dtype=bool)
        inside = (x >= 0) & (x < width)
        lit[inside] = self.lit[places.row[inside], x[inside]]
        return between(places, 1.0 - lit, two)


@dataclass(frozen=True, eq=False)
class PictureContent:
    rgb: np.ndarray             # [row of the grid, column, colour], 0 to 255
    cols: int
    cycle_beats: int            # at speed 1; 0: it stands still

    def picture(self, places: Places, beat: float, two: bool) -> Picture:
        width = self.rgb.shape[1]
        x = places.col + (width - self.cols) // 2
        if self.cycle_beats:
            whole = beat / self.cycle_beats * width
            step = math.floor(whole)
            part = whole - step
            rgb = ((1 - part) * self.rgb[places.row, (x + step) % width]
                   + part * self.rgb[places.row, (x + step + 1) % width])
        else:
            rgb = self.rgb[places.row, x]
        # The colour in full and its brightness, for lamps that have a
        # dimmer beside the colour.
        light = rgb.max(axis=1)
        full = np.where(light[:, None] > 0,
                        rgb * 255 / np.maximum(light, 1e-9)[:, None], 255.0)
        return Picture(light / 255, np.zeros(len(light)), rgb=full,
                       plain=rgb @ np.array([0.299, 0.587, 0.114]) / 255)


def look_moves(block) -> bool:
    """Whether the look of a colour block can change at all. Not known here:
    whether a text fits."""
    return block.look != PICTURE or block.look_drift


def look_content(block, rows: int, cols: int):
    """The content of a colour block's look on a grid of that size; None
    for a look without. Kept, so it is for every frame."""
    if block.look == TEXT:
        return _text_content(block.look_text, rows, cols)
    if block.look == PICTURE:
        return _picture_content(block.look_picture, block.look_fit,
                                block.look_drift, rows, cols)
    return None


@functools.lru_cache(maxsize=256)
def _text_content(text: str, rows: int, cols: int) -> TextContent:
    small = rows < HEIGHT
    pixels = text_pixels(text[:TEXT_MAX_LENGTH], small)
    height = len(pixels)
    zoom = max(1, rows // height)
    if rows < height:           # not readable; the dialog says so
        lit = pixels[[int((row + 0.5) * height / rows)
                      for row in range(rows)]]
    else:
        lit = np.zeros((rows, pixels.shape[1] * zoom), dtype=bool)
        top = (rows - height * zoom) // 2
        lit[top:top + height * zoom] = \
            pixels.repeat(zoom, axis=0).repeat(zoom, axis=1)
    # From dark to dark in whole beats, so it stays on the beat in a loop.
    way = cols + lit.shape[1]
    beats = 0 if lit.shape[1] <= cols else math.ceil(
        way / (zoom * TEXT_PIXELS_PER_BEAT))
    return TextContent(lit, cols, zoom, beats)


@functools.lru_cache(maxsize=256)
def _picture_content(data: str, fit: bool, drift: bool, rows: int,
                     cols: int) -> PictureContent:
    image = decode_picture(data)
    rgb = np.zeros((rows, cols, 3))
    if image is None or not rows or not cols:
        return PictureContent(rgb, cols, 0)
    scale = (min if fit else max)(cols / image.width, rows / image.height)
    # The rounding must not leave an edge free that is to be filled.
    size = [max(1, round(side * scale)) for side in image.size]
    if not fit:
        size = [max(size[0], cols), max(size[1], rows)]
    # Only what is seen is enlarged: a narrow and tall picture is thousands
    # of rows high when it fills the width. One that drifts shows all columns.
    wide = size[0] if drift else min(size[0], cols)
    high = min(size[1], rows)
    left, top = (size[0] - wide) // 2, (size[1] - high) // 2
    across, down = image.width / size[0], image.height / size[1]
    small = np.asarray(image.resize(
        (wide, high), Image.Resampling.BOX,
        (left * across, top * down,
         min(image.width, (left + wide) * across),
         min(image.height, (top + high) * down))), dtype=float)
    # Endless when it drifts: what leaves on the left comes in on the right.
    strip = np.zeros((rows, max(wide, cols), 3))
    top, left = (rows - high) // 2, (strip.shape[1] - wide) // 2
    strip[top:top + high, left:left + wide] = small
    return PictureContent(strip, cols, LOOK_REPEATS_BEATS if drift else 0)


# -- picture files -------------------------------------------------------------

class PictureError(ValueError):
    """``reason``: "size" (of the file), "pixels" or "unreadable"."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def read_picture(path: str) -> str:
    """A picture file, scaled down, as the text that is stored in the
    project (a PNG in base64). Checks the sizes before it decodes."""
    try:
        with open(path, "rb") as file:
            raw = file.read(PICTURE_MAX_BYTES + 1)
        if len(raw) > PICTURE_MAX_BYTES:
            raise PictureError("size")
        with Image.open(io.BytesIO(raw), formats=PICTURE_FORMATS) as image:
            if image.width * image.height > PICTURE_MAX_PIXELS:
                raise PictureError("pixels")
            side = PICTURE_MAX_SIDE
            image.draft("RGB", (2 * side, 2 * side))    # a JPEG decodes faster
            # What is transparent stays dark.
            image = ImageOps.exif_transpose(image)
            if image.mode.startswith("I"):      # 16 bits of grey: Pillow
                image = Image.fromarray(        # cuts at 255, not scales
                    (np.asarray(image) // 257).astype(np.uint8))
            image = image.convert("RGBA")
        image.thumbnail((side, side), Image.Resampling.LANCZOS)
        flat = Image.new("RGBA", image.size, (0, 0, 0, 255))
        flat.alpha_composite(image)
        stored = io.BytesIO()
        flat.convert("RGB").save(stored, "PNG", optimize=True)
    except PictureError:
        raise
    except Image.DecompressionBombError:
        raise PictureError("pixels") from None
    except Exception as error:  # Pillow has one for every broken format
        raise PictureError("unreadable") from error
    return base64.b64encode(stored.getvalue()).decode("ascii")


def decode_picture(data: str):
    """The stored picture as a Pillow image; None when there is none or it
    is none ``read_picture`` wrote."""
    if not data or len(data) > 4 * PICTURE_MAX_SIDE ** 2 * 3:
        return None
    try:
        with Image.open(io.BytesIO(base64.b64decode(data, validate=True)),
                        formats=("PNG",)) as image:
            if max(image.size) > PICTURE_MAX_SIDE:
                return None
            return image.convert("RGB")
    except (OSError, ValueError, SyntaxError, binascii.Error):
        return None
