"""Writes a look (effects/looks.py) into DMX: every pixel of a group or a
lane on its own (docs/matrix-plan.md, stages 3 and 4).

Where a pixel has red, green and blue, the brightness is in its colour and
the dimmers carry the level of the group. Everything else (colour wheels,
CMY, plain dimmers) gets its brightness on the dimmer. Lamps without any
colour cannot show a change between two, so they show the look in one:
light and dark.

The addresses are worked out once in a ``LookPlan``; a frame is then a few
array operations, however many pixels there are. The Live tab writes a frame
with ``write``. The timeline (utils/artnet/dmx_manager.py) and the QLC+
export (utils/to_xml/unified_sequence.py) both ask ``sample_block`` for the
picture of a colour block and read its values with the same methods, so they
play the same.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from effects.content import look_content
from effects.looks import (Places, look_beat, look_picture, picture_colours)
from utils.effects_utils import color_slots, get_channels_by_property
from utils.matrix_grid import lane_surface
from utils.timeline_sampling import SCALE, blend_channels

from .dmx_manager import WHEEL_COLORS, channel_map_of

_WHITE = (255, 255, 255)
_RGB = ("red", "green", "blue")
_CMY = ("cyan", "magenta", "yellow")
#: Emitters a colour block sets beside red, green and blue.
_OWN = ("white", "amber", "uv", "lime")
#: What takes the brightness of its pixel; the others hold a colour.
_LIT = (*_RGB, *_OWN, "white_only", "dimmer", "plain")


@dataclass(frozen=True)
class Row:
    """One DMX channel of a plan."""
    kind: str
    fixture: int                # as the grid counts them
    universe: int
    channel: int                # in the universe, from 0
    offset: int                 # in the fixture
    nth: int                    # among the channels of its kind there
    cell: int                   # the pixel it follows


class _Table:
    """Rows, with what the frames need of them as arrays."""

    def __init__(self, rows: List[Row]):
        self.rows = rows
        self.cells = np.array([r.cell for r in rows], dtype=np.intp)
        self.nth = np.array([r.nth for r in rows], dtype=np.intp)
        self.lit = np.array([r.kind in _LIT for r in rows], dtype=bool)
        self.channels = np.array([r.channel for r in rows], dtype=np.intp)
        self.kinds = self._split(lambda r: r.kind)
        self.universes = self._split(lambda r: r.universe)
        self.fixtures = self._split(lambda r: r.fixture)

    def _split(self, key) -> dict:
        found: Dict[object, list] = {}
        for n, row in enumerate(self.rows):
            found.setdefault(key(row), []).append(n)
        return {k: np.array(v, dtype=np.intp) for k, v in found.items()}


@dataclass(frozen=True)
class Shown:
    """One moment of a look."""
    colours: np.ndarray         # one for each row of LookPlan.colours
    light: np.ndarray           # 0 to 1 for each row of LookPlan.dimmers


class LookPlan:
    """The channels of a group for looks, for one grid and one set of
    channel maps."""

    def __init__(self, grid, fixtures, fixture_maps):
        self.grid = grid
        self.fixture_maps = fixture_maps
        self.places = Places.of(grid)
        self.shutters: List[tuple] = []     # (universe, channel, value)
        #: Fixtures without a dimmer: their level goes into the colour.
        self.undimmed = set()
        self._without_white = np.ones(len(grid.cells), dtype=bool)
        self._wheels: Dict[tuple, list] = {}    # slots -> cells
        self._rows: List[Row] = []

        cells_of: Dict[int, List[int]] = {}
        for index, cell in enumerate(grid.cells):
            cells_of.setdefault(cell.fixture, []).append(index)
        for number, fixture in enumerate(fixtures):
            fixture_map = channel_map_of(fixture_maps, fixture)
            if fixture_map is not None and number in cells_of:
                self._add(fixture_map, number, cells_of[number])
        dimmers = ("master", "dimmer", "plain")
        #: Where the colour goes, and the dimmers. A dimmer of kind "master"
        #: is above the pixels and not part of the picture.
        self.colours = _Table([r for r in self._rows if r.kind not in dimmers])
        self.dimmers = _Table([r for r in self._rows if r.kind in dimmers])
        self._segments = {
            number: int(self.colours.nth[rows].max()) + 1
            for number, rows in self.colours.fixtures.items()}
        self._wheels = [(np.array(cells), np.array(slots, dtype=float))
                        for slots, cells in self._wheels.items()]

    def _add(self, fm, number: int, cells: List[int]) -> None:
        middle = cells[len(cells) // 2]
        owner = {offset: index for index in cells
                 for offset in self.grid.cells[index].channels}

        def add(kind, offsets):
            for nth, offset in enumerate(offsets):
                universe, channel = fm.get_absolute_address(offset)
                if 0 <= channel < 512:
                    # A channel no pixel owns belongs to the whole fixture.
                    self._rows.append(Row(kind, number, universe, channel,
                                          offset, nth,
                                          owner.get(offset, middle)))

        rgb = bool(fm.red_channels or fm.green_channels or fm.blue_channels)
        for kind in (*_RGB, *_CMY, "amber", "uv", "lime"):
            add(kind, getattr(fm, kind + "_channels"))
        # The lists of the wheel and of the dimmers also have every channel
        # of the groups Colour and Intensity, which can be plain colours.
        emitters = {o for kind in (*_RGB, *_CMY, *_OWN)
                    for o in getattr(fm, kind + "_channels")}
        dimmers = [o for o in fm.dimmer_channels if o not in emitters]
        wheel = [o for o in dict.fromkeys(fm.color_wheel_channels)
                 if o not in emitters and o not in dimmers]
        coloured = rgb or fm.cyan_channels or fm.magenta_channels \
            or fm.yellow_channels or wheel
        # White and nothing else: the only light there is.
        add("white" if coloured else "white_only", fm.white_channels)
        if fm.white_channels:
            self._without_white[cells] = False
        if not rgb and wheel:
            add("wheel", wheel)
            self._wheels.setdefault(_slots_of(fm), []).extend(cells)
        in_colour = rgb or (fm.white_channels and not coloured)
        if in_colour:
            add("master", dimmers)
        else:
            own = [o for o in dimmers if o in owner]
            # With a dimmer for each pixel, one for all of them is a master.
            for offset in dimmers:
                add("master" if own and offset not in owner
                    else "dimmer" if coloured else "plain", (offset,))
        for offset, value in fm.shutter_open.items():
            _, channel = fm.get_absolute_address(offset)
            if 0 <= channel < 512:
                self.shutters.append((fm.universe, channel, value))
        if not dimmers:
            self.undimmed.add(number)

    # -- one moment ----------------------------------------------------------

    def sample(self, look: str, beat: float, first, second=None,
               own: Optional[Dict[str, float]] = None,
               slot: Optional[int] = None, full: bool = False,
               hue_from: Optional[float] = None, content=None) -> Shown:
        """The look at ``beat``, before any level.

        ``own``: what the first colour has beside red, green and blue; None
        lights a white emitter for pure white only, and nothing else.
        ``slot``: the wheel position that stands for the first colour.
        ``full``: every pixel bright (a held FLASH). ``hue_from``: a rainbow
        from this hue across instead of the two colours. ``content``: the
        text or picture of the look (effects/content.py)."""
        two = second is not None
        picture = look_picture(look, self.places, beat, two, content)
        light = plain = picture.brightness
        if picture.plain is not None:
            plain = picture.plain
        elif two and ("plain" in self.dimmers.kinds
                    or "white_only" in self.colours.kinds):
            plain = look_picture(look, self.places, beat, False,
                                 content).brightness
        if full:
            light = plain = np.ones_like(light)
        if hue_from is not None:
            picture = replace(picture,
                              hue=(hue_from + self.places.u) % 1.0)
        if own and own["white"]:
            # Lamps without a white emitter mix it from the others.
            first = np.minimum(255, np.array(first, dtype=float)
                               + np.outer(self._without_white,
                                          [own["white"]] * 3))
        colour = picture_colours(picture, first, second)

        cells = {kind: colour[:, n] * light for n, kind in enumerate(_RGB)}
        cells.update((kind, 255 - colour[:, n])
                     for n, kind in enumerate(_CMY))
        cells["white_only"] = 255 * plain
        if own is None:
            cells["white"] = 255 * light * np.all(
                np.round(colour) == _WHITE, axis=1)
        elif not picture.own_colours:
            share = light * (1 - picture.mix if two else 1.0)
            cells.update((kind, own[kind] * share) for kind in _OWN)
        if self._wheels:
            cells["wheel"] = self._wheel_slots(picture, colour, first,
                                               second, slot)

        table = self.colours
        values = np.zeros(len(table.rows))
        for kind, rows in table.kinds.items():
            if kind in cells:
                values[rows] = cells[kind][table.cells[rows]]
        lights = np.ones(len(self.dimmers.rows))
        for kind, amount in (("dimmer", light), ("plain", plain)):
            rows = self.dimmers.kinds.get(kind)
            if rows is not None:
                lights[rows] = amount[self.dimmers.cells[rows]]
        return Shown(values, lights)

    def sample_block(self, block, time_s: float, bpm: float) -> Shown:
        """The look of a colour block at ``time_s``."""
        return self.sample(
            block.look, look_beat(block, time_s, bpm),
            (block.red, block.green, block.blue), block.second_color,
            own={kind: getattr(block, kind) for kind in _OWN},
            slot=block.color_wheel_position
            if block.color_mode == "Wheel" else None,
            content=look_content(block, self.grid.rows, self.grid.cols))

    def _wheel_slots(self, picture, colour, first, second, slot):
        """The slot nearest to each cell's colour. A mix is one of its two
        colours, or the wheel would turn through all that lie between."""
        own = picture.own_colours
        shown, at_first = colour, np.full(len(colour), not own)
        if not own and second is not None:
            at_first = picture.mix <= 0.5
            shown = np.where(at_first[:, None], first, second)
        slots = np.zeros(len(colour))
        for cells, table in self._wheels:
            gaps = ((shown[cells][:, None, :] - table[:, :3]) ** 2).sum(axis=2)
            slots[cells] = table[gaps.argmin(axis=1), 3]
            if slot is not None:
                slots[cells[at_first[cells]]] = slot
        return slots

    # -- its values --------------------------------------------------------------

    def levelled(self, shown: Shown, number: int,
                 factors: Optional[Sequence[float]]) -> np.ndarray:
        """The colour rows of one fixture with the level of each of its
        segments (one factor counts for all)."""
        table = self.colours
        rows = table.fixtures.get(number, _NO_ROWS)
        values = shown.colours[rows]
        if factors:
            levels = np.append(np.array(factors, dtype=float), 1.0)
            nth = 0 if len(factors) == 1 else np.minimum(
                table.nth[rows], len(factors))
            values = np.where(table.lit[rows], values * levels[nth], values)
        return values

    def fixture_colours(self, shown: Shown, number: int,
                        factors=None) -> Dict[int, float]:
        """{channel offset: value} of one fixture, not rounded."""
        rows = self.colours.fixtures.get(number, _NO_ROWS)
        return {self.colours.rows[n].offset: value for n, value in zip(
            rows, self.levelled(shown, number, factors).tolist())}

    def fixture_light(self, layers, number: int) -> Dict[int, float]:
        """{dimmer offset: 0 to 1} of one fixture: how much of its dimmer
        the looks among ``layers`` leave, [(Shown or None for a plain
        colour, weight)] from the bottom up. A look fades from dark."""
        rows = self.dimmers.fixtures.get(number, _NO_ROWS)
        if not len(rows):
            return {}
        light = 0.0
        for shown, weight in layers:
            own = 1.0 if shown is None else shown.light[rows]
            light = light * (1.0 - weight) + own * weight
        light = np.broadcast_to(light, rows.shape)
        return {self.dimmers.rows[n].offset: value
                for n, value in zip(rows, light.tolist())
                if self.dimmers.lit[n]}

    def fold_levels(self, number: int, layers) -> Optional[List[float]]:
        """The dimmer layers of a fixture without a dimmer, [(factors or
        None, weight)] from the bottom up, as one list of factors."""
        count = self._segments.get(number, 1)
        folded = None
        for factors, weight in layers:
            factors = list(factors or ())
            if len(factors) == 1:
                factors *= count
            folded = blend_channels(folded, dict(enumerate(factors)), weight,
                                    default=SCALE)
        if folded is None:
            return None
        return [folded.get(n, 0.0) for n in range(count)]

    # -- a whole frame ----------------------------------------------------------

    def put_colours(self, values, masks, shown: Shown,
                    factors: Dict[int, Sequence[float]]) -> None:
        """All colour rows into ``values`` / ``masks`` (universe ->
        bytearray); ``factors`` as in ``levelled``, by fixture."""
        colours = shown.colours
        if factors:
            colours = colours.copy()
            for number, levels in factors.items():
                rows = self.colours.fixtures.get(number)
                if rows is not None:
                    colours[rows] = self.levelled(shown, number, levels)
        _put(self.colours, values, masks, colours)

    def put_light(self, values, masks, shown: Shown) -> None:
        """The brightness onto the dimmers as they stand in ``values``."""
        below = np.zeros(len(self.dimmers.rows))
        for universe, rows in self.dimmers.universes.items():
            view, _mask = _views(values, masks, universe)
            below[rows] = view[self.dimmers.channels[rows]]
        _put(self.dimmers, values, masks, below * shown.light,
             self.dimmers.lit)

    def write(self, values, masks, look: str, beat: float, first,
              second=None, level: float = 1.0, full: bool = False,
              keep_dimmer: bool = False, hue_from: Optional[float] = None,
              saved=None) -> None:
        """One frame of the Live tab into ``values`` / ``masks``.

        ``keep_dimmer``: a dimmer pattern already runs in ``values``; the
        look goes on top. ``full`` and ``hue_from`` as in ``sample``.
        ``saved``: the text or picture of the look
        (config.models.SavedLook)."""
        if not self.grid.cells:
            return
        shown = self.sample(look, beat, first, second, full=full,
                            hue_from=hue_from, content=saved and look_content(
                                saved, self.grid.rows, self.grid.cols))
        self.put_colours(values, masks, shown,
                         {number: (level,) for number in self.undimmed})
        if keep_dimmer:
            self.put_light(values, masks, shown)
        else:
            _put(self.dimmers, values, masks, 255 * level * shown.light)
        for universe, channel, value in self.shutters:
            _views(values, masks, universe)
            values[universe][channel] = value
            masks[universe][channel] = 1


_NO_ROWS = np.array([], dtype=np.intp)


def _slots_of(fixture_map) -> Tuple[tuple, ...]:
    """(red, green, blue, DMX value) of each slot of a colour wheel, from
    the definition, else the usual ones."""
    channels = get_channels_by_property(
        fixture_map.fixture_def, fixture_map.mode_name,
        ["ColorMacro", "ColorWheel", "Colour"])
    slots = color_slots(channels, fixture_map.fixture_def)
    return tuple(tuple(s[:4]) for s in slots) or tuple(WHEEL_COLORS)


def lane_look_plan(config, fixtures, fixture_maps,
                   kept: Optional[LookPlan] = None) -> LookPlan:
    """The plan for the colour blocks of a lane, ``fixtures`` from left to
    right; ``kept`` when it still fits."""
    grid = lane_surface(config, fixtures)
    if kept is not None and kept.grid is grid \
            and kept.fixture_maps is fixture_maps:
        return kept
    return LookPlan(grid, fixtures, fixture_maps)


def _put(table: _Table, values, masks, amounts: np.ndarray,
         chosen: Optional[np.ndarray] = None) -> None:
    """One amount for each row (those ``chosen``), rounded half up."""
    amounts = np.clip(np.floor(amounts + 0.5), 0, 255)
    for universe, rows in table.universes.items():
        if chosen is not None:
            rows = rows[chosen[rows]]
        view, mask = _views(values, masks, universe)
        channels = table.channels[rows]
        view[channels] = amounts[rows]
        mask[channels] = 1


def _views(values, masks, universe):
    if universe not in values:
        values[universe] = bytearray(512)
        masks[universe] = bytearray(512)
    return (np.frombuffer(values[universe], dtype=np.uint8),
            np.frombuffer(masks[universe], dtype=np.uint8))
