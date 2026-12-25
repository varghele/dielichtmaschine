"""Where the light comes from, as arrays: the song, Auto mode, the Live tab,
and any other layer of the output (pause look, pre-flight).

Each source belongs to one of the arbiter's layers and reads its state; only
its ``render`` is replaced. An error here ends the table for now, see
utils/artnet/light_engine.py."""
from __future__ import annotations

import logging
import time
from types import SimpleNamespace
from typing import NamedTuple, Optional

import numpy as np

from config.models import audible_lanes
from effects.timing import get_bpm
from utils.artnet.dmx_manager import MAX_AIM_STEP_S
from utils.artnet.live_layer import LiveBuskLayer
from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK
from utils.timeline_sampling import SUBLANE_ATTRS

from .busk import Busk
from .heads import split16
from .lanes import TYPES, Lane, LaneSet, blocks_of, state_of

logger = logging.getLogger(__name__)

#: A layer that stands still is asked again after so long.
STILL_S = 0.25
#: The locks are held for so long when it works ahead.
SLICE_S = 0.002
#: Time in each frame to look for changes nobody reported.
WATCH_S = 0.0002


class Layer(NamedTuple):
    """``poses``: the tracks (utils/pan_track) of the lamps ``known``."""
    values: np.ndarray
    claims: np.ndarray
    poses: Optional[np.ndarray] = None
    known: Optional[np.ndarray] = None


class Source:
    """A layer as it is: rendered by itself, then turned into arrays."""

    #: What a layer that stands still depends on.
    _SETTINGS = ("_look", "_drive_state", "_rgb_step", "_special_step",
                 "_focus", "_zoom")

    def __init__(self, rig, layer):
        self.rig, self.of = rig, layer
        self._frame = self._references = self._layer = None
        self._asked = None

    def layer(self, now: float) -> Optional[Layer]:
        settings = [getattr(self.of, name) for name in self._SETTINGS
                    if hasattr(self.of, name)]
        if not settings:
            return self._rendered(now)
        settings = [dict(v) if isinstance(v, dict) else
                    (v, dict(vars(v))) if hasattr(v, "__dict__") else v
                    for v in settings]
        if self._asked is None or self._asked[0] != settings \
                or not 0 <= now - self._asked[1] < STILL_S:
            self._asked = settings, now, self._rendered(now)
        return self._asked[2]

    def _rendered(self, now):
        frame = self.of.render(now) or {}
        ask = getattr(self.of, "pan_references", None)
        references = dict(ask() or {}) if ask is not None else {}
        if frame != self._frame or references != self._references:
            self._frame = {u: (bytes(v), bytes(m))
                           for u, (v, m) in frame.items()}
            self._references = references
            self._layer = self._as_arrays(frame, references) if frame \
                else None
        return self._layer

    def _as_arrays(self, frame, references) -> Layer:
        values, claims = self.rig.arrays(frame)
        poses = known = None
        if references:
            poses = np.zeros((len(self.rig.lamps), 2))
            known = np.zeros(len(poses), bool)
            for n, key in enumerate(self.rig.maps):
                if references.get(key) is not None:
                    poses[n], known[n] = references[key], True
        return Layer(values, claims, poses, known)

    def stage_changed(self) -> None:
        """Somebody told of a change on the stage."""
        self._asked = None

    # Its layer keeps what goes on when another table or its own ``render``
    # is next. From the output's thread, like ``layer``.

    def hand_over(self) -> None:
        """Leave it with the layer."""

    def take_over(self, before=None) -> None:
        """Go on from there. ``before``: the source of the same layer in the
        table that made the last frame."""

    def give_back(self) -> None:
        """Its own ``render`` makes the next frame."""
        self.hand_over()

    # What only some have.

    def fixtures_moved(self, fixtures) -> None:
        """They hang somewhere else or in another way."""

    def blocks_changed(self, lane) -> None:
        pass

    def prepare(self, until) -> bool:
        return True


class SpeedLimit:
    """DMXManager._limit_movement_speed for all heads."""

    def __init__(self, rig):
        self._ranges = rig.ranges.reshape(-1)
        self._coarse, self._fine = [], []
        where, axis_of, byte = [], [], []
        for lamp in rig.lamps:
            for name in ("pan", "tilt"):
                coarse = getattr(lamp, f"{name}_channels")
                fine = getattr(lamp, f"{name}_fine_channels")
                self._coarse.append(rig.at(lamp, coarse[0]) if coarse else -1)
                self._fine.append(rig.at(lamp, fine[0]) if fine else -1)
                for part, offsets in enumerate((coarse, fine)):
                    for address in rig.all_at(lamp, offsets):
                        where.append(address)
                        axis_of.append(len(self._coarse) - 1)
                        byte.append(part)
        self._coarse, self._fine = np.array(self._coarse, int), \
            np.array(self._fine, int)
        self._where, self._axis, self._byte = (
            np.array(c, int) for c in (where, axis_of, byte))
        self._before = np.full(len(self._coarse), np.nan)
        self._at = None
        #: The names of the lamps, as in DMXManager._prev_aim.
        self._names = [(name, axis) for name in rig.maps
                       for axis in ("pan", "tilt")]

    def apply(self, values, claims, speed: float, now: float):
        """``values`` changed in place; ``now`` as update_dmx gets it."""
        elapsed = 0.0 if self._at is None else now - self._at
        self._at = now
        elapsed = max(0.0, min(MAX_AIM_STEP_S, elapsed))
        driven = (self._coarse >= 0) & claims[self._coarse]
        target = values[self._coarse] + np.where(
            self._fine >= 0, values[self._fine] / 256.0, 0.0)
        before = np.where(np.isnan(self._before), target, self._before)
        step = speed * elapsed * 255.0 / self._ranges
        value = np.maximum(before - step, np.minimum(before + step, target))
        self._before = np.where(driven, value, np.nan)
        both = split16(np.where(driven, value, 0.0))
        write = driven[self._axis]
        axis, byte = self._axis[write], self._byte[write]
        values[self._where[write]] = np.where(
            byte == 0, both[axis] >> 8, both[axis] & 255)

    def reset(self) -> None:
        self._before[:] = np.nan
        self._at = None

    def hand_over(self, manager) -> None:
        manager._prev_aim = {
            name: value for name, value
            in zip(self._names, self._before.tolist()) if value == value}
        manager._prev_aim_time = self._at

    def take_over(self, manager) -> None:
        aims = manager._prev_aim
        self._before = np.array([aims.get(name, np.nan)
                                 for name in self._names], float)
        self._at = manager._prev_aim_time


class _Lanes(Source):
    """What the song and Auto mode have in common: a DMXManager."""

    def __init__(self, rig, layer, held=False):
        super().__init__(rig, layer)
        self.manager = layer.dmx_manager
        self.lanes = LaneSet(rig, self._bpm_at, held=held)
        self.limit = SpeedLimit(rig)
        self._planes = self._program = None

    def hand_over(self) -> None:
        self.limit.hand_over(self.manager)

    def take_over(self, before=None) -> None:
        self.limit.take_over(self.manager)

    def _bpm_at(self, at):
        return get_bpm(self.manager.song_structure, at)

    def _take_planes(self) -> None:
        planes = self.manager._stage_planes
        if planes is not self._planes:
            self._planes = planes
            if planes != self.lanes.planes:
                self.lanes.planes = dict(planes or {})
                self.lanes.forget(
                    movements=lambda block: block.target_plane_name)

    def fixtures_moved(self, fixtures) -> None:
        self.lanes.forget(fixtures)

    def _run(self, at: float) -> Layer:
        times, bpms = np.array([at], float), np.array([self._bpm_at(at)])
        program = self._program = self.lanes.program_at(times)
        values, claims, moving = program.run(times, bpms)
        speed = self.manager._max_pan_tilt_speed
        if speed > 0:
            self.limit.apply(values, claims, speed, at)
        else:
            self.limit.reset()
        if moving is None:
            return Layer(values, claims)
        row = program.reference_row
        poses, known = moving
        return Layer(values, claims, poses[row], (row >= 0) & known[row])


def same_patch(maps, others) -> bool:
    """Whether both have the same lamps on the same channels."""
    return [*maps] == [*others] and all(
        a.fixture is b.fixture and a.universe == b.universe
        and a.base_address == b.base_address and a.mode_name == b.mode_name
        for a, b in zip(maps.values(), others.values()))


class TimelineSource(_Lanes):
    """The song (ShowsArtNetController). Lanes, targets, mutes, marks and the
    tempo are looked at in every frame, TIMELINE_EDIT_LOCK tells of edited
    blocks. A few blocks are compared with what was calculated in every frame,
    so a change nobody told of is found too, only later."""

    def __init__(self, rig, player):
        super().__init__(rig, player)
        self._edits = TIMELINE_EDIT_LOCK.edits
        self._heard = None
        self._shown = []                # the lane of each number
        self._held = self._held_for = None
        self._spots = self._parts = None
        self._running = self._all = None
        #: Changes found that nobody told of.
        self.repaired = 0

    # -- what plays ----------------------------------------------------------

    def _sync(self) -> None:
        player = self.of
        lanes = [(lane, tuple(lane.fixture_targets or ()), lane.light_blocks)
                 for lane in audible_lanes(player.light_lanes)]
        heard = [(id(lane), targets, id(blocks))
                 for lane, targets, blocks in lanes]
        if heard != self._heard:
            self._shown, found = [], []
            for lane, _, blocks in lanes:
                fixtures, _ = player._get_resolved_fixtures_cached(lane)
                if fixtures:
                    self._shown.append(lane)
                    found.append(Lane(fixtures, blocks))
            self.lanes.set_lanes(found)
            self._heard = heard
            self._running = self._all = None
        self._take_planes()
        self._look_at_stage()
        self._look_at_edits()

    def _look_at_edits(self) -> None:
        before, self._edits = self._edits, TIMELINE_EDIT_LOCK.edits
        if before == self._edits:
            return
        lanes = TIMELINE_EDIT_LOCK.edited_since(before)
        if lanes is None:           # any of them: compare every block
            for number in {n for n in self._walk_all() if n is not None}:
                self.blocks_changed(self._shown[number])
        else:
            for lane in lanes:
                self.blocks_changed(lane)

    def take_over(self, before=None) -> None:
        """A paused song keeps its light, also after edits."""
        super().take_over(before)
        if before is not None and before.rig.universes == self.rig.universes \
                and same_patch(before.rig.maps, self.rig.maps):
            self._held, self._held_for = before._held, before._held_for

    def give_back(self) -> None:
        super().give_back()
        player = self.of
        with player._render_lock:
            if player._state != "paused":
                return
            # Its own render only repeats the last frame it made.
            held = self._held
            if held is None or self._held_for is not player._last_frames:
                player._last_frames = player._render_frames()
                return
            values, claims = (self.rig.universes_of(part.astype(np.uint8))
                              for part in (held.values, held.claims))
            player._last_frames = {u: (values[u], claims[u]) for u in values}
            player._last_pan_refs = {} if held.poses is None else {
                name: tuple(held.poses[n].tolist())
                for n, name in enumerate(self.rig.maps) if held.known[n]}

    def _look_at_stage(self) -> None:
        spots = {name: (s.x, s.y, s.z)
                 for name, s in tuple(self.rig.config.spots.items())}
        structure = self.manager.song_structure
        parts = [(p.bpm, p.transition, p.start_time, p.duration)
                 for p in tuple(structure.parts)] if structure else None
        if self._spots is not None and spots != self._spots:
            moved = {name for name in {*spots, *self._spots}
                     if spots.get(name) != self._spots.get(name)}
            self.lanes.forget(
                movements=lambda block: block.target_spot_name in moved)
        if self._spots is not None and parts != self._parts:
            self.lanes.forget(movements=lambda block: True)
        self._spots, self._parts = spots, parts

    def blocks_changed(self, lane) -> None:
        for number, shown in enumerate(self._shown):
            if lane is None or shown is lane:
                self.lanes.update_lane(number)
                self._running = self._all = None

    # -- changes nobody told of ----------------------------------------------

    def _watch(self) -> None:
        for name, walk in (("_running", self._walk_running),
                           ("_all", self._walk_all)):
            until = time.perf_counter() + WATCH_S / 2
            while time.perf_counter() < until:
                if getattr(self, name) is None:
                    setattr(self, name, walk())
                wrong = next(getattr(self, name), "end")
                if wrong == "end":
                    setattr(self, name, None)
                    break
                if wrong is not None:
                    self.repaired += 1
                    logger.debug("frame table: a block changed and nobody "
                                 "told of it")
                    self.blocks_changed(self._shown[wrong])
                    break

    def _walk_running(self):
        """The number of a lane with a block that is not what it was; None
        for each block that is."""
        lanes, at = self.lanes, self.of.current_time
        for row in np.flatnonzero((lanes.start <= at) & (at < lanes.end)) \
                .tolist():
            stack, place = lanes.all[lanes.stack_of[row]], lanes.position[row]
            same = state_of(stack.blocks[place]) == stack.states[place]
            yield None if same else lanes.lanes.index(stack.lane)

    def _walk_all(self):
        for number, (lane, stacks) in enumerate(zip(self.lanes.lanes,
                                                    self.lanes.stacks)):
            for attr, stack in zip(TYPES, stacks):
                now = {id(b) for b in blocks_of(lane, attr)}
                known = set(map(id, stack.blocks)) if stack else set()
                yield None if now == known else number
                for block, state in zip(stack.blocks, stack.states) \
                        if stack else ():
                    yield None if state_of(block) == state else number

    # -- a frame -------------------------------------------------------------

    def layer(self, now):
        """As ShowsArtNetController.render."""
        player = self.of
        with player._render_lock:
            if player._state == "stopped":
                self._held = None
                return None
            if player._state == "paused":
                # A new list of frames: it holds another moment.
                if self._held is None \
                        or self._held_for is not player._last_frames:
                    self._held = self._paused()
                    self._held_for = player._last_frames
                return self._held
            if player._position_callback:
                try:
                    player.current_time = player._position_callback()
                except Exception:
                    logger.debug("no position", exc_info=True)
            self._held = self._at(player.current_time)
            self._held_for = player._last_frames
            return self._held

    def _paused(self) -> Layer:
        """What the player made itself for this moment, unless that was for
        lamps this table does not know."""
        player, frames = self.of, self.of._last_frames
        if frames and same_patch(player.dmx_manager.fixture_maps,
                                 self.rig.maps) \
                and set(frames) <= set(self.rig.universes):
            return self._as_arrays(frames, player._last_pan_refs)
        return self._at(player.current_time)

    def _at(self, at) -> Layer:
        with TIMELINE_EDIT_LOCK.reading():
            self._sync()
            self._watch()
            return self._run(at)

    def prepare(self, until) -> bool:
        """The states that come next, while there is time. The locks are
        taken for a moment each: another table may be playing."""
        while not until():
            end = time.perf_counter() + SLICE_S

            def pause():
                return time.perf_counter() > end or until()
            with self.of._render_lock, TIMELINE_EDIT_LOCK.reading():
                self._sync()
                now = self.of.current_time
                if (self._program is None or self._program.draw_ahead(pause)) \
                        and self.lanes.draw_next(now, pause) \
                        and self.lanes.prepare(now, pause):
                    return True
            time.sleep(0)
        return False


class AutoSource(_Lanes):
    """Auto mode (AutoDMXController): the blocks its engine started run until
    it ends them."""

    def __init__(self, rig, auto):
        super().__init__(rig, auto, held=True)
        self._playing, self._made = None, {}

    def layer(self, now):
        auto = self.of
        if not auto._running:
            return None
        if auto._engine:
            auto._engine.tick(now)
        playing = {}
        # Copied first: FILL NOW ends blocks from the UI thread.
        for active in [dict(a) for a in list(
                self.manager.active_blocks.values())]:
            blocks = []
            for name, (fixtures, layers, _) in active.items():
                if len(layers) != 1 or layers[0][1] < 1.0:
                    raise ValueError("Auto mode fades a block")
                blocks.append((id(fixtures), name, id(layers[0][0])))
            if blocks:
                playing[tuple(blocks)] = active
        if [*playing] != self._playing:
            self._playing = [*playing]
            # The movement changes more often than the light: what plays on
            # keeps its lane. ``active`` stays with it, for the ids above.
            self._made = {
                blocks: self._made.get(blocks)
                or (active, self._lanes_of(active))
                for blocks, active in playing.items()}
            self.lanes.set_lanes(
                [lane for _, lanes in self._made.values() for lane in lanes])
        self._take_planes()
        layer = self._run(now)
        auto.submasters.apply(layer.values, self.rig.place, self.rig.maps,
                              playing.values())
        return layer

    @staticmethod
    def _lanes_of(active):
        """One lane for its blocks, or more when they have other lamps."""
        found = []
        for attr, name in SUBLANE_ATTRS.items():
            if name not in active:
                continue
            fixtures, layers, _ = active[name]
            if not found or found[-1][0] != [*map(id, fixtures)]:
                found.append(([*map(id, fixtures)], fixtures,
                              SimpleNamespace()))
            setattr(found[-1][2], attr, [layers[0][0]])
        return [Lane(fixtures, [blocks]) for _, fixtures, blocks in found]


class LiveSource(Source):
    """The Live tab (LiveBuskLayer)."""

    def __init__(self, rig, live):
        super().__init__(rig, live)
        self.busk = Busk(rig, live)

    def layer(self, now):
        found = self.busk.frame(now)
        return found and Layer(*found)

    def fixtures_moved(self, fixtures) -> None:
        self.busk.lanes.forget(fixtures)

    def prepare(self, until) -> bool:
        return self.busk.prepare(until)


def source_of(rig, layer) -> Source:
    if isinstance(layer, LiveBuskLayer):
        kind = LiveSource
    elif hasattr(layer, "light_lanes"):
        kind = TimelineSource
    elif hasattr(layer, "dmx_manager") and hasattr(layer, "set_engine"):
        kind = AutoSource
    else:
        kind = Source
    return kind(rig, layer)
