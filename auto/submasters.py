"""The submasters of Auto mode on lamps without a dimmer channel.

The renderer puts the intensity of a block on the dimmer channel. Where a lamp
has none, its colour channels are the light and show the colour of the block at
full. So they are scaled here, when the frame is made: after the rounding of
the renderer, else a dark colour would be gone at a low submaster. Both light
calculations use it, AutoDMXController.render and utils/frame_table/sources."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from config.models import ColourBlock
from utils.artnet.arbiter import _COLOUR_CHANNEL_ATTRS
from utils.artnet.dmx_manager import channel_map_of


@dataclass
class SubmasterColour(ColourBlock):
    """The colour of a group whose submaster is not at full."""
    submaster: float = 1.0


class ColourSubmasters:
    """``apply`` for one frame after the other."""

    def __init__(self):
        self._made_for = self._made = None

    def apply(self, values, place, maps, actives) -> None:
        """Scale ``values`` in place: 512 for each universe, the universe u
        from ``512 * place[u]`` on. ``maps``: the channel maps they were made
        with. ``actives``: the running blocks of each lane as in
        DMXManager.active_blocks, in the order they are written."""
        colours = [active.get("colour") for active in actives]
        colours = [(c[0], c[1][0][0]) for c in colours if c]
        if not any(isinstance(b, SubmasterColour) for _, b in colours):
            return
        now = place, [maps, *(b for _, b in colours)]
        before = self._made_for
        if before is None or before[0] != place \
                or [*map(id, before[1])] != [*map(id, now[1])]:
            self._made_for = now
            self._made = self._pixels(maps, place, colours)
        where, submaster, colour = self._made
        if not len(where):
            return
        full = np.where(where >= 0, values[where], 0)
        scaled = np.floor(full * submaster + 0.5)
        # Rounded to nothing, while a dimmer channel at this submaster could
        # still show its lowest step (``full`` is rounded down): that step.
        peak = full.max(axis=1, keepdims=True)
        gone = (scaled.max(axis=1, keepdims=True) == 0) & (peak > 0) \
            & ((peak + 1) * submaster * 255 > colour)
        scaled = np.where(gone & (full == peak), 1, scaled)
        values[where[where >= 0]] = scaled[where >= 0]

    @staticmethod
    def _pixels(maps, place, colours):
        """(channels, submaster, brightest channel of the colour) with a row
        for each pixel; channel -1: it has fewer."""
        lamps = {}
        for fixtures, block in colours:
            for fixture in fixtures:
                lamp = channel_map_of(maps, fixture)
                if lamp is not None and not lamp.dimmer_channels:
                    # In several groups: the last one writes the colour.
                    lamps[id(lamp)] = lamp, block
        rows = []
        for lamp, block in lamps.values():
            if not isinstance(block, SubmasterColour):
                continue
            pixels = {}
            for name in _COLOUR_CHANNEL_ATTRS:
                level = getattr(block, name.removesuffix("_channels"))
                for number, offset in enumerate(getattr(lamp, name)):
                    universe, channel = lamp.get_absolute_address(offset)
                    if 0 <= channel < 512 and universe in place:
                        pixels.setdefault(number, []).append(
                            (512 * place[universe] + channel, level))
            rows += [([c for c, _ in p], block.submaster,
                      max(level for _, level in p)) for p in pixels.values()]
        where = np.full((len(rows), len(_COLOUR_CHANNEL_ATTRS)), -1)
        for row, (channels, _, _) in zip(where, rows):
            row[:len(channels)] = channels
        return (where, np.array([[s] for _, s, _ in rows]),
                np.array([[c] for _, _, c in rows]))
