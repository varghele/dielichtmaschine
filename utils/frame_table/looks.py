"""Many looks at once: what LookPlan.sample (utils/artnet/look_writer.py)
says for one, for all that run on the rig. Used by the timeline and the Live
tab."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

from effects.looks import Places, hue_to_rgb, look_picture
from utils.artnet.look_writer import LookPlan

# What a channel shows of its cell.
KINDS = ("red", "green", "blue", "white", "amber", "uv", "lime", "cyan",
         "magenta", "yellow", "white_only", "wheel")
_AT = {name: n for n, name in enumerate(KINDS)}
_OWN = ("white", "amber", "uv", "lime")
_LIGHT = {"master": 0, "dimmer": 1, "plain": 2}
_PLACES = ("u", "v", "row", "col", "nth")


@dataclass(eq=False)
class Look:
    """One look on the pixels of a plan; the names are those of
    LookPlan.sample."""
    plan: LookPlan
    look: str
    first: tuple
    second: Optional[tuple] = None
    own: Optional[dict] = None
    slot: Optional[int] = None
    full: bool = False
    rainbow: bool = False
    content: object = None

    @classmethod
    def of_block(cls, plan, block, content):
        return cls(plan, block.look, (block.red, block.green, block.blue),
                   block.second_color,
                   {kind: getattr(block, kind) for kind in _OWN},
                   block.color_wheel_position
                   if block.color_mode == "Wheel" else None, content=content)


class LookSet:
    """``run`` gives one value for every row of ``plan.colours`` and of
    ``plan.dimmers``, one look after the other."""

    def __init__(self, looks):
        self.looks = looks
        counts = [len(look.plan.grid.cells) for look in looks]
        self._starts = np.cumsum([0, *counts])
        self._count = int(self._starts[-1])
        self._of = np.repeat(np.arange(len(looks)), counts)

        def rows(table, kinds):
            take, starts, at = [], [], 0
            for look, first in zip(looks, self._starts):
                own = getattr(look.plan, table)
                starts.append(at)
                at += len(own.rows)
                take += [(first + r.cell) * len(kinds) + kinds[r.kind]
                         for r in own.rows]
            return np.array(take, int), starts
        self._colours, self.colour_starts = rows("colours", _AT)
        self._lights, self.light_starts = rows("dimmers", _LIGHT)

        def each(value):
            return np.concatenate(
                [np.zeros((0, 3))] + [np.broadcast_to(np.asarray(
                    value(look), float), (count, 3))
                    for look, count in zip(looks, counts)])
        self._first = np.concatenate(
            [np.zeros((0, 3))] + [self._first_of(look) for look in looks])
        self._second = np.concatenate(
            [np.zeros((0, 3))]
            + [np.broadcast_to(np.array(look.second, float), (count, 3))
               if look.second is not None else self._first_of(look)
               for look, count in zip(looks, counts)])
        self._two = each(lambda k: [k.second is not None] * 3)[:, 0] > 0
        self._full = each(lambda k: [k.full] * 3)[:, 0] > 0
        self._rainbow = np.flatnonzero(each(lambda k: [k.rainbow] * 3)[:, 0])
        self._u = np.concatenate(
            [np.zeros(0)] + [look.plan.places.u for look in looks])
        #: White, amber, UV and lime; a look of the Live tab has none.
        self._own = np.array(
            [[look.own[k] if look.own else 0.0 for k in _OWN]
             for look in looks], float).reshape(len(looks), 4)[self._of]
        self._only_white = np.array([look.own is None for look in looks],
                                    bool)[self._of]
        self._clusters = self._cluster(looks, lambda k: k.second is not None)
        self._plain = self._cluster(
            [look for look in looks if look.second is not None and (
                "plain" in look.plan.dimmers.kinds
                or "white_only" in look.plan.colours.kinds)],
            lambda k: False)
        self._find_wheels()

    @staticmethod
    def _first_of(look):
        """The first colour of each cell: lamps without a white emitter mix
        it from the others."""
        first = np.tile(np.array(look.first, float),
                        (len(look.plan.grid.cells), 1))
        if look.own and look.own["white"]:
            first = np.minimum(255, first + np.outer(
                look.plan._without_white, [look.own["white"]] * 3))
        return first

    def _cells(self, look):
        n = self.looks.index(look)
        return np.arange(self._starts[n], self._starts[n + 1])

    def _cluster(self, looks, two):
        """Cells with the same look are one picture; two looks also ask how
        large their grid is. A text or picture is one for itself."""
        found = {}
        for look in looks:
            places = look.plan.places
            key = (look.look, two(look),
                   places.cols if look.look == "roll" else 0,
                   places.rows if look.look == "rain" else 0,
                   None if look.content is None else id(look))
            found.setdefault(key, []).append(look)
        return [(name, both, members[0].content,
                 members[0].plan.places if content else Places(
                     *(np.concatenate([getattr(m.plan.places, part)
                                       for m in members])
                       for part in _PLACES), rows, cols),
                 np.concatenate([self._cells(m) for m in members]))
                for (name, both, cols, rows, content), members
                in found.items()]

    def _find_wheels(self):
        """The slots of the two colours, and the tables for the others."""
        self._wheel_cells, self._tables = [], []
        for look, start in zip(self.looks, self._starts):
            for cells, table in look.plan._wheels:
                self._tables.append((start + cells, table))
                self._wheel_cells.append(start + cells)
        self._slots = np.zeros((self._count, 2))
        for cells, table in self._tables:
            for side, colours in enumerate((self._first, self._second)):
                self._slots[cells, side] = _nearest(colours[cells], table)
        for look, start in zip(self.looks, self._starts):
            if look.slot is not None:
                self._slots[start:start + len(look.plan.grid.cells), 0] = \
                    look.slot

    def run(self, beats, hue_from: float = 0.0):
        """``beats``: where each look is."""
        light, mix = np.empty(self._count), np.empty(self._count)
        own_colours = np.zeros(self._count, bool)
        plain, coloured = None, []
        for name, two, content, places, cells in self._clusters:
            beat = beats[self._of[cells]] if content is None \
                else float(beats[self._of[cells[0]]]) if len(cells) else 0.0
            picture = look_picture(name, places, beat, two, content)
            light[cells], mix[cells] = picture.brightness, picture.mix
            if picture.own_colours:
                own_colours[cells] = True
                coloured.append((cells, picture.rgb if picture.hue is None
                                 else 255 * hue_to_rgb(picture.hue)))
            if picture.plain is not None:
                plain = np.full(self._count, np.nan) if plain is None \
                    else plain
                plain[cells] = picture.plain
        given = None if plain is None else ~np.isnan(plain)
        plain = light.copy() if given is None else np.where(given, plain,
                                                            light)
        for name, _, content, places, cells in self._plain:
            if given is not None and given[cells].any():
                continue
            beat = beats[self._of[cells]] if content is None \
                else float(beats[self._of[cells[0]]])
            plain[cells] = look_picture(name, places, beat, False,
                                        content).brightness
        light[self._full] = plain[self._full] = 1.0

        colour = self._first + mix[:, None] * (self._second - self._first)
        for cells, rgb in coloured:
            colour[cells] = rgb
        if len(self._rainbow):
            own_colours[self._rainbow] = True
            colour[self._rainbow] = 255 * hue_to_rgb(
                (hue_from + self._u[self._rainbow]) % 1.0)

        table = np.zeros((self._count, len(KINDS)))
        table[:, :3] = colour * light[:, None]
        share = np.where(own_colours, 0.0,
                         light * np.where(self._two, 1 - mix, 1.0))
        table[:, 3:7] = self._own * share[:, None]
        table[:, 3] = np.where(
            self._only_white,
            255 * light * (np.round(colour) == 255).all(axis=1), table[:, 3])
        table[:, 7:10] = 255 - colour
        table[:, 10] = 255 * plain
        if self._tables:
            table[:, 11] = np.where(self._two & (mix > 0.5),
                                    self._slots[:, 1], self._slots[:, 0])
            for cells, slots in self._tables:
                if own_colours[cells[0]]:
                    table[cells, 11] = _nearest(colour[cells], slots)
        lights = np.stack([np.ones(self._count), light, plain], axis=1)
        return (table.reshape(-1)[self._colours],
                lights.reshape(-1)[self._lights])


def _nearest(colours, table):
    far = ((colours[:, None, :] - table[:, :3]) ** 2).sum(axis=2)
    return table[far.argmin(axis=1), 3]
