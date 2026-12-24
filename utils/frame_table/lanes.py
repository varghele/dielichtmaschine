"""A set of lanes: the song, or what runs on the Live tab.

1. Every block becomes a PIECE once: the rows to calculate, and for each
   channel it drives a factor and the row it follows. What depends only on
   the lamps and the kind of effect is a LAYOUT and shared between blocks.
2. Which blocks run (and which fade) stays the same for many frames. For
   each such state the pieces are put together into a PROGRAM over the whole
   rig: one list of rows for each effect, one list of channels. Only the lane
   that wins a channel is calculated.
3. A frame is then a handful of array steps, however many lanes there are.
"""
from __future__ import annotations

import bisect
from collections import OrderedDict
from dataclasses import astuple

import numpy as np

from effects.timing import (
    movement_seconds_per_bar, movement_total_cycles, parse_speed)
from utils.artnet.dmx_manager import rgb_to_color_wheel
from utils.matrix_grid import lane_grid, segment_channels
from utils.timeline_sampling import (
    LaneSublanePlan, SUBLANE_ATTRS, clamp_ramps)

from . import heads
from .dimmers import KERNELS, SPARKLES, rows_for
from .rig import COLOURS

SCALE, LERP, SNAP = 0, 1, 2
TYPES = tuple(SUBLANE_ATTRS)
#: Memory for prepared states of the song, in bytes.
PROGRAM_BYTES = 200e6
#: This close to an edge (seconds) rounding decides which side a frame is on.
NEAR = 1e-9


class Lane:
    """``clock``: which of the times given for a frame it follows.
    ``scope``: lanes of another scope do not see its segment levels."""

    def __init__(self, fixtures, light_blocks, clock=0, scope=0, source=None):
        self.fixtures = list(fixtures)
        self.light_blocks = light_blocks
        self.clock = clock
        self.scope = scope
        self.source = source


class Piece:
    """One block for the lamps of its lane."""
    __slots__ = ("block", "kinds", "where", "factor", "follow", "segments",
                 "levels", "lamps", "columns", "shapes", "tracks", "cycles",
                 "speed", "rows", "tail", "sparkles", "cleared")


class _Stack:
    """One sublane of one lane: its blocks bottom up, with their ramps."""

    def __init__(self, lane, number, attr, entries, pieces):
        self.lane, self.number, self.attr = lane, number, attr
        self.entries, self.pieces = entries, pieces


class LaneSet:
    def __init__(self, rig, planes=None, is_song=True):
        self.rig = rig
        self.is_song = is_song
        self.lanes = []
        self.stacks = []                # by lane, then TYPES
        self._pieces = {}               # (blocks, block, lamps) -> (state, Piece)
        self._layouts = {}
        self._programs = OrderedDict()
        self._tracks = {}
        self._number_of_lamps = {}
        self.planes = dict(planes or {})
        #: A state takes about 40 bytes for each channel (measured).
        self.programs_kept = max(8, int(PROGRAM_BYTES / (40 * rig.size)))
        #: Levels of the colour segments after the last frame.
        self.kept = np.ones(rig.segment_count)

    # -- blocks to pieces ----------------------------------------------------

    def set_lanes(self, lanes, bpm_of) -> None:
        """``bpm_of(lane, time)``. Blocks that did not change keep their
        pieces, so this is also how an edit is taken over."""
        self.lanes = list(lanes)
        self._bpm_of = bpm_of
        used, self.stacks = {}, []
        self._new = []
        for number, lane in enumerate(self.lanes):
            self.stacks.append(self._stacks_of(number, lane, used))
        self._pieces = used
        self._finish()

    def update_lane(self, number: int) -> None:
        """Blocks of this lane were changed, added, moved or removed."""
        self._new = []
        used = {}
        self.stacks[number] = self._stacks_of(number, self.lanes[number], used)
        self._pieces = {k: v for k, v in self._pieces.items()
                        if k[0] != id(self.lanes[number].light_blocks)}
        self._pieces.update(used)
        self._finish()

    def _finish(self):
        self._build_tracks(self._new)
        self._programs.clear()
        self._index()

    def _stacks_of(self, number, lane, used):
        stacks = []
        lamps = tuple(map(id, lane.fixtures))
        for attr in TYPES:
            blocks = [sub for envelope in tuple(lane.light_blocks)
                      for sub in tuple(getattr(envelope, attr, None) or ())]
            if not blocks or not lane.fixtures:
                stacks.append(None)
                continue
            entries, pieces = [], []
            for entry in LaneSublanePlan(blocks).entries:
                block = entry.block
                key = id(lane.light_blocks), id(block), lamps
                state = _state(block)
                known = used.get(key) or self._pieces.get(key)
                if known is None or known[0] != state \
                        or known[1].block is not block:
                    piece = getattr(self, f"_{attr[:-1]}")(lane, block)
                    piece.block = block
                    known = state, piece
                    self._new.append((lane, piece))
                used[key] = known
                start, end = block.start_time, block.end_time
                entries.append((start, end, *clamp_ramps(
                    entry.ramp_in, entry.ramp_out, end - start)))
                pieces.append(known[1])
            stacks.append(_Stack(lane, number, attr, entries, pieces))
        return stacks

    def _index(self):
        """All blocks in one table, to find the running ones."""
        rows, self._stack_of, self._all = [], [], []
        for stacks in self.stacks:
            for stack in stacks:
                if stack is None:
                    continue
                for position, entry in enumerate(stack.entries):
                    rows.append((*entry, stack.lane.clock))
                    self._stack_of.append((len(self._all), position))
                self._all.append(stack)
        #: Where the colour can follow a dimmer.
        self.coloured = {s.lane.scope for s in self._all
                         if s.attr == "colour_blocks"}
        table = np.array(rows, float).reshape(len(rows), 5).T
        self._start, self._end, self._in, self._out = table[:4]
        self._clock = table[4].astype(int)
        # Between two of these nothing starts, ends, or changes its fading.
        edges = [self._start, self._end]
        for edge in (self._in, self._in / 2):
            edges.append((self._start + edge)[edge > 0])
        for edge in (self._out, self._out / 2):
            edges.append(np.nextafter(self._end - edge, np.inf)[edge > 0])
        self.edges = np.unique(np.concatenate(edges)).tolist()
        self._epoch = None

    # -- layouts -------------------------------------------------------------

    def _lamps(self, lane, ordered: bool):
        """(place in the lane, fixture, lamp number) of its lamps."""
        key = tuple(map(id, lane.fixtures)), ordered
        found = self._number_of_lamps.get(key)
        if found is None:
            fixtures = sorted(lane.fixtures, key=lambda f: f.x) if ordered \
                else lane.fixtures
            found = fixtures, [
                (n, f, self.rig.lamp_of(f)) for n, f in enumerate(fixtures)
                if self.rig.lamp_of(f) is not None]
            self._number_of_lamps[key] = found
        return found

    def _dimmer_block(self, lane, block):
        key = (tuple(map(id, lane.fixtures)), block.effect_type,
               block.chase_scope, block.phase_offset_per_fixture,
               block.spread, block.spread_mirror, block.spread_blocks)
        layout = self._layouts.get(key)
        if layout is None:
            layout = self._layouts[key] = self._dimmer_layout(lane, block)
        kind, columns, rows, where, value, follow, segments, levels, \
            piece_lamps, cleared = layout
        piece = Piece()
        piece.kinds, piece.columns, piece.rows = kind, columns, rows
        piece.where, piece.follow = where, follow
        piece.factor = np.where(value < 0, block.intensity, value)
        piece.segments, piece.levels = segments, levels
        piece.lamps, piece.cleared = piece_lamps, cleared
        piece.speed = parse_speed(block.effect_speed)
        if kind == "sparkle":
            steps = (block.end_time - block.start_time) \
                / (0.2 / piece.speed)
            piece.sparkles = (columns["row"], int(steps) + 2)
        else:
            piece.sparkles = None
        return piece

    def _dimmer_layout(self, lane, block):
        rig = self.rig
        fixtures, lamps = self._lamps(lane, True)
        grid = lane_grid(rig.config, fixtures, [block])
        described, shown = [], []
        for number, fixture, n in lamps:
            lamp = rig.lamps[n]
            kind = getattr(fixture, "type", "")
            coloured = bool(lamp.red_channels or lamp.white_channels)
            segmented = kind in ("PIXELBAR", "BAR", "SUNSTRIP") and (
                coloured or len(lamp.dimmer_channels) > 1)
            count = rig.segments[n] if coloured else len(lamp.dimmer_channels)
            groups = [lamp.red_channels, lamp.green_channels,
                      lamp.blue_channels, lamp.white_channels] \
                if coloured else [lamp.dimmer_channels]
            offsets = segment_channels(groups, count) if segmented else \
                [()] * max(1, len(lamp.dimmer_channels))
            described.append((number, len(fixtures),
                              count if segmented else None,
                              lamp.fixture.name, offsets))
            shown.append((n, lamp, segmented, coloured,
                          kind in ("PIXELBAR", "BAR")))
        kind, columns, follows = rows_for(block, described, grid)
        flat = block.effect_type in ("static", "strobe") or kind is None
        where, value, follow, segments, levels = [], [], [], [], []

        def write(address, amount, row):
            # Row -1 is always 1; an amount below 0 is the intensity.
            if address >= 0:
                where.append(address)
                value.append(amount)
                follow.append(row)

        for (n, lamp, segmented, coloured, bar), rows in zip(shown, follows):
            dimmers = [rig.at(lamp, o) for o in lamp.dimmer_channels]
            in_colour = (bar if flat else segmented) and coloured
            if in_colour:
                # The master stays up, the colour carries the pattern.
                for address in dimmers:
                    write(address, -1.0, -1)
                first = rig.first_segment[n]
                segments += range(first, first + rig.segments[n])
                levels += rows if len(rows) == rig.segments[n] \
                    else [rows[0]] * rig.segments[n]
            else:
                for number, address in enumerate(dimmers):
                    write(address, -1.0, rows[number] if number < len(rows)
                          else rows[0] if len(rows) == 1 else -1)
            for offset, amount in lamp.shutter_open.items():
                write(rig.at(lamp, offset), float(amount), -1)
        arrays = _last_of_each(np.array(where, int), np.array(value, float),
                               np.array(follow, int))
        size = len(next(iter(columns.values()))) if columns else 0
        return (kind, columns, size, *arrays, np.array(segments, int),
                np.array(levels, int), np.array([s[0] for s in shown], int),
                np.concatenate([_EMPTY, *(
                    rig.first_segment[s[0]]
                    + np.arange(rig.segments[s[0]]) for s in shown)]))

    def _colour_block(self, lane, block):
        key = tuple(map(id, lane.fixtures)), "colour"
        layout = self._layouts.get(key)
        if layout is None:
            layout = self._layouts[key] = self._colour_layout(lane)
        plain, wheel = layout
        where, value, follow = wheel if block.color_mode == "Wheel" else plain
        amounts = [getattr(block, name) for name in COLOURS]
        mixed = amounts[:3]
        if block.white > 0:
            mixed = [min(255, a + block.white) for a in mixed]
        slot = int(block.color_wheel_position) \
            if block.color_mode == "Wheel" else rgb_to_color_wheel(
                block.red, block.green, block.blue)
        piece = Piece()
        piece.where, piece.follow = where, follow
        piece.factor = np.array([*amounts, *mixed, slot], float)[value]
        return piece

    def _colour_layout(self, lane):
        """Twice: with the wheel only where there is no colour mixing, and
        with it everywhere (a block that names a wheel position)."""
        rig, layouts = self.rig, []
        _, lamps = self._lamps(lane, False)
        for everywhere in (False, True):
            where, value, follow = [], [], []
            for _, _, n in lamps:
                lamp = rig.lamps[n]
                first, count = rig.first_segment[n], rig.segments[n]
                for number, name in enumerate(COLOURS):
                    if number < 3 and not lamp.white_channels:
                        number += len(COLOURS)
                    for index, offset in enumerate(
                            getattr(lamp, f"{name}_channels")):
                        where.append(rig.at(lamp, offset))
                        value.append(number)
                        follow.append(first + index if index < count else -1)
                if everywhere or not (lamp.red_channels or lamp.green_channels
                                      or lamp.blue_channels):
                    for offset in lamp.color_wheel_channels:
                        where.append(rig.at(lamp, offset))
                        value.append(len(COLOURS) + 3)
                        follow.append(-1)
            arrays = [np.array(a, int) for a in (where, value, follow)]
            layouts.append(_last_of_each(*(a[arrays[0] >= 0]
                                           for a in arrays)))
        return layouts

    def _special_block(self, lane, block):
        rig, where, value = self.rig, [], []
        for _, _, n in self._lamps(lane, False)[1]:
            lamp = rig.lamps[n]
            for name, amount in (
                    ("gobo", min(255, block.gobo_index * 25)),
                    ("prism", 128 if block.prism_enabled else 0),
                    ("focus", int(block.focus)), ("zoom", int(block.zoom))):
                for address in rig.all_at(lamp,
                                          getattr(lamp, f"{name}_channels")):
                    where.append(address)
                    value.append(amount)
        piece = Piece()
        piece.where, piece.factor = _last_of_each(
            np.array(where, int), np.array(value, float))
        piece.follow = np.full(len(piece.where), -1)
        return piece

    # -- movements -----------------------------------------------------------

    def _movement_block(self, lane, block):
        rig = self.rig
        fixtures, lamps = self._lamps(lane, True)
        key = tuple(map(id, lane.fixtures)), "movement"
        layout = self._layouts.get(key)
        if layout is None:
            places, tail = [], [[], [], []]     # address, lamp, which byte
            for number, _, n in lamps:
                lamp = rig.lamps[n]
                for part, name in enumerate(("pan", "pan_fine", "tilt",
                                             "tilt_fine")):
                    for address in rig.all_at(lamp, getattr(
                            lamp, f"{name}_channels")):
                        for column, item in zip(tail, (address, len(places),
                                                       part)):
                            column.append(item)
                places.append((number, n))
            layout = self._layouts[key] = (
                np.array(places, int).reshape(len(places), 2),
                _last_of_each(*(np.array(c, int) for c in tail)))
        places, tail = layout
        nth, numbers = places.T
        count, total = len(places), len(fixtures)
        piece = Piece()
        piece.tail, piece.lamps, piece.rows = tail, numbers, count
        piece.speed = parse_speed(block.effect_speed)
        plane = self.planes.get(block.target_plane_name) \
            if block.target_plane_name else None
        shape = block.effect_type if block.effect_type in heads.SHAPES \
            else "static"
        piece.shapes = np.full(count, heads.SHAPES.index(shape))
        if plane is not None:
            centre = np.full((count, 2), 127.5)
            wide = high = 50.0
        else:
            centre = self._centre(block, numbers)
            wide, high = block.pan_amplitude, block.tilt_amplitude
        first, second = heads.frequencies(block.lissajous_ratio)
        full = np.ones(count)
        piece.columns = {
            "nth": nth.astype(float), "of": full * total,
            "shift": full * (block.phase_offset_degrees
                             if block.phase_offset_enabled and total > 1
                             else 0.0),
            "pan": centre[:, 0], "tilt": centre[:, 1], "wide": full * wide,
            "high": full * high, "f1": full * first, "f2": full * second,
            "low": np.tile((float(block.pan_min), float(block.tilt_min)),
                           (count, 1)),
            "high_limit": np.tile(
                (float(block.pan_max), float(block.tilt_max)), (count, 1)),
            "lamp": numbers, "flat": np.full(count, plane is not None),
            "plane": np.tile(np.zeros((3, 3)) if plane is None else np.array(
                (plane.point, plane.u_axis, plane.v_axis), float),
                (count, 1, 1)),
            "metres": full * (block.pan_amplitude / 20.0)}
        piece.tracks = {}
        piece.cycles = self._cycles(piece, block, self._bpm_of(
            lane, block.start_time))
        return piece

    @staticmethod
    def _cycles(piece, block, bpm):
        return movement_total_cycles(block.end_time - block.start_time,
                                     movement_seconds_per_bar(bpm),
                                     piece.speed)

    def _centre(self, block, numbers):
        """Spot, point, or the values of the block (_movement_target_at)."""
        config = self.rig.config
        spot = config.spots.get(block.target_spot_name) \
            if block.target_spot_name else None
        point = (spot.x, spot.y, spot.z) if spot else block.target_point
        if point:
            return heads.aim(self.rig, numbers,
                             np.tile(np.array(point[:3], float),
                                     (len(numbers), 1)))
        return np.tile((float(block.pan), float(block.tilt)),
                       (len(numbers), 1))

    def _build_tracks(self, new) -> None:
        """The pose tracks of all new movements in one go; equal figures
        share one."""
        wanted = [(p, p.cycles) for _, p in new
                  if getattr(p, "tracks", None) is not None]
        if self.is_song and wanted:
            self._tracks_for(wanted)

    def _tracks_for(self, wanted) -> None:
        waiting = {}
        for piece, cycles in wanted:
            c = piece.columns
            figure = (int(piece.shapes[0]) if piece.rows else 0,
                      c["plane"][:1].tobytes(), bool(c["flat"][:1].any()),
                      ("cycle", round(cycles % 1.0, 9)) if cycles >= 1.0
                      else float(cycles))
            stacked = np.column_stack([
                c[k] for k in ("nth", "of", "shift", "pan", "tilt", "wide",
                               "high", "f1", "f2", "low", "high_limit",
                               "metres")])
            keys = []
            for row in range(piece.rows):
                lamp = int(piece.lamps[row])
                key = (figure, lamp, stacked[row].tobytes())
                keys.append(key)
                if self.rig.has_track[lamp] and key not in self._tracks \
                        and key not in waiting:
                    waiting[key] = piece, row, cycles
            piece.tracks[cycles] = keys
        if waiting:
            chosen = list(waiting.values())
            columns = {k: np.concatenate(
                [p.columns[k][r:r + 1] for p, r, _ in chosen])
                for k in chosen[0][0].columns}
            shapes = np.array([p.shapes[r] for p, r, _ in chosen])
            tracks = heads.build_tracks(
                self.rig, columns, shapes,
                np.array([cycles for _, _, cycles in chosen]))
            self._tracks.update(zip(waiting, tracks))
        for piece, cycles in wanted:
            piece.tracks[cycles] = _join_tracks(
                [self._tracks.get(key) for key in piece.tracks[cycles]])

    # -- programs ------------------------------------------------------------

    def _running(self, times):
        """What decides about the program: the running blocks, and how far
        they have faded in."""
        now = times[self._clock]
        rows = np.flatnonzero((self._start <= now) & (now < self._end))
        now, weight = now[rows], np.ones(len(rows))
        since, left = now - self._start[rows], self._end[rows] - now
        ramp_in, ramp_out = self._in[rows], self._out[rows]
        fading = since < ramp_in
        weight[fading] = since[fading] / ramp_in[fading]
        fading = left < ramp_out
        weight[fading] = np.minimum(weight[fading],
                                    left[fading] / ramp_out[fading])
        return rows, (weight >= 0.5) + (weight >= 1.0).astype(int)

    def program_at(self, times):
        if len(times) == 1 and self._epoch is not None:
            now, (low, high, program) = times[0], self._epoch
            if low <= now < high:
                return program
        rows, grade = self._running(times)
        key = rows.tobytes() + grade.astype(np.int8).tobytes()
        program = self._programs.get(key)
        if program is None:
            program = Program(self, rows.tolist(), grade.tolist())
            self._programs[key] = program
            if len(self._programs) > self.programs_kept:
                self._programs.popitem(last=False)
        else:
            self._programs.move_to_end(key)
        if len(times) == 1:
            # On an edge itself the state may count for this frame only: half
            # of a fade can round to just under 0.5.
            at = bisect.bisect_right(self.edges, times[0])
            low = self.edges[at - 1] + NEAR if at else -np.inf
            high = self.edges[at] - NEAR if at < len(self.edges) else np.inf
            self._epoch = (low, high, program) if low <= times[0] < high \
                else None
        return program

    def prepare(self, until=lambda: False) -> int:
        """All programs of the song ahead, as far as ``until`` allows."""
        done = 0
        for start, end in zip(self.edges, self.edges[1:]):
            if until() or done >= self.programs_kept:
                break
            self.program_at(np.array([(start + end) / 2]))
            done += 1
        return done

    def prepare_sparkles(self) -> None:
        for stack in self._all:
            if stack.attr == "dimmer_blocks":
                for piece in stack.pieces:
                    if piece.sparkles:
                        SPARKLES.prepare(*piece.sparkles)


def _state(block):
    return astuple(block)


def _last_of_each(where, *others):
    """Each channel once: the last value counts."""
    if len(where) < 2:
        return where, *others
    order = np.argsort(where, kind="stable")
    last = np.append(where[order][1:] != where[order][:-1], True)
    keep = np.sort(order[last])
    return where[keep], *(o[keep] for o in others)


def _join_tracks(tracks):
    """(first, last sample, end, cyclic) of each head and all samples."""
    counts = [0 if t is None else len(t[0]) for t in tracks]
    first = np.cumsum([0, *counts])[:-1]
    some = [t for t in tracks if t is not None]
    return {
        "known": np.array([t is not None for t in tracks], bool),
        "first": first, "count": np.array(counts, int),
        "end": np.array([1.0 if t is None else t[0][-1] for t in tracks]),
        "cyclic": np.array([t is not None and t[2] for t in tracks], bool),
        "xs": np.concatenate([t[0] for t in some]) if some else np.zeros(0),
        "line": np.concatenate(
            [t[0] + 2.0 * n for n, t in enumerate(tracks) if t is not None])
        if some else np.zeros(0),
        "poses": np.concatenate([t[1] for t in some]) if some
        else np.zeros((0, 2))}


_EMPTY = np.zeros(0, int)


def _joined(parts, kind=int):
    return np.concatenate(parts) if parts else np.zeros(0, kind)


class Program:
    """The whole rig for one state of the song.

    ``levels`` holds, one after the other: a 1, the rows of each effect, the
    levels of the last frame, the levels of segments that fade. A channel is
    ``int(factor * levels[follow])``; one that fades is the weighted sum of
    several of those."""

    def __init__(self, lanes: LaneSet, running, grades):
        self.lanes = lanes
        rig = lanes.rig
        by_stack = OrderedDict()
        for row, grade in zip(running, grades):
            number, position = lanes._stack_of[row]
            by_stack.setdefault(number, []).append((position, grade, row))
        self._rows_of = {}
        self._fades = {}
        self._weights = []          # rows of the weight table
        self._layers = []           # (stack, [(piece, grade, block)])
        table = []
        for number, layers in by_stack.items():
            stack = lanes._all[number]
            # What a full layer hides is not there (visible_layers).
            top = max((i for i, (_, g, _) in enumerate(layers) if g == 2),
                      default=0)
            shown = []
            for position, grade, row in layers[top:]:
                piece = stack.pieces[position]
                shown.append((piece, grade, len(table)))
                table.append((row, piece.speed if stack.attr in (
                    "dimmer_blocks", "movement_blocks") else 1.0,
                    getattr(piece.block, "build_fraction", 0.7),
                    getattr(piece.block, "direction", "") == "out",
                    getattr(piece.block, "direction", "") == "down"))
            self._layers.append((stack, shown))
        rows = np.array([t[0] for t in table], int)
        self.clock = lanes._clock[rows]
        self.start, self.end = lanes._start[rows], lanes._end[rows]
        self.ramp_in, self.ramp_out = lanes._in[rows], lanes._out[rows]
        self.values = {
            "start": self.start, "duration": self.end - self.start,
            "speed": np.array([t[1] for t in table], float),
            "build": np.array([t[2] for t in table], float),
            "out": np.array([t[3] for t in table], bool),
            "down": np.array([t[4] for t in table], bool)}
        self._build_rows()
        self._build_channels(rig)
        self._build_heads(rig)
        # Only needed to put it together.
        del self._layers, self._owner, self._heads_order, self._fades, \
            self._weights, self._rows_of, self._fade_places

    # -- rows ----------------------------------------------------------------

    def _build_rows(self):
        """Where the rows of each piece are in ``levels``."""
        by_kind = {}
        for stack, shown in self._layers:
            if stack.attr == "dimmer_blocks":
                for piece, _, block in shown:
                    if piece.kinds and piece.rows:
                        by_kind.setdefault(piece.kinds, []).append(
                            (piece, block))
        at = 1
        self.kernels = []
        self.sparkles = []
        for kind, members in by_kind.items():
            columns = {name: np.concatenate([p.columns[name]
                                             for p, _ in members])
                       for name in members[0][0].columns if name != "flat"}
            columns["j"] = np.repeat([b for _, b in members],
                                     [p.rows for p, _ in members])
            if kind == "sparkle":
                columns["first"] = np.zeros(len(self.start), int)
                columns["last"] = np.zeros(len(self.start), int)
            start = at
            for piece, block in members:
                self._rows_of[block] = at
                if kind == "sparkle":
                    columns["first"][block] = at - start
                    columns["last"][block] = at - start + piece.rows
                at += piece.rows
            self.kernels.append((KERNELS[kind], slice(start, at), columns))
        self.kept_at = at

    def _follow(self, piece, block, follow):
        """Rows of a piece as places in ``levels``."""
        return np.where(follow < 0, 0, follow + self._rows_of.get(block, 0))

    # -- fading --------------------------------------------------------------

    def _coefficients(self, members, based):
        """A row of the weight table for blocks that fade over each other,
        bottom up; ``based``: the lowest counts in full. Returns where the
        weight of each member is."""
        key = tuple(members), based
        if key not in self._fades:
            self._fades[key] = len(self._weights)
            self._weights.append(key)
        return self._fades[key]

    def _fold(self, layers, classes):
        """``layers``: [(keys, grade, block)] bottom up, each key once in a
        layer. ``classes`` of a key: how it blends. Yields (kind of result,
        keys, [(layer, places in the layer, weight row, position)])."""
        keys = [k for k, _, _ in layers]
        if all(len(k) == len(keys[0]) and (k == keys[0]).all()
               for k in keys[1:]):
            union = keys[0]
            present = np.ones((len(layers), len(union)), bool)
            places = np.tile(np.arange(len(union)), (len(layers), 1))
        else:
            union = np.unique(np.concatenate(keys))
            present = np.zeros((len(layers), len(union)), bool)
            places = np.zeros((len(layers), len(union)), int)
            for n, k in enumerate(keys):
                at = np.searchsorted(union, k)
                present[n, at] = True
                places[n, at] = np.arange(len(k))
        if not len(union):
            return
        pattern = (present * (1 << np.arange(len(layers)))[:, None]).sum(
            axis=0) * 3 + classes(union)
        for code in np.unique(pattern).tolist():
            chosen = np.flatnonzero(pattern == code)
            blend, bits = code % 3, code // 3
            if blend == SCALE:
                members, based = [n for n in range(len(layers))], False
            else:
                members, based = [], True
                for n, (_, grade, _) in enumerate(layers):
                    if not bits >> n & 1:
                        if grade >= 1:      # over the half: it is gone
                            members = []
                    elif blend == SNAP:
                        members = [n] if grade >= 1 or not members \
                            else members
                    else:
                        members.append(n)
            if not members:
                continue
            if blend == SNAP:
                yield union[chosen], [
                    (members[0], places[members[0], chosen], None, 0)]
                continue
            row = self._coefficients([layers[n][2] for n in members], based)
            yield union[chosen], [
                (n, places[n, chosen], row, position)
                for position, n in enumerate(members) if bits >> n & 1]

    # -- channels ------------------------------------------------------------

    def _build_channels(self, rig):
        single = [], [], []                 # where, factor, follow
        fading = [], [], [], [], []         # which, factor, follow, row, place
        fading_where, owners = [], []
        fade_segments = [], [], [], []      # which, follow, row, place
        fade_count = segment_fades = 0
        order = 0
        heads_ = []
        scopes = {}
        fade_base = self.kept_at + rig.segment_count
        dimmed = {}
        self.uses_kept = False
        coloured = self.lanes.coloured
        for stack, _ in self._layers:
            if stack.attr == "dimmer_blocks" and stack.lane.scope in coloured:
                dimmed.setdefault(stack.lane.scope, []).append(
                    stack.pieces[0].lamps)
        kept_of = {}
        for scope, lamps in dimmed.items():
            kept = np.zeros(len(rig.lamps), bool)
            kept[np.concatenate(lamps)] = True
            kept_of[scope] = np.repeat(kept, rig.segments)
        numbers = self.kept_at + np.arange(rig.segment_count)
        for stack, shown in self._layers:
            if stack.attr == "movement_blocks":
                heads_.append((order, stack, shown))
                order += 1
                continue
            scope = stack.lane.scope
            source = scopes.get(scope)
            if source is None and scope in coloured:
                # Until a dimmer of this frame says otherwise: what the
                # last frame left, where a dimmer still runs.
                kept = kept_of.get(scope)
                source = scopes[scope] = np.zeros(rig.segment_count, int) \
                    if kept is None else np.where(kept, numbers, 0)
            alone = len(shown) == 1 and shown[0][1] == 2
            if stack.attr == "dimmer_blocks":
                follows = [self._follow(p, b, p.follow) for p, _, b in shown]
                if source is None:
                    pass
                elif alone:
                    source[shown[0][0].cleared] = 0
                    piece, _, block = shown[0]
                    source[piece.segments] = self._follow(
                        piece, block, piece.levels)
                else:
                    source[shown[0][0].cleared] = 0
                    layers = [(p.segments, g, b) for p, g, b in shown]
                    for keys, terms in self._fold(
                            layers, lambda k: np.where(
                                rig.segment_scales[k], SCALE, LERP)):
                        for n, places, row, position in terms:
                            piece, _, block = shown[n]
                            count = len(keys)
                            for column, value in zip(fade_segments, (
                                    segment_fades + np.arange(count),
                                    self._follow(piece, block,
                                                 piece.levels[places]),
                                    np.full(count, row),
                                    np.full(count, position))):
                                column.append(value)
                        source[keys] = fade_base + segment_fades \
                            + np.arange(len(keys))
                        segment_fades += len(keys)
            elif stack.attr == "colour_blocks":
                follows = [np.where(p.follow < 0, 0, source[p.follow])
                           for p, _, _ in shown]
                self.uses_kept |= any(self._touches(f, rig) for f in follows)
            else:
                follows = [np.zeros(len(p.where), int) for p, _, _ in shown]
            if alone:
                piece = shown[0][0]
                single[0].append(piece.where)
                single[1].append(piece.factor)
                single[2].append(follows[0])
                owners.append((order, len(piece.where), False))
            else:
                for keys, terms in self._fold(
                        [(p.where, g, b) for p, g, b in shown],
                        lambda k: rig.blend[k].astype(int)):
                    n, places, row, _ = terms[0]
                    if row is None:
                        single[0].append(keys)
                        single[1].append(shown[n][0].factor[places])
                        single[2].append(follows[n][places])
                        owners.append((order, len(keys), False))
                        continue
                    which = fade_count + np.arange(len(keys))
                    for n, places, row, position in terms:
                        for column, value in zip(fading, (
                                which, shown[n][0].factor[places],
                                follows[n][places],
                                np.full(len(keys), row),
                                np.full(len(keys), position))):
                            column.append(value)
                    fading_where.append(keys)
                    owners.append((order, len(keys), True))
                    fade_count += len(keys)
            order += 1

        self.segment_fades = segment_fades
        self.segment_terms = tuple(_joined(c) for c in fade_segments)
        self.size = fade_base + segment_fades
        #: Where the level of each segment is after this frame.
        self.source = scopes.get(0)

        # Who has the last word on a channel.
        self._owner = np.full(rig.size, -1, np.int64)
        single_order = np.repeat([o for o, _, f in owners if not f],
                                 [c for _, c, f in owners if not f]) \
            .astype(int)
        fading_order = np.repeat([o for o, _, f in owners if f],
                                 [c for _, c, f in owners if f]).astype(int)
        where = _joined(single[0])
        fade_where = _joined(fading_where)
        self._owner[where] = single_order       # the last one stays
        other = np.full(rig.size, -1, np.int64)
        other[fade_where] = fading_order
        self._owner = np.maximum(self._owner, other)
        self._heads_order = heads_
        for number, stack, shown in heads_:
            tail = shown[0][0].tail[0]
            self._owner[tail] = np.maximum(self._owner[tail], number)

        keep = self._owner[where] == single_order
        where, factor, follow = where[keep], _joined(single[1], float)[keep], \
            _joined(single[2])[keep]
        fixed = follow == 0
        idle = self.lanes.is_song
        self.base = rig.idle.copy() if idle else np.zeros(rig.size, np.uint8)
        self.claims = rig.idle_claims.copy() if idle \
            else np.zeros(rig.size, bool)
        self.base[where[fixed]] = np.clip(
            np.trunc(factor[fixed]), 0, 255).astype(np.uint8)
        self.where, self.factor, self.follow = (
            a[~fixed] for a in (where, factor, follow))
        self.clip = bool(((self.factor > 255) | (self.factor < 0)).any())
        self.claims[where] = True

        keep = self._owner[fade_where] == fading_order
        number = np.cumsum(keep) - 1
        which = _joined(fading[0])
        kept = keep[which] if len(which) else np.zeros(0, bool)
        self.fade_where = fade_where[keep]
        self.fade_which = number[which[kept]] if len(which) else _EMPTY
        self.fade_factor = _joined(fading[1], float)[kept]
        self.fade_follow = _joined(fading[2])[kept]
        self._fade_places = _joined(fading[3])[kept], _joined(fading[4])[kept]
        self.claims[self.fade_where] = True

    def _touches(self, follow, rig):
        return bool(((follow >= self.kept_at)
                     & (follow < self.kept_at + rig.segment_count)).any())

    # -- heads ---------------------------------------------------------------

    def _build_heads(self, rig):
        self.moving = None
        rows, count, tails = [], 0, [[], [], []]
        self.reference_row = np.full(len(rig.lamps), -1)
        for number, stack, shown in self._heads_order:
            first = shown[0][0]
            where, head, part = first.tail
            keep = self._owner[where] == number
            if not keep.any():
                continue
            # Only the heads this lane has the last word on.
            wins = np.zeros(first.rows, bool)
            wins[head[keep]] = True
            chosen = np.flatnonzero(wins)
            place = np.cumsum(wins) - 1 + count
            alone = len(shown) == 1 and shown[0][1] == 2
            row = None if alone else self._coefficients(
                [b for _, _, b in shown], True)
            for position, (piece, _, block) in enumerate(shown):
                rows.append((piece, block, chosen, count, row, position))
            for column, value in zip(tails, (
                    where[keep], place[head[keep]], part[keep])):
                column.append(value)
            self.reference_row[first.lamps[chosen]] = \
                count + np.arange(len(chosen))
            count += len(chosen)
        self._finish_weights()
        if not rows:
            return
        columns = {k: np.concatenate([r[0].columns[k][r[2]] for r in rows])
                   for k in rows[0][0].columns}
        columns["on_plane"] = np.flatnonzero(columns["flat"])
        counts = [len(r[2]) for r in rows]
        shapes = np.concatenate([r[0].shapes[r[2]] for r in rows])
        depth, last = self._depth, len(self._weights) * self._depth
        self.moving = {
            "columns": columns, "shapes": heads.shape_groups(shapes, columns),
            "j": np.repeat([r[1] for r in rows], counts),
            "pieces": [r[:3] for r in rows],
            "targets": np.concatenate(
                [r[3] + np.arange(len(r[2])) for r in rows]),
            "fades": np.repeat([last if r[4] is None else r[4] * depth + r[5]
                                for r in rows], counts),
            "count": count,
            "where": np.concatenate(tails[0]),
            "take": np.concatenate(tails[1]) * 4 + np.concatenate(tails[2])}
        self.fades_heads = any(r[4] is not None for r in rows)
        self.claims[self.moving["where"]] = True
        self._tracks_of = {}

    def _finish_weights(self):
        """The table of the blocks that fade over each other."""
        self._depth = depth = max((len(m) for m, _ in self._weights),
                                  default=1)
        count = len(self._weights)
        self.fade_blocks = np.zeros((count, depth), int)
        self.fade_used = np.zeros((count, depth), bool)
        self.fade_based = np.zeros(count, bool)
        for row, (members, based) in enumerate(self._weights):
            self.fade_blocks[row, :len(members)] = members
            self.fade_used[row, :len(members)] = True
            self.fade_based[row] = based
        row, place = self._fade_places
        self.fade_weight = row * depth + place
        which, follow, row, place = self.segment_terms
        self.segment_terms = which, follow, row * depth + place

    def _joined_tracks(self, cycles):
        """The tracks for these cycle counts, one list for all heads."""
        key = cycles.tobytes()
        found = self._tracks_of.get(key)
        if found is None:
            pieces = self.moving["pieces"]
            missing = [(p, float(cycles[b])) for p, b, _ in pieces
                       if float(cycles[b]) not in p.tracks]
            if missing:
                self.lanes._tracks_for(missing)
            parts, samples, all_heads = [], 0, 0
            for piece, block, chosen in pieces:
                whole = piece.tracks[float(cycles[block])]
                if len(piece.tracks) > 8:       # a tempo that keeps changing
                    piece.tracks.clear()
                part = {k: whole[k][chosen] for k in ("known", "first",
                                                      "count", "end",
                                                      "cyclic")}
                part["first"] = part["first"] + samples
                part["base"] = 2.0 * (all_heads + chosen)
                part["xs"], part["poses"] = whole["xs"], whole["poses"]
                part["line"] = whole["line"] + 2.0 * all_heads
                samples += len(whole["xs"])
                all_heads += len(whole["count"])
                parts.append(part)
            found = {k: np.concatenate([p[k] for p in parts])
                     for k in parts[0]}
            self._tracks_of = {key: found}
        return found

    # -- a frame -------------------------------------------------------------

    def run(self, times, bpms):
        """(channels, claims, {lamp: pose of its track})"""
        lanes = self.lanes
        values = self.values
        now = times[self.clock]
        values["time"] = now - self.start
        values["beat"] = 60.0 / bpms[self.clock]
        weights = self._weigh(now)

        levels = np.empty(self.size)
        levels[0] = 1.0
        for kernel, place, columns in self.kernels:
            levels[place] = kernel(columns, values)
        after = self.kept_at + lanes.rig.segment_count
        if self.uses_kept:
            levels[self.kept_at:after] = lanes.kept
        if self.segment_fades:
            which, follow, weight = self.segment_terms
            levels[after:] = np.bincount(
                which, levels[follow] * weights[weight], self.segment_fades)

        out = self.base.copy()
        amount = self.factor * levels[self.follow]
        if self.clip:
            amount = np.clip(amount, 0.0, 255.0)
        out[self.where] = amount.astype(np.uint8)
        if len(self.fade_where):
            amount = np.clip(np.trunc(
                self.fade_factor * levels[self.fade_follow]), 0.0, 255.0)
            out[self.fade_where] = np.clip(np.floor(np.bincount(
                self.fade_which, amount * weights[self.fade_weight],
                len(self.fade_where)) + 0.5), 0, 255).astype(np.uint8)
        if self.source is None:
            lanes.kept.fill(1.0)
        else:
            lanes.kept = levels[self.source]
        poses = self._move(out, weights) if self.moving else None
        return out, self.claims, poses

    def _weigh(self, now):
        """The share of every block in what it fades over, and a 1."""
        if not len(self.fade_blocks):
            return np.ones(self._depth)
        weight = np.ones(len(now))
        since, left = now - self.start, self.end - now
        fading = since < self.ramp_in
        weight[fading] = since[fading] / self.ramp_in[fading]
        fading = left < self.ramp_out
        weight[fading] = np.minimum(weight[fading],
                                    left[fading] / self.ramp_out[fading])
        table = np.where(self.fade_used, weight[self.fade_blocks], 0.0)
        over = np.ones_like(table)
        for column in range(table.shape[1] - 2, -1, -1):
            over[:, column] = over[:, column + 1] * (1.0 - table[:, column + 1])
        table[self.fade_based, 0] = 1.0
        return np.append((table * over).reshape(-1), np.ones(self._depth))

    def _move(self, out, weights):
        moving, values = self.moving, self.values
        lanes = self.lanes
        duration = values["duration"]
        with np.errstate(divide="ignore", invalid="ignore"):
            cycles = np.where(duration > 0, duration / (values["beat"] * 4)
                              * values["speed"] * 0.25, 0.0)
            turns = np.where(duration > 0, values["time"] / duration,
                             0.0) * cycles
        turns = turns[moving["j"]]
        aims = heads.movement_at(lanes.rig, moving["columns"], turns, moving["shapes"])
        if self.fades_heads:
            aims = self._sum(aims, weights)
        value = heads.split16(aims)
        parts = np.stack([value[:, 0] >> 8, value[:, 0] & 255,
                          value[:, 1] >> 8, value[:, 1] & 255], axis=1)
        out[moving["where"]] = parts.reshape(-1)[moving["take"]]
        if not lanes.is_song:
            return None
        tracks = self._joined_tracks(cycles)
        poses = np.zeros((len(turns), 2))
        if len(tracks["xs"]):
            x = np.where(tracks["cyclic"], turns % 1.0,
                         np.minimum(np.maximum(turns, 0.0), tracks["end"]))
            first, count = tracks["first"], tracks["count"]
            at = np.searchsorted(tracks["line"],
                                 x + tracks["base"], "right") - 1
            at = np.maximum(first, np.minimum(at, first + count - 2))
            at = np.minimum(at, len(tracks["xs"]) - 1)
            after = np.minimum(at + 1, np.maximum(first + count - 1, 0))
            a, b = tracks["xs"][at], tracks["xs"][after]
            share = np.where(b > a, (x - a) / np.where(b > a, b - a, 1.0),
                             0.0)[:, None]
            pose = tracks["poses"]
            poses = pose[at] + share * (pose[after] - pose[at])
        if self.fades_heads:
            poses = self._sum(poses, weights)
        known = np.zeros(moving["count"], bool)
        known[moving["targets"]] = tracks["known"]
        return poses, known

    def _sum(self, pairs, weights):
        moving = self.moving
        share = weights[moving["fades"]]
        return np.stack([np.bincount(
            moving["targets"], pairs[:, axis] * share, moving["count"])
            for axis in (0, 1)], axis=1)
