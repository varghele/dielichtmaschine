"""The light of the whole rig, one frame at a time."""
from __future__ import annotations

import numpy as np

from .heads import Wire
from .rig import Rig
from .sources import source_of

#: Fixtures in each frame that are looked at for a new place.
PLACES_PER_FRAME = 8


class FrameTable:
    """For one rig: after a change of its lamps, addresses or groups make a
    new one, ``prepare`` it for a moment, let it ``follow`` the old one and
    use it from then on. The old one can go on playing until then.

    ``layers``: the layers of the arbiter from the bottom to the top (pause
    look, song or Auto mode, Live tab), None where there is none.
    ``waiting``: one that has no light yet but soon may; it is only
    prepared."""

    def __init__(self, config, fixture_maps, layers=(), waiting=None,
                 universes=()):
        self.config, self.maps = config, fixture_maps
        self._use_rig(Rig(config, fixture_maps, universes))
        self._look_at = 0
        self.set_layers(layers, waiting)

    def _use_rig(self, rig) -> None:
        self.rig, self.wire = rig, Wire(rig)
        self.sources, self._waiting = [], []
        self._layers = None

    def set_layers(self, layers, waiting=None) -> None:
        """Those that stay keep what they have prepared."""
        layers = [layer for layer in layers if layer is not None]
        wanted = [*map(id, layers)], id(waiting)
        if wanted == self._layers:
            return
        known = {id(source.of): source for source in self._all_sources()}

        def source(layer):
            return known.get(id(layer)) or source_of(self.rig, layer)
        self.sources = [*map(source, layers)]
        self._waiting = [] if waiting is None or id(waiting) in wanted[0] \
            else [source(waiting)]
        self._layers = wanted

    def _all_sources(self):
        return self.sources + self._waiting

    def follow(self, before=None) -> None:
        """Go on where ``before`` stopped (None: the layers' own render)."""
        known = {}
        if before is not None:
            for source in before._all_sources():
                source.hand_over()
                known[id(source.of)] = source
        for source in self._all_sources():
            source.take_over(known.get(id(source.of)))

    def give_back(self) -> None:
        """The layers' own render makes the next frame."""
        for source in self._all_sources():
            source.give_back()

    @property
    def outdated(self) -> bool:
        """Something changed that needs a new table."""
        return self.rig.outdated

    # -- edits ---------------------------------------------------------------

    # Nothing has to be told of new, muted or moved lanes, new targets, marks,
    # the tempo and the Live tab; of blocks TIMELINE_EDIT_LOCK tells. What is
    # forgotten is found by itself after a second or so.

    def stage_changed(self) -> None:
        """Fixtures or marks are somewhere else, or hang in another way. From
        any thread, it counts from the next frame."""
        self._look_at = None

    def _take_reports(self) -> None:
        first, count = self._look_at, len(self.rig.fixtures)
        places = range(count) if first is None else range(
            first, min(count, first + PLACES_PER_FRAME))
        self._look_at = places.stop if places.stop < count else 0
        moved = [n for n in places if self.rig.look_again(n)]
        for source in self._all_sources():
            if first is None:
                source.stage_changed()
            if moved:
                source.fixtures_moved(moved)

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
            layers = [s.of for s in self.sources]
            waiting = [s.of for s in self._waiting]
            for each in self._all_sources():
                each.hand_over()
            self._use_rig(Rig(self.config, self.maps,
                              strange | set(self.rig.universes)))
            self.set_layers(layers, *waiting)
            self.follow()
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
        return all([source.prepare(until) for source in self._all_sources()])
