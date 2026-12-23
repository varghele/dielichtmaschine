"""Looks: pictures in motion over a grid (docs/matrix-plan.md, stages 3
and 4).

A look is a function of place and time. For every cell of a grid it gives a
brightness and a mix between two colours (0 the first, 1 the second), or a
hue of its own. With one colour, what would mix fades to dark instead.

Time is in beats. Nothing here keeps a state or draws random numbers from
outside: the same beat always gives the same picture, so the output, the 3D
view and the QLC+ export agree. Every look, also a random one, is the same
again after LOOK_REPEATS_BEATS, so the export can loop it. Qt-free.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, Optional, Tuple

import numpy as np

from effects.timing import parse_speed

TAU = 2 * np.pi

#: Every look repeats after so many beats at the latest (4 bars of 4/4).
LOOK_REPEATS_BEATS = 16


@dataclass(frozen=True)
class Places:
    """Where the cells are, one entry for each cell."""
    u: np.ndarray           # 0 left to 1 right
    v: np.ndarray           # 0 bottom to 1 top
    row: np.ndarray         # 0 at the top
    col: np.ndarray
    nth: np.ndarray         # counted along its row, without the gaps
    rows: int
    cols: int

    @classmethod
    def of(cls, grid) -> "Places":
        """From a ``utils.matrix_grid.Grid``."""
        cells = grid.cells
        in_row: Dict[int, list] = {}
        for cell in cells:
            in_row.setdefault(cell.row, []).append(cell.col)
        columns = {row: {col: n for n, col in enumerate(sorted(set(cols)))}
                   for row, cols in in_row.items()}
        return cls(np.array([c.u for c in cells], dtype=float),
                   np.array([c.v for c in cells], dtype=float),
                   np.array([c.row for c in cells], dtype=np.int64),
                   np.array([c.col for c in cells], dtype=np.int64),
                   np.array([columns[c.row][c.col] for c in cells],
                            dtype=np.int64),
                   grid.rows, grid.cols)


@dataclass(frozen=True)
class Picture:
    brightness: np.ndarray
    mix: np.ndarray
    hue: Optional[np.ndarray] = None    # instead of the two colours
    rgb: Optional[np.ndarray] = None    # the same, as full colours, 0 to 255
    #: The brightness on lamps without colour, when it is another one.
    plain: Optional[np.ndarray] = None

    @property
    def own_colours(self) -> bool:
        return self.hue is not None or self.rgb is not None


def _noise(*numbers) -> np.ndarray:
    """0 to 1, random to look at but always the same for the same whole
    numbers."""
    step = np.uint64(0x9E3779B97F4A7C15)        # splitmix64
    state = np.uint64(0)
    with np.errstate(over="ignore"):
        for number in np.broadcast_arrays(*numbers):
            state = state + step * (
                number.astype(np.int64).astype(np.uint64) + np.uint64(1))
            state = (state ^ (state >> np.uint64(30))) \
                * np.uint64(0xBF58476D1CE4E5B9)
            state = (state ^ (state >> np.uint64(27))) \
                * np.uint64(0x94D049BB133111EB)
            state = state ^ (state >> np.uint64(31))
    return (state >> np.uint64(11)).astype(float) / float(1 << 53)


def _swing(turns) -> np.ndarray:
    """A smooth 0 to 1 and back in one turn."""
    return 0.5 - 0.5 * np.cos(TAU * turns)


def between(places: Places, x, two: bool) -> Picture:
    """A picture from the first colour (0) to the second (1), or to dark."""
    x = np.broadcast_to(x, places.u.shape)
    if two:
        return Picture(np.ones_like(places.u), x)
    return Picture(1 - x, np.zeros_like(places.u))


def _roll(places: Places, beat: float, two: bool) -> Picture:
    """A soft bar runs from left to right, one bar of music each time, in
    the one colour and then in the other."""
    half = max(0.2, 1.5 / max(1, places.cols - 1))
    way = 1 + 2 * half
    turn, at = divmod(beat / 4, 1.0)
    far = np.abs(places.u - (at * way - half)) / half
    level = np.where(far < 1, _swing((1 - np.minimum(far, 1)) / 2), 0.0)
    return Picture(level, np.full_like(places.u, turn % 2))


def _wave(places: Places, beat: float, two: bool) -> Picture:
    """Crests run across, each row a little behind the one above."""
    return between(places, _swing(
        places.u + 0.35 * (1 - places.v) - beat / 4), two)


def _ripple(places: Places, beat: float, two: bool) -> Picture:
    """Rings run from the centre outwards."""
    far = np.hypot(2 * places.u - 1, 2 * places.v - 1) / np.sqrt(2)
    return between(places, _swing(1.5 * far - beat / 2), two)


def _plasma(places: Places, beat: float, two: bool) -> Picture:
    """Slow clouds."""
    t = beat / 16
    x, y = 2 * places.u - 1, 2 * places.v - 1
    # Whole turns of t, so the picture is the same again after 16 beats.
    total = (np.sin(TAU * (0.7 * x + t))
             + np.sin(TAU * (0.6 * y - 2 * t))
             + np.sin(TAU * (0.45 * (x + y) + t))
             + np.sin(TAU * (0.8 * np.hypot(x - 0.4 * np.sin(TAU * t),
                                            y - 0.4 * np.cos(TAU * t)) - t)))
    return between(places, _swing(total / 8 + 0.25), two)


def _rain(places: Places, beat: float, two: bool) -> Picture:
    """Drops fall down the columns, each column in its own time."""
    fall = 2                                    # beats from top to bottom
    clock = beat / fall + _noise(places.col, 1)
    drop = np.floor(clock) % (LOOK_REPEATS_BEATS // fall)
    at = clock % 1.0
    tail = max(0.35, 1.5 / max(1, places.rows - 1))
    behind = places.v - (1 - at * (1 + tail))   # above the drop
    level = np.where((behind >= 0) & (behind < tail), 1 - behind / tail, 0.0)
    falls = _noise(places.col, drop, 2) < 0.75
    return Picture(level * falls,
                   (_noise(places.col, drop, 3) < 0.5).astype(float))


def _sparkle(places: Places, beat: float, two: bool) -> Picture:
    """Single cells flash up and fade."""
    cell = places.row * 4096 + places.col
    clock = beat + _noise(cell, 4)
    flash, at = np.floor(clock) % LOOK_REPEATS_BEATS, clock % 1.0
    lit = _noise(cell, flash, 5) < 0.4
    return Picture((1 - at) ** 2 * lit,
                   (_noise(cell, flash, 6) < 0.5).astype(float))


def _checker(places: Places, beat: float, two: bool) -> Picture:
    """A chessboard that swaps on every beat. Counted along each row, so
    it also alternates where a row has fewer lamps than the others."""
    return between(places, (
        (places.row + places.nth + int(beat // 1)) % 2).astype(float), two)


def _gradient(places: Places, beat: float, two: bool) -> Picture:
    """One colour runs into the other, drifting slowly."""
    return between(places, _swing(places.u / 2 - beat / 16), two)


def _rainbow(places: Places, beat: float, two: bool) -> Picture:
    """All colours, drifting across."""
    return Picture(np.ones_like(places.u), np.zeros_like(places.u),
                   (places.u + 0.25 * places.v - beat / 16) % 1.0)


LOOK_REGISTRY: Dict[str, Callable[[Places, float, bool], Picture]] = {
    "roll": _roll, "wave": _wave, "ripple": _ripple, "plasma": _plasma,
    "rain": _rain, "sparkle": _sparkle, "checker": _checker,
    "gradient": _gradient, "rainbow": _rainbow,
}

#: Beats until a look is the same again, for the loops of the export; the
#: others need LOOK_REPEATS_BEATS.
_CYCLE_BEATS = {"roll": 4, "wave": 4, "ripple": 2, "checker": 2}

RGB = Tuple[float, float, float]


def look_cycle_beats(look: str, two: bool, content=None) -> int:
    """How many beats the look runs, at speed 1, before it repeats; 0 when
    it stands still. ``content``: see look_picture."""
    if content is not None:
        return content.cycle_beats
    if look not in LOOK_REGISTRY:
        return 0
    if look == "roll" and two:
        return 8                    # once in each colour
    return _CYCLE_BEATS.get(look, LOOK_REPEATS_BEATS)


def look_beat(block, time_s: float, bpm: float) -> float:
    """The beat a colour block's look is at: counted from the start of the
    block in the tempo at ``time_s``, as the dimmer effects count."""
    return ((time_s - block.start_time) * bpm / 60.0
            * parse_speed(block.effect_speed))


def hue_to_rgb(hue: np.ndarray) -> np.ndarray:
    """Full colours, one row of red, green, blue (0 to 1) for each hue."""
    return np.clip(np.abs(
        (hue[:, None] * 6 + np.array([0.0, 4.0, 2.0])) % 6 - 3) - 1, 0, 1)


def look_picture(look: str, places: Places, beat: float,
                 two: bool, content=None) -> Picture:
    """The look between two colours, or one and dark. An unknown look
    stands still in the first colour. ``content``: the text or the picture
    of a look that has one (effects/content.look_content)."""
    if content is not None:
        return content.picture(places, beat, two)
    return LOOK_REGISTRY.get(look, _still)(places, beat, two)


def picture_colours(picture: Picture, first, second=None) -> np.ndarray:
    """Red, green, blue (0 to 255) of each cell. ``first`` is one colour,
    or one for each cell."""
    if picture.hue is not None:
        return 255 * hue_to_rgb(picture.hue)
    if picture.rgb is not None:
        return picture.rgb
    a = np.array(first, dtype=float)
    b = np.array(second, dtype=float) if second is not None else a
    return a + picture.mix[:, None] * (b - a)


def look_colours(look: str, places: Places, beat: float, first: RGB,
                 second: Optional[RGB] = None, content=None
                 ) -> Tuple[np.ndarray, np.ndarray]:
    """(brightness 0 to 1, colour as red, green, blue 0 to 255) of each
    cell."""
    picture = look_picture(look, places, beat, second is not None, content)
    return picture.brightness, picture_colours(picture, first, second)


def _still(places: Places, beat: float, two: bool) -> Picture:
    return Picture(np.ones_like(places.u), np.zeros_like(places.u))
