"""The table behind the interface of the referee (scripts/frame_referee.py).

    python scripts/frame_referee.py check REFERENCE \\
        --engine utils.artnet.group_table.engine:TableEngine
"""
from __future__ import annotations

import sys
from types import SimpleNamespace
from typing import Dict, Optional, Tuple

import numpy as np

from config.models import audible_lanes
from utils.artnet.arbiter import OutputArbiter, build_channel_class_masks
from utils.artnet.dmx_manager import DMXManager, channel_map_of
from utils.target_resolver import resolve_targets_unique

from . import moves
from .live import TableBusk, TableLiveEngine
from .program import Clock, Lane, Program
from .rig import RigTable

Universes = Dict[int, bytes]


#: How long another thread may keep Python while a frame is calculated, in
#: seconds. NumPy lets go of Python for every step with more than 500 numbers,
#: some 20 to 80 times a frame, and then waits as long as this to get it back.
#: With Python's own 5 ms a frame beside a busy window took 80 to 350 ms.
TURN_S = 20e-6


class TableEngine:
    #: Why today's code runs instead, None while the table does.
    fallback_reason: Optional[str] = None

    def __init__(self, config, song: str, prepare: bool = True):
        self.config, self.song = config, song
        self.today = None
        self._live: dict = {}
        self._grand, self._dbo, self._blackout, self._lit = 100, False, \
            False, None
        self._prepare = prepare
        from gui.tabs.live_tab import LiveState
        self.state = LiveState()
        self.state.update_from_config(config.groups)
        self._build()

    # -- building -----------------------------------------------------------

    def _build(self) -> None:
        from autogen.spatial import compute_stage_planes
        from gui.tabs.live_tab import COLOUR_SWATCHES
        from riffs.riff_library import RiffLibrary
        from timeline.song_structure import SongStructure
        from utils.artnet.live_engine import (
            LiveGroupEffectsBinder, LiveMovementBinder)
        config = self.config
        song = config.songs[self.song]
        self.structure = SongStructure()
        self.structure.load_from_show_parts(song.parts)
        maps = DMXManager.build_fixture_maps(config)
        self.rig = rig = RigTable(config, maps)
        if rig.problem:
            self._fall_back(rig.problem)
            return
        # Only for its rules: numbers on the wire, floor, masks. It never
        # sends.
        self.rules = OutputArbiter(config, SimpleNamespace(target_ip=""))
        self.rules.set_fixture_maps(maps)
        self.floor = rig.flat_frame(self.rules._floor)[0]
        self.takes_highest = rig.flat(self.rules._htp_masks) > 0
        self.mastered = rig.flat(self.rules._gm_masks) > 0
        self.dark = [rig.place[u] for u in self.rules._dark
                     if u in rig.place]
        self.wires = [(self.rules._wire_universe(u), rig.place[u])
                      for u in rig.universes]
        self.wires = [(w, at) for w, at in self.wires if w is not None]

        self.clock = Clock(self.structure)
        self.timeline = Program(rig, idle=True)
        self.planes = {p.name: p for p in compute_stage_planes(config)}
        self._lanes: Dict[int, Lane] = {}
        self.lanes_changed()
        if self._prepare:
            self.timeline.prepare()

        self.engine = TableLiveEngine(rig)
        if not hasattr(self, "riffs"):
            self.riffs = RiffLibrary().riffs
        self.binders = (
            LiveGroupEffectsBinder(
                self.state, self.engine, lambda: config, self.riffs.get,
                category="intensity", state_attr="intensities",
                record_kind="intensity"),
            LiveMovementBinder(self.state, self.engine, lambda: config))
        self.busk = TableBusk(
            rig, self.state, COLOUR_SWATCHES, self.engine,
            self.binders[1].active_groups, self.binders[0].dimmer_groups)

    def _fall_back(self, reason: str) -> None:
        from scripts.frame_referee import Today
        self.fallback_reason = reason
        self.today = Today(self.config, self.song)
        if self._live:
            self.today.live(**self._live)

    # -- changes ------------------------------------------------------------

    def lanes_changed(self) -> None:
        """Lanes were added, removed, muted or got other targets."""
        lanes = []
        for lane in audible_lanes(
                self.config.songs[self.song].timeline_data.lanes):
            targets = list(lane.fixture_targets or [])
            kept = self._lanes.get(id(lane))
            if kept is None or kept.targets != targets:
                fixtures = resolve_targets_unique(targets, self.config)
                if not fixtures:
                    continue
                kept = Lane(self.timeline, fixtures, lane.light_blocks,
                            self.clock, planes=self.planes)
                kept.targets, kept.source = targets, lane
                self._lanes[id(lane)] = kept
            lanes.append(kept)
        self.timeline.set_lanes(lanes)

    def block_changed(self, lane, *blocks) -> None:
        """Blocks of ``lane`` (its sublane blocks) were edited, added or
        removed. Costs the work for these blocks and the next frame."""
        kept = self._lanes[id(lane)]
        for block in blocks:
            kept.forget(block)
        kept.envelopes = lane.light_blocks
        kept.refresh()
        self.timeline.changed()

    def rig_changed(self) -> None:
        """The patch or a group changed: everything is built again."""
        self.today, self.fallback_reason = None, None
        self._build()
        if self.today is None:
            for binder in self.binders:
                binder.sync()

    # -- the interface ------------------------------------------------------

    def live(self, **state) -> None:
        self._live.update(state)
        if self.today:
            self.today.live(**state)
            return
        for name, value in state.items():
            if not hasattr(self.state, name):
                raise AttributeError(f"the Live tab has no {name!r}")
            setattr(self.state, name, value)
        if self.state.scene:
            self._fall_back("a scene of the Live tab")
            return
        for binder in self.binders:
            binder.sync()
        state = self.state
        self._grand = max(0, min(100, int(state.grandmaster)))
        self._dbo, self._blackout = bool(state.dbo), bool(state.blackout)
        self._lit = None
        if self._blackout and state.flash:
            maps = [channel_map_of(self.rig.maps, f) for g in state.flash
                    for f in self.config.groups[g].fixtures]
            self._lit = self.rig.flat(build_channel_class_masks(
                {i: m for i, m in enumerate(maps) if m})[1]) > 0

    def frame(self, position: Optional[float], now: float
              ) -> Tuple[Universes, Universes]:
        if self.today:
            return self.today.frame(position, now)
        before = sys.getswitchinterval()
        sys.setswitchinterval(TURN_S)
        try:
            return self._frame(position, now)
        finally:
            sys.setswitchinterval(before)

    def _frame(self, position, now) -> Tuple[Universes, Universes]:
        touched = self.busk.render(now)
        count = self.rig.movers.count
        if position is None:
            row = self.floor.copy()
            if touched:
                np.copyto(row, touched[0], where=touched[1])
            pans = tilts = np.full(count, np.nan)
        else:
            self.clock.now = position
            song = self.timeline.render()
            row = song.row.copy()
            pans, tilts = song.references()
            if touched:
                values, claimed = touched
                np.copyto(row, values, where=claimed)
                np.copyto(row, np.maximum(song.row, values),
                          where=claimed & song.mask & self.takes_highest)
                # Who aims from the Live tab has no block to follow.
                pans[claimed[self.rig.movers.read[0]]] = np.nan
        self._masters(row)
        for at in self.dark:
            row[at:at + 512] = 0
        lamps = moves.to_the_lamps(row, self.rig.movers, pans, tilts)
        node, viewer = lamps.tobytes(), row.tobytes()
        return ({w: node[at:at + 512] for w, at in self.wires},
                {w: viewer[at:at + 512] for w, at in self.wires})

    def _masters(self, row) -> None:
        if self._dbo:
            row[self.mastered] = 0
            return
        if self._blackout:
            dark = self.mastered if self._lit is None \
                else self.mastered & ~self._lit
            row[dark] = 0
        if self._grand < 100:
            scaled = (np.arange(256) * self._grand // 100).astype(np.uint8)
            np.copyto(row, scaled[row], where=self.mastered)

    def fine_pairs(self):
        pairs = set()
        for lamp in self.rig.lamps:
            fm = lamp.map
            wire = self.rules._wire_universe(fm.universe)
            for coarse, fine in ((fm.pan_channels, fm.pan_fine_channels),
                                 (fm.tilt_channels, fm.tilt_fine_channels)):
                if wire is not None:
                    pairs.update((wire, fm.base_address + a,
                                  fm.base_address + b)
                                 for a, b in zip(coarse, fine))
        return sorted(pairs)

    def close(self) -> None:
        if self.today:
            self.today.close()
