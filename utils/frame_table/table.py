"""The light of the whole rig, one frame at a time."""
from __future__ import annotations

from collections import deque

import numpy as np

from .heads import Wire
from .rig import Rig
from .sources import source_of

#: Fixtures in each frame that are looked at for a new place.
PLACES_PER_FRAME = 8


class FrameTable:
    """For one rig: after a change of its lamps, addresses or groups make a
    new one, with ``before`` the old one, ``prepare`` it for a moment and use
    it from then on. The old one can go on playing meanwhile.

    ``layers``: the layers of the arbiter from the bottom to the top (pause
    look, song or Auto mode, Live tab), None where there is none."""

    def __init__(self, config, fixture_maps, layers=(), before=None,
                 universes=()):
        self.config, self.maps = config, fixture_maps
        self.rig = Rig(config, fixture_maps, universes)
        self.wire = Wire(self.rig)
        self._reports = deque()
        self._look_at = 0
        self._claims = {}
        self.sources = []
        if before is not None:
            self.sources = [source_of(self.rig, s.of, s)
                            for s in before.sources]
        self.set_layers(layers or [s.of for s in self.sources])

    def set_layers(self, layers) -> None:
        """Those that stay keep what they have prepared."""
        known = {id(source.of): source for source in self.sources}
        self.sources = [
            known.get(id(layer)) or source_of(self.rig, layer)
            for layer in layers if layer is not None]

    # -- edits ---------------------------------------------------------------

    # From any thread; they count from the next frame. Nothing has to be told
    # of new, muted or moved lanes, new targets, marks, the tempo and the Live
    # tab. What is forgotten here is found by itself after a second or so.

    def blocks_changed(self, lane=None) -> None:
        """Blocks of this lane (None: of any) were changed, moved, added or
        removed."""
        self._reports.append(lane)

    def stage_changed(self) -> None:
        """Fixtures or marks are somewhere else, or hang in another way."""
        self._look_at = None

    def _take_reports(self) -> None:
        lanes = {}                      # each only once
        while self._reports:
            lane = self._reports.popleft()
            lanes[id(lane)] = lane
        first, count = self._look_at, len(self.rig.fixtures)
        places = range(count) if first is None else range(
            first, min(count, first + PLACES_PER_FRAME))
        self._look_at = places.stop if places.stop < count else 0
        moved = [n for n in places if self.rig.look_again(n)]
        for source in self.sources:
            if first is None:
                source.stage_changed()
            if moved:
                source.fixtures_moved(moved)
            for lane in lanes.values():
                source.blocks_changed(lane)

    # -- a frame -------------------------------------------------------------

    def frame(self, now: float, floor: bool = True, grandmaster: int = 100,
              dbo: bool = False, blackout: bool = False, lit=(), dark=()):
        """({universe: 512 bytes} for the 3D view, the same for the lamps).

        ``floor``: the rig is lit where nobody drives it. ``lit``: fixtures
        the blackout leaves on. ``dark``: universes that stay dark."""
        self._take_reports()
        layers = [self._layer(n, now) for n in range(len(self.sources))]
        merged, poses, known = self._merge(
            [layer for layer in layers if layer is not None], floor)
        self._master(merged, grandmaster, dbo, blackout, lit)
        for universe in dark:
            at = self.rig.place.get(int(universe))
            if at is not None:
                merged[512 * at:512 * at + 512] = 0
        return (self.rig.universes_of(merged),
                self.rig.universes_of(self.wire.apply(merged, poses, known)))

    def _layer(self, number, now):
        try:
            return self.sources[number].layer(now)
        except KeyError:
            # Pre-flight of a venue has universes of its own.
            source = self.sources[number].of
            frame = source.render(now)
            strange = {int(u) for u in frame} - set(self.rig.universes)
            if not strange:
                raise
            self.__init__(self.config, self.maps, before=self,
                          universes=strange | set(self.rig.universes))
            return self.sources[number].layer(now)

    def _merge(self, layers, floor):
        """compose and merge_pan_references of the arbiter."""
        rig, wire = self.rig, self.rig.wire
        merged = rig.floor.copy() if floor \
            else np.zeros(rig.size, np.uint8)
        known = np.zeros(len(wire), bool)
        poses = np.zeros((len(wire), 2))
        below = None
        for layer in layers:
            values, claims = layer.values, layer.claims
            if below is not None:
                values = np.where(rig.htp & below,
                                  np.maximum(values, merged), values)
            np.copyto(merged, values, where=claims)
            below = claims if below is None else below | claims
            won = claims[self.wire.pan_claim]
            known &= ~won
            if layer.known is not None:
                won &= layer.known[wire]
                known |= won
                poses[won] = layer.poses[wire][won]
        return merged, poses, known

    def _master(self, merged, grandmaster, dbo, blackout, lit) -> None:
        master = self.rig.master
        if dbo or blackout:
            dark = master
            if not dbo and lit:
                dark = master.copy()
                for fixture in lit:
                    lamp = self.rig.lamp_of(fixture)
                    if lamp is not None:
                        dark[self.rig.master_channels(
                            self.rig.lamps[lamp])] = False
            merged[dark] = 0
        grandmaster = max(0, min(100, int(grandmaster)))
        if grandmaster < 100:
            merged[master] = merged[master].astype(np.uint16) \
                * grandmaster // 100

    def prepare(self, until) -> bool:
        """Work ahead while ``until()`` is False: after a frame, in the time
        that is left before the next. False: there is more to do."""
        return all([source.prepare(until) for source in self.sources])
