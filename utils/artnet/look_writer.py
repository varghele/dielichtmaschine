"""Writes a look (effects/looks.py) into DMX: every pixel of a group on its
own (docs/matrix-plan.md, stage 3).

Where a pixel has red, green and blue, the brightness is in its colour and
the dimmers carry the level of the group. Everything else (colour wheels,
CMY, plain dimmers) gets its brightness on the dimmer. Lamps without any
colour cannot show a change between two, so they show the look in one:
light and dark.

The addresses are worked out once in a ``LookPlan``; a frame is then a few
array operations, however many pixels there are.
"""
from __future__ import annotations

from typing import Dict, List, Optional

import numpy as np

from effects.looks import Places, hue_to_rgb, look_colours

from .dmx_manager import channel_map_of, rgb_to_color_wheel

_DARK = ("amber_channels", "uv_channels", "lime_channels")
_WHITE = (255, 255, 255)
_EMITTERS = ("red_channels", "green_channels", "blue_channels",
             "white_channels", "cyan_channels", "magenta_channels",
             "yellow_channels", *_DARK)


class _Targets:
    """Channels and the cell each one follows, by universe."""

    def __init__(self):
        self._lists: Dict[int, tuple] = {}
        self.arrays: List[tuple] = []

    def add(self, fixture_map, offsets, cell: int) -> None:
        channels, cells = self._lists.setdefault(fixture_map.universe,
                                                 ([], []))
        for offset in offsets:
            _, channel = fixture_map.get_absolute_address(offset)
            if 0 <= channel < 512:
                channels.append(channel)
                cells.append(cell)

    def close(self) -> None:
        self.arrays = [(universe, np.array(channels), np.array(cells))
                       for universe, (channels, cells) in self._lists.items()
                       if channels]


class LookPlan:
    """The channels of a group for looks, for one grid and one set of
    channel maps."""

    def __init__(self, grid, fixtures, fixture_maps):
        self.grid = grid
        self.fixture_maps = fixture_maps
        self.places = Places.of(grid)
        self.red, self.green, self.blue = (_Targets() for _ in range(3))
        self.white = _Targets()         # beside red, green and blue
        self.white_only = _Targets()
        self.cmy = tuple(_Targets() for _ in range(3))
        self.wheel = _Targets()
        self.dark = _Targets()
        self.master = _Targets()        # dimmers with the level only
        self.dimmer = _Targets()        # dimmers with the brightness too
        self.plain = _Targets()         # the same, of lamps without colour
        self.shutters: List[tuple] = []     # (universe, channel, value)
        self._undimmed = set()          # cells without any dimmer

        cells_of: Dict[int, List[int]] = {}
        for index, cell in enumerate(grid.cells):
            cells_of.setdefault(cell.fixture, []).append(index)
        for number, fixture in enumerate(fixtures):
            fixture_map = channel_map_of(fixture_maps, fixture)
            if fixture_map is not None and number in cells_of:
                self._add(fixture_map, cells_of[number])
        for targets in vars(self).values():
            for one in targets if isinstance(targets, tuple) else (targets,):
                if isinstance(one, _Targets):
                    one.close()

    def _add(self, fm, cells: List[int]) -> None:
        middle = cells[len(cells) // 2]
        owner = {offset: index for index in cells
                 for offset in self.grid.cells[index].channels}

        def add(targets, offsets):
            # A channel no pixel owns belongs to the whole fixture.
            for offset in offsets:
                targets.add(fm, (offset,), owner.get(offset, middle))

        rgb = bool(fm.red_channels or fm.green_channels or fm.blue_channels)
        add(self.red, fm.red_channels)
        add(self.green, fm.green_channels)
        add(self.blue, fm.blue_channels)
        for targets, offsets in zip(self.cmy, (
                fm.cyan_channels, fm.magenta_channels, fm.yellow_channels)):
            add(targets, offsets)
        for attribute in _DARK:
            add(self.dark, getattr(fm, attribute))
        # The lists of the wheel and of the dimmers also have every channel
        # of the groups Colour and Intensity, which can be plain colours.
        emitters = {o for name in _EMITTERS for o in getattr(fm, name)}
        dimmers = [o for o in fm.dimmer_channels if o not in emitters]
        wheel = [o for o in fm.color_wheel_channels
                 if o not in emitters and o not in dimmers]
        coloured = rgb or fm.cyan_channels or fm.magenta_channels \
            or fm.yellow_channels or wheel
        # White and nothing else: the only light there is.
        add(self.white if coloured else self.white_only, fm.white_channels)
        if not rgb:
            add(self.wheel, wheel)
        in_colour = rgb or (fm.white_channels and not coloured)
        if in_colour:
            add(self.master, dimmers)
        else:
            own = [o for o in dimmers if o in owner]
            # With a dimmer for each pixel, one for all of them is a master.
            for offset in dimmers:
                add(self.master if own and offset not in owner
                    else self.dimmer if coloured else self.plain, (offset,))
        for offset, value in fm.shutter_open.items():
            _, channel = fm.get_absolute_address(offset)
            if 0 <= channel < 512:
                self.shutters.append((fm.universe, channel, value))

        # Without any dimmer the level goes into the colour.
        if not dimmers:
            self._undimmed.update(cells)

    def write(self, values, masks, look: str, beat: float, first,
              second=None, level: float = 1.0, full: bool = False,
              keep_dimmer: bool = False, hue_from: Optional[float] = None
              ) -> None:
        """One frame into ``values`` / ``masks`` (universe -> bytearray).

        ``full``: every pixel bright (a held FLASH). ``keep_dimmer``: a
        dimmer pattern already runs in ``values``; the look goes on top.
        ``hue_from``: a rainbow from this hue across instead of the two
        colours."""
        if not self.grid.cells:
            return
        light, colour = look_colours(look, self.places, beat, first, second)
        if hue_from is not None:
            colour = 255 * hue_to_rgb((hue_from + self.places.u) % 1.0)
        plain = light
        if second is not None and (self.plain.arrays
                                   or self.white_only.arrays):
            plain, _ = look_colours(look, self.places, beat, first)
        if full:
            light = plain = np.ones_like(light)
        dimmed = np.ones_like(light)
        dimmed[list(self._undimmed)] = level
        scale = light * dimmed
        shown = colour * scale[:, None]
        is_white = np.all(np.round(colour) == _WHITE, axis=1)

        def put(targets, per_cell):
            for universe, channels, cells in targets.arrays:
                view, mask = _views(values, masks, universe)
                view[channels] = np.clip(np.round(per_cell[cells]), 0, 255)
                mask[channels] = 1

        put(self.red, shown[:, 0])
        put(self.green, shown[:, 1])
        put(self.blue, shown[:, 2])
        put(self.white, 255 * is_white * scale)
        put(self.white_only, 255 * plain * dimmed)
        for part, targets in enumerate(self.cmy):
            put(targets, 255 - colour[:, part])
        put(self.dark, np.zeros_like(scale))
        if self.wheel.arrays:
            put(self.wheel, self._wheel_slots(colour, first, second))
        if keep_dimmer:
            for targets, amount in ((self.dimmer, light),
                                    (self.plain, plain)):
                for universe, channels, cells in targets.arrays:
                    view, mask = _views(values, masks, universe)
                    view[channels] = np.round(view[channels] * amount[cells])
                    mask[channels] = 1
        else:
            put(self.master, np.full_like(light, 255 * level))
            put(self.dimmer, 255 * level * light)
            put(self.plain, 255 * level * plain)
        for universe, channel, value in self.shutters:
            _views(values, masks, universe)
            values[universe][channel] = value
            masks[universe][channel] = 1

    def _wheel_slots(self, colour, first, second):
        """The slot nearest to each cell's colour. A mix is one of its two
        colours, or the wheel would turn through all that lie between."""
        slots = np.zeros(len(colour))
        for cell in {int(c) for _u, _ch, cells in self.wheel.arrays
                     for c in cells}:
            shown = colour[cell]
            if second is not None:
                ends = np.array((first, second), dtype=float)
                gaps = np.abs(ends - shown).sum(axis=1)
                if np.isclose(gaps.sum(), np.abs(ends[0] - ends[1]).sum()):
                    shown = ends[gaps.argmin()]
            slots[cell] = rgb_to_color_wheel(*shown.tolist())
        return slots


def _views(values, masks, universe):
    if universe not in values:
        values[universe] = bytearray(512)
        masks[universe] = bytearray(512)
    return (np.frombuffer(values[universe], dtype=np.uint8),
            np.frombuffer(masks[universe], dtype=np.uint8))
