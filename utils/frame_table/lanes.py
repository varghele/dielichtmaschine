"""A set of lanes: the song, Auto mode, or what runs on the Live tab.

1. Every block becomes a PIECE once: the rows to calculate, and for each
   channel it drives a factor and the row it follows. What depends only on
   the lamps and the kind of effect is a LAYOUT and shared between blocks.
2. Which blocks run (and which fade) stays the same for many frames. For
   each such state the pieces are put together into a PROGRAM over the whole
   rig (program.py).
3. A frame is then a handful of array steps, however many lanes there are.

Pieces and programs are made when a frame needs them, or before that in
``prepare``, a little at a time."""
from __future__ import annotations

import bisect
from collections import OrderedDict, deque

import numpy as np

from effects.content import look_content
from effects.spread import head_place
from effects.timing import (
    movement_seconds_per_bar, movement_total_cycles, parse_speed)
from utils.artnet.dmx_manager import rgb_to_color_wheel
from utils.artnet.look_writer import LookPlan
from utils.matrix_grid import (
    head_grid, lane_grid, lane_surface, segment_channels)
from utils.timeline_sampling import LaneSublanePlan, SUBLANE_ATTRS, clamp_ramps

from . import heads
from .dimmers import rows_for
from .looks import Look
from .program import EMPTY, Program, last_of_each
from .rig import COLOURS

TYPES = tuple(SUBLANE_ATTRS)
#: Memory for prepared states, in bytes.
PROGRAM_BYTES = 120e6
#: How far ahead of the song they are made, in seconds.
AHEAD_S = 20.0
#: This close to an edge (seconds) rounding decides which side a frame is on.
NEAR = 1e-9


class Lane:
    """``clock``: which of the times given for a frame it follows.
    ``scope``: lanes of another scope do not see its segment levels."""

    def __init__(self, fixtures, light_blocks, clock=0, scope=0):
        self.fixtures = list(fixtures)
        self.light_blocks = light_blocks
        self.clock = clock
        self.scope = scope
        self.key = tuple(map(id, self.fixtures))


class Piece:
    """One block for the lamps of its lane."""
    __slots__ = ("block", "kinds", "where", "factor", "follow", "segments",
                 "levels", "lamps", "columns", "shapes", "track", "cycles",
                 "figures", "ends", "speed", "rows", "tail", "cleared", "undimmed", "look")

    def __init__(self, **values):
        for name in self.__slots__:
            setattr(self, name, values.get(name))


class Stack:
    """One sublane of one lane: its blocks bottom up. ``times``: start, end
    and both ramps of each. ``pieces``: None until needed."""

    def __init__(self, lane, attr, blocks, before, held):
        self.lane, self.attr = lane, attr
        entries = LaneSublanePlan(blocks).entries
        self.blocks = [entry.block for entry in entries]
        self.states = [state_of(block) for block in self.blocks]
        self.times = np.array([(
            b.start_time, b.end_time, *((0, 0) if held else clamp_ramps(
                e.ramp_in, e.ramp_out, b.end_time - b.start_time)))
            for b, e in zip(self.blocks, entries)], float).reshape(-1, 4)
        kept = {} if before is None else {
            id(b): (state, piece) for b, state, piece
            in zip(before.blocks, before.states, before.pieces)}
        self.pieces = []
        for block, state in zip(self.blocks, self.states):
            old, piece = kept.get(id(block), (None, None))
            self.pieces.append(piece if old == state else None)


def state_of(block) -> tuple:
    """Everything a block is set to, to notice a change."""
    return tuple([tuple(v) if type(v) is list else v
                  for v in vars(block).values()])


def blocks_of(lane, attr) -> list:
    return [block for envelope in tuple(lane.light_blocks)
            for block in tuple(getattr(envelope, attr, None) or ())]


class LaneSet:
    """``bpm_at(time)``. ``tracks``: movements need a pose track (all but
    the Live tab). ``idle``: what no lane drives gets its idle value.
    ``held``: every block runs until it is taken away (Auto mode)."""

    def __init__(self, rig, bpm_at, planes=None, tracks=True, idle=True,
                 held=False):
        self.rig, self.bpm_at = rig, bpm_at
        self.has_tracks, self.idle, self.held = tracks, idle, held
        self.planes = dict(planes or {})
        self.lanes, self.stacks = [], []        # of each lane, by TYPES
        self._layouts = {}
        self._lamps = {}
        self._figures = {}
        self.programs = OrderedDict()
        self.bytes = 0
        #: Levels of the colour segments after the last frame.
        self.kept = np.ones(rig.segment_count)
        self._index()

    # -- what plays ----------------------------------------------------------

    def set_lanes(self, lanes) -> None:
        """Lanes that did not change keep what is known of them. Blocks are
        looked at again only in ``update_lane``."""
        known = {(id(lane.light_blocks), lane.key): (lane, stacks)
                 for lane, stacks in zip(self.lanes, self.stacks)}
        self.lanes, self.stacks = list(lanes), []
        for lane in self.lanes:
            old = known.get((id(lane.light_blocks), lane.key))
            if old is None:
                self.stacks.append(self._stacks_of(lane))
                continue
            for stack in old[1]:
                if stack is not None:
                    stack.lane = lane
            self.stacks.append(old[1])
        self._changed()

    def update_lane(self, number: int) -> None:
        """Blocks of this lane were changed, added, moved or removed."""
        self.stacks[number] = self._stacks_of(self.lanes[number],
                                              self.stacks[number])
        self._changed()

    def forget(self, fixtures=(), movements=lambda block: False) -> None:
        """Work out again what these fixtures (their numbers in the rig) do,
        and these movements."""
        fixtures = {id(self.rig.fixtures[n]) for n in fixtures}
        for lane, stacks in zip(self.lanes, self.stacks):
            touched = not fixtures.isdisjoint(lane.key)
            for stack in stacks:
                if stack is None:
                    continue
                moving = stack.attr == "movement_blocks"
                stack.pieces = [
                    None if touched or moving and movements(block) else piece
                    for block, piece in zip(stack.blocks, stack.pieces)]
        for key in [k for k in self._layouts
                    if not fixtures.isdisjoint(k[0])]:
            del self._layouts[key]
        for key in [k for k in self._lamps
                    if not fixtures.isdisjoint(k[0])]:
            del self._lamps[key]
        self._figures.clear()
        self._changed()

    def _changed(self):
        self.programs.clear()
        self.bytes = 0
        self._index()

    def _stacks_of(self, lane, before=(None,) * len(TYPES)):
        stacks = []
        for attr, old in zip(TYPES, before):
            blocks = blocks_of(lane, attr) if lane.fixtures else ()
            stacks.append(Stack(lane, attr, blocks, old, self.held)
                          if blocks else None)
        return stacks

    def _index(self):
        """All blocks in one table, to find the running ones."""
        self.all = [s for stacks in self.stacks for s in stacks
                    if s is not None]
        counts = [len(s.blocks) for s in self.all]
        self.stack_of = np.repeat(np.arange(len(self.all)), counts)
        self.position = np.arange(sum(counts)) - np.repeat(
            np.cumsum([0, *counts])[:-1], counts)
        #: Where the colour can follow a dimmer.
        self.coloured = {s.lane.scope for s in self.all
                         if s.attr == "colour_blocks"}
        table = np.concatenate([np.zeros((0, 4))]
                               + [s.times for s in self.all]).T
        self.start, self.end, self.ramp_in, self.ramp_out = table
        self.clock = np.repeat(np.array([s.lane.clock for s in self.all],
                                        int), counts)
        # Between two of these nothing starts, ends, or changes its fading.
        self.edges = []
        if not self.held:
            edges = [self.start, self.end]
            for ramp in (self.ramp_in, self.ramp_in / 2):
                edges.append((self.start + ramp)[ramp > 0])
            for ramp in (self.ramp_out, self.ramp_out / 2):
                edges.append(np.nextafter(self.end - ramp, np.inf)[ramp > 0])
            self.edges = np.unique(np.concatenate(edges)).tolist()
        self._epoch = None
        self._ahead = 0, 0              # the edges between are prepared
        self._waiting = deque()         # (end, bytes) of these states

    # -- programs ------------------------------------------------------------

    def _running(self, times):
        """What decides about the program: the running blocks, and how far
        they have faded in."""
        if self.held:
            return np.arange(len(self.start)), np.full(len(self.start), 2)
        now = times[self.clock]
        rows = np.flatnonzero((self.start <= now) & (now < self.end))
        now, weight = now[rows], np.ones(len(rows))
        since, left = now - self.start[rows], self.end[rows] - now
        ramp_in, ramp_out = self.ramp_in[rows], self.ramp_out[rows]
        fading = since < ramp_in
        weight[fading] = since[fading] / ramp_in[fading]
        fading = left < ramp_out
        weight[fading] = np.minimum(weight[fading],
                                    left[fading] / ramp_out[fading])
        return rows, (weight >= 0.5) + (weight >= 1.0).astype(int)

    @staticmethod
    def _key(rows, grade):
        return rows.tobytes() + grade.astype(np.int8).tobytes()

    def program_at(self, times):
        if len(times) == 1 and self._epoch is not None:
            now, (low, high, program) = times[0], self._epoch
            if low <= now < high:
                return program
        rows, grade = self._running(times)
        program = self._program(rows, grade)
        if len(times) == 1:
            # On an edge itself the state may count for this frame only: half
            # of a fade can round to just under 0.5.
            at = bisect.bisect_right(self.edges, times[0])
            low = self.edges[at - 1] + NEAR if at else -np.inf
            high = self.edges[at] - NEAR if at < len(self.edges) else np.inf
            self._epoch = (low, high, program) if low <= times[0] < high \
                else None
        return program

    def _program(self, rows, grade):
        key = self._key(rows, grade)
        program = self.programs.get(key)
        if program is not None:
            self.programs.move_to_end(key)
            return program
        for _ in self._pieces_for(rows):
            pass
        program = self.programs[key] = Program(self, rows, grade)
        self.bytes += program.bytes
        while self.bytes > PROGRAM_BYTES and len(self.programs) > 1:
            self.bytes -= self.programs.popitem(last=False)[1].bytes
        return program

    def _pieces_for(self, rows):
        """Make the missing pieces of these blocks, a step at a time."""
        moving = []
        for row in rows.tolist():
            stack, at = self.all[self.stack_of[row]], self.position[row]
            piece = stack.pieces[at]
            if piece is None:
                block = stack.blocks[at]
                piece = getattr(self, "_" + stack.attr[:-1])(stack.lane, block)
                piece.block = block
                stack.pieces[at] = piece
                yield
            if self.has_tracks and piece.cycles is not None \
                    and piece.track is None:
                moving.append(piece)
        for first in range(0, len(moving), 4):
            self._tracks_for(moving[first:first + 4])
            yield

    def prepare(self, now: float, until) -> bool:
        """Make the state of now and those of the next seconds, until the
        time is up. False: there is more to do."""
        at = max(0, bisect.bisect_right(self.edges, now) - 1)
        first, after = self._ahead
        if not first <= at <= after:            # a jump
            first = after = at
            self._waiting.clear()
        while self._waiting and self._waiting[0][0] < now:
            self._waiting.popleft()
        while after + 1 < len(self.edges) \
                and self.edges[after] < now + AHEAD_S \
                and sum(w[1] for w in self._waiting) < PROGRAM_BYTES / 2:
            self._ahead = first, after
            if until():
                return False
            start, end = self.edges[after:after + 2]
            rows, grade = self._running(np.array([(start + end) / 2]))
            if self._key(rows, grade) not in self.programs:
                for _ in self._pieces_for(rows):
                    if until():
                        return False
            self._waiting.append((end, self._program(rows, grade).bytes))
            after += 1
        self._ahead = first, after
        return True

    def draw_next(self, now: float, until) -> bool:
        """The random numbers of the state that begins within a second.
        False: no time left."""
        at = bisect.bisect_right(self.edges, now)
        if at + 1 >= len(self.edges) or self.edges[at] > now + 1.0:
            return True
        start, end = self.edges[at:at + 2]
        program = self.programs.get(self._key(*self._running(
            np.array([(start + end) / 2]))))
        return program is None or program.draw_ahead(until, start)

    # -- layouts -------------------------------------------------------------

    def _lamps_of(self, lane, ordered: bool):
        """The fixtures, and (place in the lane, fixture, lamp number)."""
        key = lane.key, ordered
        found = self._lamps.get(key)
        if found is None:
            fixtures = sorted(lane.fixtures, key=lambda f: f.x) if ordered \
                else lane.fixtures
            numbers = [self.rig.lamp_of(f) for f in fixtures]
            found = self._lamps[key] = fixtures, [
                (n, f, lamp) for n, (f, lamp)
                in enumerate(zip(fixtures, numbers)) if lamp is not None]
        return found

    def _layout(self, make, lane, *key):
        """What ``make`` says for these lamps, once. The first part keeps
        the fixtures alive, so their ids stay theirs."""
        key = (lane.key, *key)
        if key not in self._layouts:
            self._layouts[key] = list(lane.fixtures), make()
        return self._layouts[key][1]

    def _dimmer_block(self, lane, block):
        grid = lane_grid(self.rig.config, self._lamps_of(lane, True)[0],
                         [block])
        layout = self._layout(
            lambda: (self._dimmer_layout(lane, block, grid), grid), lane,
            block.effect_type, block.chase_scope,
            block.phase_offset_per_fixture, block.spread,
            block.spread_mirror, block.spread_blocks, id(grid))[0]
        piece = Piece(speed=parse_speed(block.effect_speed), **layout)
        piece.factor = np.where(piece.factor < 0, block.intensity,
                                piece.factor)
        return piece

    def _dimmer_layout(self, lane, block, grid) -> dict:
        rig = self.rig
        fixtures, lamps = self._lamps_of(lane, True)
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
        kind, columns, follows = rows_for(block, described, grid,
                                          rig.sparkles)
        flat = block.effect_type in ("static", "strobe") or kind is None
        where, value, follow, segments, levels = [], [], [], [], []
        undimmed = {}

        def write(address, amount, row):
            # Row -1 is always 1; an amount below 0 is the intensity.
            if address >= 0:
                where.append(address)
                value.append(amount)
                follow.append(row)

        for (n, lamp, segmented, coloured, bar), rows in zip(shown, follows):
            dimmers = [rig.at(lamp, o) for o in lamp.dimmer_channels]
            # For looks on a lamp without a dimmer (undimmed_level).
            undimmed[n] = segmented and coloured, rows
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
        where, value, follow = last_of_each(
            np.array(where, int), np.array(value, float),
            np.array(follow, int))
        return {
            "kinds": kind, "columns": columns,
            "rows": len(next(iter(columns.values()))) if columns else 0,
            "where": where, "factor": value, "follow": follow,
            "segments": np.array(segments, int),
            "levels": np.array(levels, int),
            "lamps": np.array([s[0] for s in shown], int),
            "undimmed": undimmed,
            "cleared": np.concatenate([EMPTY, *(
                rig.first_segment[s[0]] + np.arange(rig.segments[s[0]])
                for s in shown)])}

    def _colour_block(self, lane, block):
        if block.look:
            return self._look_block(lane, block)
        plain, wheel = self._layout(
            lambda: self._colour_layout(lane), lane, "colour")
        where, value, follow = wheel if block.color_mode == "Wheel" else plain
        amounts = [getattr(block, name) for name in COLOURS]
        mixed = amounts[:3]
        if block.white > 0:
            mixed = [min(255, a + block.white) for a in mixed]
        slot = int(block.color_wheel_position) \
            if block.color_mode == "Wheel" else rgb_to_color_wheel(
                block.red, block.green, block.blue)
        return Piece(where=where, follow=follow, factor=np.array(
            [*amounts, *mixed, slot], float)[value])

    def _look_block(self, lane, block):
        """A look: every channel has a value of its own (LookSet), so
        ``factor`` is the number of its row in the plan."""
        fixtures, _ = self._lamps_of(lane, True)
        grid = lane_surface(self.rig.config, fixtures)
        layout = self._layout(lambda: self._look_layout(fixtures, grid), lane,
                              "look", id(grid))
        return Piece(
            look=Look.of_block(layout["plan"], block,
                               look_content(block, grid.rows, grid.cols)),
            speed=parse_speed(block.effect_speed), columns=layout,
            **{k: layout[k] for k in ("where", "factor", "follow")})

    def _look_layout(self, fixtures, grid) -> dict:
        rig = self.rig
        plan = LookPlan(grid, fixtures, rig.maps)

        def address(row):
            return 512 * rig.place[row.universe] + row.channel
        follow, undimmed, count = [], {}, 0
        for row, lit in zip(plan.colours.rows, plan.colours.lit.tolist()):
            n = rig.lamp_of(fixtures[row.fixture])
            # LookPlan.levelled: one segment counts for all.
            nth = 0 if rig.segments[n] == 1 else row.nth
            follow.append(rig.first_segment[n] + nth
                          if lit and nth < rig.segments[n] else -1)
            if row.fixture in plan.undimmed and row.fixture not in undimmed:
                size = plan._segments.get(row.fixture, 1)
                undimmed[row.fixture] = n, count, size
                count += size
        rows = np.arange(len(plan.colours.rows))
        level = np.array([
            undimmed[row.fixture][1] + row.nth
            if lit and row.fixture in undimmed else -1 for row, lit in zip(
                plan.colours.rows, plan.colours.lit.tolist())], int)
        where, rows, follow, level = last_of_each(
            np.array([address(r) for r in plan.colours.rows], int), rows,
            np.array(follow, int), level)
        lit = np.flatnonzero(plan.dimmers.lit)
        at, light = last_of_each(np.array(
            [address(plan.dimmers.rows[n]) for n in lit], int), lit)
        return {"plan": plan, "where": where, "factor": rows,
                "follow": follow,
                # Lamps without a dimmer: (lamp, first level, how many), and
                # which of these levels a channel follows.
                "undimmed": list(undimmed.values()), "undimmed_count": count,
                "level": level,
                # Dimmers that get the brightness: address, row in the plan.
                "dimmers": at, "light": light}

    def _colour_layout(self, lane):
        """Twice: with the wheel only where there is no colour mixing, and
        with it everywhere (a block that names a wheel position)."""
        rig, layouts = self.rig, []
        _, lamps = self._lamps_of(lane, False)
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
            layouts.append(last_of_each(*(a[arrays[0] >= 0]
                                           for a in arrays)))
        return layouts

    def _special_block(self, lane, block):
        rig, where, value = self.rig, [], []
        for _, _, n in self._lamps_of(lane, False)[1]:
            lamp = rig.lamps[n]
            for name, amount in (
                    ("gobo", min(255, block.gobo_index * 25)),
                    ("prism", 128 if block.prism_enabled else 0),
                    ("focus", int(block.focus)), ("zoom", int(block.zoom))):
                for address in rig.all_at(lamp,
                                          getattr(lamp, f"{name}_channels")):
                    where.append(address)
                    value.append(amount)
        where, value = last_of_each(np.array(where, int),
                                    np.array(value, float))
        return Piece(where=where, factor=value,
                     follow=np.full(len(where), -1))

    # -- movements -----------------------------------------------------------

    def _movement_block(self, lane, block):
        rig = self.rig
        fixtures, lamps = self._lamps_of(lane, True)
        numbers, tail = self._layout(lambda: self._movement_layout(lamps),
                                     lane, "movement")
        grid = head_grid(rig.config, fixtures, [block])
        count = len(lamps)
        nth, of = np.array([head_place(block, grid, number, len(fixtures))
                            for number, _, _ in lamps],
                           float).reshape(count, 2).T
        plane = self.planes.get(block.target_plane_name) \
            if block.target_plane_name else None
        shape = block.effect_type if block.effect_type in heads.SHAPES \
            else "static"
        if plane is not None:
            centre = np.full((count, 2), 127.5)
            wide = high = 50.0
        else:
            centre = self._centre(block, numbers)
            wide, high = block.pan_amplitude, block.tilt_amplitude
        first, second = heads.frequencies(block.lissajous_ratio)
        full = np.ones(count)
        shift = block.phase_offset_degrees if block.phase_offset_enabled \
            else 0.0
        columns = {
            "nth": nth, "of": of, "shift": np.where(of > 1, shift, 0.0),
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
        return Piece(
            tail=tail, lamps=numbers, rows=count, columns=columns,
            shapes=np.full(count, heads.SHAPES.index(shape)),
            speed=parse_speed(block.effect_speed),
            cycles=movement_total_cycles(
                block.end_time - block.start_time,
                movement_seconds_per_bar(self.bpm_at(block.start_time)),
                parse_speed(block.effect_speed))
            if self.has_tracks else None)

    def _movement_layout(self, lamps):
        rig, tail = self.rig, [[], [], []]      # address, head, which byte
        for head, (_, _, n) in enumerate(lamps):
            lamp = rig.lamps[n]
            for part, name in enumerate(("pan", "pan_fine", "tilt",
                                         "tilt_fine")):
                for address in rig.all_at(lamp, getattr(
                        lamp, f"{name}_channels")):
                    for column, item in zip(tail, (address, head, part)):
                        column.append(item)
        return (np.array([n for _, _, n in lamps], int),
                last_of_each(*(np.array(c, int) for c in tail)))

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

    def _tracks_for(self, pieces) -> None:
        """The pose tracks of these movements in one go; equal figures share
        one."""
        waiting, keys_of = {}, []
        for piece in pieces:
            c = piece.columns
            figure = (int(piece.shapes[0]) if piece.rows else 0,
                      c["plane"][:1].tobytes(), bool(c["flat"][:1].any()),
                      min(piece.cycles, 1.0))
            stacked = np.column_stack([
                c[k] for k in ("nth", "of", "shift", "pan", "tilt", "wide",
                               "high", "f1", "f2", "low", "high_limit",
                               "metres")])
            keys = []
            for row, lamp in enumerate(piece.lamps.tolist()):
                key = (figure, lamp, stacked[row].tobytes())
                keys.append(key)
                if self.rig.has_track[lamp] and key not in self._figures \
                        and key not in waiting:
                    waiting[key] = piece, row
            keys_of.append(keys)
        if waiting:
            chosen = list(waiting.values())
            columns = {k: np.concatenate(
                [p.columns[k][r:r + 1] for p, r in chosen])
                for k in chosen[0][0].columns}
            shapes = np.array([p.shapes[r] for p, r in chosen])
            self._figures.update(zip(waiting, heads.figures(
                self.rig, columns, shapes,
                np.array([float(p.cycles) for p, _ in chosen]))))
        for piece, keys in zip(pieces, keys_of):
            piece.figures = [self._figures.get(k) for k in keys]
            self._choose_track(piece, piece.cycles)

    def _choose_track(self, piece, cycles) -> None:
        piece.ends = [f and f.end_of(cycles) for f in piece.figures]
        piece.track = _join_tracks(
            [f and f.track(cycles) for f in piece.figures])

    def follow_tempo(self, changed) -> None:
        """``changed``: [(movement, its number of cycles now)], where that is
        another one than before, as in every frame while the tempo glides.
        The track is the one DMXManager would choose now."""
        parts = []
        for piece, cycles in changed:
            before, piece.cycles = piece.cycles, cycles
            if cycles < 1.0 or before < 1.0:
                parts += [(piece, row) for row, f in enumerate(piece.figures)
                          if f is not None]
        if parts:
            rows = {}
            for piece, row in parts:
                rows.setdefault(id(piece), (piece, []))[1].append(row)
            columns = {k: np.concatenate(
                [p.columns[k][r] for p, r in rows.values()])
                for k in parts[0][0].columns}
            shapes = np.concatenate([p.shapes[r] for p, r in rows.values()])
            for (piece, row), figure in zip(parts, heads.figures(
                    self.rig, columns, shapes,
                    np.array([p.cycles for p, _ in parts], float))):
                piece.figures[row] = figure
                piece.ends = None
        for piece, cycles in changed:
            if piece.ends is None or piece.ends != [
                    f and f.end_of(cycles) for f in piece.figures]:
                self._choose_track(piece, cycles)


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
