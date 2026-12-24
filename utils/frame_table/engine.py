"""The engine of trial B for scripts/frame_referee.py:
``--engine utils.frame_table.engine:PreparedEngine``."""
from __future__ import annotations

import time

import numpy as np

from config.models import audible_lanes
from utils.target_resolver import resolve_targets_unique

from . import NotCovered
from .heads import Wire
from .lanes import Lane, LaneSet
from .rig import Rig

#: Longest time for preparing the states of the song before it starts.
PREPARE_S = 5.0
_SONG_BPM = 120.0


class PreparedEngine:
    """Same methods as frame_referee.Today. ``fallback_reason``: None, or why
    the whole project is calculated by today's code."""

    def __init__(self, config, song: str, prepare: bool = True):
        self.config, self.song = config, song
        self.fallback_reason = None
        self._today = None
        try:
            self._build(prepare)
        except NotCovered as reason:
            from scripts.frame_referee import Today
            self.fallback_reason = str(reason)
            self._today = Today(config, song)

    def _build(self, prepare):
        from autogen.spatial import compute_stage_planes
        from timeline.song_structure import SongStructure
        from utils.artnet.arbiter import OutputArbiter
        from utils.fixture_utils import load_fixture_definitions_from_qlc

        config = self.config
        self.structure = SongStructure()
        self.structure.load_from_show_parts(config.songs[self.song].parts)
        self.rig = Rig(config, load_fixture_definitions_from_qlc(
            {(f.manufacturer, f.model) for f in config.fixtures}))
        self.wire = Wire(self.rig)
        # Only asked for the numbers of the universes; it never sends.
        arbiter = OutputArbiter(config, _NoSender())
        arbiter.set_fixture_maps(self.rig.maps)
        self.sent = [(n, arbiter._wire_universe(u))
                     for n, u in enumerate(self.rig.universes)]
        self.sent = [(512 * n, wire) for n, wire in self.sent
                     if wire is not None]
        self.lanes = LaneSet(self.rig, {
            plane.name: plane for plane in compute_stage_planes(config)})
        self.take_lanes()
        self.busk = None
        self.grandmaster, self.dbo, self.blackout = 100, False, False
        self._dimmed = None
        if prepare:
            end = time.perf_counter() + PREPARE_S
            self.lanes.prepare_sparkles()
            self.lanes.prepare(lambda: time.perf_counter() > end)

    # -- the song and its edits ----------------------------------------------

    def take_lanes(self) -> None:
        """All lanes as they are now (a lane added, muted, retargeted)."""
        self._shown = []
        lanes = []
        self._heard = self._lanes_and_targets()
        for lane, targets in self._heard:
            fixtures = resolve_targets_unique(targets, self.config)
            if fixtures:
                self._shown.append(lane)
                lanes.append(Lane(fixtures, lane.light_blocks))
        self.lanes.set_lanes(
            lanes, lambda _lane, at: self.structure.get_bpm_at_time(at))

    def _lanes_and_targets(self):
        return [(lane, list(lane.fixture_targets or []))
                for lane in audible_lanes(
                    self.config.songs[self.song].timeline_data.lanes)]

    def lane_changed(self, lane) -> None:
        """Blocks of one lane changed: only those become new pieces."""
        heard = self._lanes_and_targets()
        if len(heard) != len(self._heard) or any(
                a is not b or now != before for (a, now), (b, before)
                in zip(heard, self._heard)):
            return self.take_lanes()    # it was more than its blocks
        number = next((n for n, one in enumerate(self._shown)
                       if one is lane), None)
        if number is None \
                or self.lanes.lanes[number].light_blocks \
                is not lane.light_blocks:
            self.take_lanes()
        else:
            self.lanes.update_lane(number)

    # -- the interface of the referee ----------------------------------------

    def live(self, **state) -> None:
        if self._today is not None:
            return self._today.live(**state)
        if self.busk is None:
            from .busk import Busk
            self.busk = Busk(self.rig)
        self.busk.change(state)
        now = self.busk.state
        self.grandmaster = max(0, min(100, int(now.grandmaster)))
        self.dbo, self.blackout = now.dbo, now.blackout
        self._dimmed = None
        if self.dbo:
            self._dimmed = self.rig.master
        elif self.blackout:
            lit = np.zeros(self.rig.size, bool)
            for name in now.flash:
                for fixture in self.config.groups[name].fixtures:
                    lamp = self.rig.lamp_of(fixture)
                    if lamp is not None:
                        lit[self.rig.master_channels(
                            self.rig.lamps[lamp])] = True
            self._dimmed = self.rig.master & ~lit

    def frame(self, position, now):
        if self._today is not None:
            return self._today.frame(position, now)
        poses = None
        if position is None:
            merged, claims = self.rig.floor, None
        else:
            bpm = self.structure.get_bpm_at_time(position)
            times = np.array([position], float)
            program = self.lanes.program_at(times)
            merged, claims, poses = program.run(times, np.array([bpm]))
        on_top = self.busk.frame(now) if self.busk is not None else None
        if on_top is not None:
            values, driven = on_top
            if claims is not None:
                values = np.where(self.rig.htp & claims,
                                  np.maximum(values, merged), values)
            merged = np.where(driven, values, merged)
        if self._dimmed is not None:
            merged = np.where(self._dimmed, np.uint8(0), merged)
        if self.grandmaster < 100 and not self.dbo:
            merged = np.where(
                self.rig.master,
                (merged.astype(np.uint16) * self.grandmaster // 100
                 ).astype(np.uint8), merged)
        known = np.zeros(len(self.rig.wire), bool)
        references = None
        if poses is not None and poses[1].any():
            row = program.reference_row[self.rig.wire]
            known = (row >= 0) & poses[1][row]
            if on_top is not None:
                known &= ~driven[self.wire.pan_claim]
            references = poses[0][row]
        sent = self.wire.apply(merged, references, known)
        node, viewer = sent.tobytes(), merged.tobytes()
        return ({wire: node[at:at + 512] for at, wire in self.sent},
                {wire: viewer[at:at + 512] for at, wire in self.sent})

    def fine_pairs(self):
        if self._today is not None:
            return self._today.fine_pairs()
        number = {at // 512: wire for at, wire in self.sent}
        pairs = set()
        for lamp in self.rig.lamps:
            for coarse, fine in (
                    (lamp.pan_channels, lamp.pan_fine_channels),
                    (lamp.tilt_channels, lamp.tilt_fine_channels)):
                for pair in zip(coarse, fine):
                    a, b = (self.rig.at(lamp, o) for o in pair)
                    if min(a, b) >= 0 and a // 512 in number:
                        pairs.add((number[a // 512], a % 512, b % 512))
        return sorted(pairs)

    def close(self) -> None:
        if self._today is not None:
            self._today.close()


class _NoSender:
    target_ip = "127.0.0.1"

    def send_dmx(self, *_args, **_named):
        raise RuntimeError("the trial never sends")

    def close(self):
        pass
