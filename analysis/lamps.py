"""What one lamp shows, from its DMX values.

A lamp is one or more cells (the pixels of a bar, the lamps of a sunstrip).
Each has a colour from 0 to 1 with every dimmer already in it: a bar
without a dimmer channel is as bright as its colours. The strongest colour
counts as the brightness, so full blue is as bright as full white."""

from dataclasses import dataclass, field
from typing import Dict, Optional

import numpy as np

from utils.fixture_capabilities import (CellArray, ColorMixingMode,
                                        MultiHead,
                                        get_capabilities_for_fixture)

#: How the extra colours look, as in the 3D view (lime is not drawn there).
_COLOURS = {"red": (1, 0, 0), "green": (0, 1, 0), "blue": (0, 0, 1),
            "white": (1, 1, 1), "amber": (1, .75, 0), "uv": (.5, 0, 1),
            "lime": (.7, 1, 0)}
_ADDED = tuple(_COLOURS)
_FILTERS = ("cyan", "magenta", "yellow")
#: Where a lamp rests that nothing moves (DMXManager's safe idle state).
_CENTRE = 127

#: Ability -> the channel lists of FixtureChannelMap it stands for.
ABILITIES = {
    "movement": ("pan_channels", "tilt_channels"),
    "colour": ("red_channels", "green_channels", "blue_channels",
               "amber_channels", "cyan_channels", "magenta_channels",
               "yellow_channels", "uv_channels", "lime_channels",
               "color_wheel_channels"),
    "gobo": ("gobo_channels",), "prism": ("prism_channels",),
    "focus": ("focus_channels",), "zoom": ("zoom_channels",)}


@dataclass
class Lamp:
    rgb: np.ndarray                     # (frames, cells, 3), 0 to 1
    pan: Optional[np.ndarray] = None    # degrees from the centre
    tilt: Optional[np.ndarray] = None
    abilities: Dict[str, bool] = field(default_factory=dict)  # -> used


def lamp_light(fixture, fixture_map, values: np.ndarray) -> Optional[Lamp]:
    """``values`` are the frames of the fixture's universe. None for a
    lamp whose light cannot be told: no definition, or no channel for it."""
    if fixture_map is None:
        return None
    able = get_capabilities_for_fixture(fixture)

    def channel(offset) -> np.ndarray:
        address = fixture_map.base_address + (-1 if offset is None else offset)
        if offset is None or not 0 <= address < 512:
            return np.zeros(len(values), np.float32)
        return values[:, address].astype(np.float32) / 255

    cells = _cells(fixture_map, able)
    if not cells:
        return None
    wheel = _wheel_colours(able.color_wheel)
    spot = None if wheel is None else wheel[np.rint(
        channel(able.color_wheel.channel) * 255).astype(int)]
    rest = None if wheel is None else wheel[0]
    rgb = np.stack([_cell(channel, *cell, spot, rest) for cell in cells],
                   axis=1)
    rgb *= _open(channel, fixture_map, cells)[:, None, None]
    lamp = Lamp(rgb)
    moves = able.movement
    if moves is not None:
        lamp.pan, lamp.tilt = (
            ((channel(coarse) * 256 + channel(fine)) * 255 / 65535 - .5)
            * degrees for coarse, fine, degrees in (
                (moves.pan_channel, moves.pan_fine_channel,
                 moves.pan_max_deg),
                (moves.tilt_channel, moves.tilt_fine_channel,
                 moves.tilt_max_deg)))
    for name, lists in ABILITIES.items():
        offsets = {o for one in lists for o in getattr(fixture_map, one)}
        if offsets:
            rest = _CENTRE if name == "movement" else 0
            lamp.abilities[name] = any(bool(np.any(
                np.rint(channel(o) * 255) != rest)) for o in offsets)
    return lamp


def _cells(fixture_map, able) -> list:
    """[(channels of the dimmers, {colour: channel})]"""
    emitter = able.emitter
    whole = _mix(able.color_mixing)
    if not whole:
        # Too few colours to call it mixing, such as warm and cold white.
        whole = {name: getattr(fixture_map, f"{name}_channels")[0]
                 for name in _ADDED if getattr(fixture_map,
                                               f"{name}_channels")}
    masters = [] if able.dimmer_channel is None else [able.dimmer_channel]
    if isinstance(emitter, CellArray):
        parts = [({name: getattr(cell, f"{name}_channel")
                   for name in _ADDED
                   if getattr(cell, f"{name}_channel", None) is not None},
                  cell.dimmer_channel) for cell in emitter.cells]
        own = {channel for colours, _dimmer in parts
               for channel in colours.values()}
        if own & set(whole.values()):
            whole = {}
    elif isinstance(emitter, MultiHead):
        parts = [(_mix(head.color_mixing), head.dimmer_channel)
                 for head in emitter.heads]
    else:
        parts = []
    if not parts:
        colour_channels = {
            o for name in (*_ADDED, *_FILTERS)
            for o in getattr(fixture_map, f"{name}_channels")}
        dimmers = [o for o in fixture_map.dimmer_channels
                   if o not in colour_channels]
        if whole:
            parts, masters = [({}, None)], masters or dimmers[:1]
        else:       # a blinder of two lamps has two dimmers
            parts, masters = [({}, dimmer) for dimmer in dimmers], []
    cells = []
    for colours, dimmer in parts:
        dimmers = masters + ([] if dimmer is None or dimmer in masters
                             else [dimmer])
        colours = colours or whole
        if dimmers or colours:
            cells.append((dimmers, colours))
    return cells


def _mix(mixing) -> dict:
    """The channels of a colour mixture that the program can drive."""
    if mixing is None:
        return {}
    names = _FILTERS if mixing.mode is ColorMixingMode.CMY else _ADDED
    return {name: channel for name, channel in mixing.channels.items()
            if name in names}


def _cell(channel, dimmers, colours, spot, rest) -> np.ndarray:
    if "cyan" in colours:
        rgb = np.stack([1 - channel(colours.get(name))
                        for name in _FILTERS], axis=1)
    elif colours:
        rgb = sum(channel(offset)[:, None]
                  * np.array(_COLOURS[name], np.float32)
                  for name, offset in colours.items())
        rgb = np.minimum(rgb, 1)
        if spot is not None and dimmers:
            # A wheel or macro shows while nothing is mixed; its first
            # place means "no function" on a lamp that mixes.
            black = rgb.max(axis=1) == 0
            named = ~np.isnan(spot[:, 0]) & np.any(spot != rest, axis=1)
            rgb = np.where((black & named)[:, None], spot, rgb)
    elif spot is not None:
        rgb = np.where(np.isnan(spot), 1, spot)
    else:
        rgb = np.ones((len(channel(None)), 3), np.float32)
    for dimmer in dimmers:
        rgb = rgb * channel(dimmer)[:, None]
    return rgb.astype(np.float32)


def _wheel_colours(wheel) -> Optional[np.ndarray]:
    """The colour of each of the 256 values, NaN where the definition
    names none (open, or it does not say)."""
    if wheel is None:
        return None
    table = np.full((256, 3), np.nan, np.float32)
    for entry in reversed(wheel.entries):       # the first one wins
        code = entry.hex_color or ""
        try:
            colour = [int(code[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        except ValueError:
            colour = np.nan
        table[entry.dmx_min:entry.dmx_max + 1] = colour
    return table


def _open(channel, fixture_map, cells) -> np.ndarray:
    """1 where every shutter is open. The program only ever opens them;
    another value may be closed or a strobe of the lamp itself."""
    light = {o for dimmers, colours in cells
             for o in (*dimmers, *colours.values())}
    is_open = np.ones(len(channel(None)), bool)
    for offset, value in fixture_map.shutter_open.items():
        if offset not in light:
            is_open &= np.rint(channel(offset) * 255) == value
    return is_open.astype(np.float32)
