"""From lanes to one frame.

``Program`` holds lanes in their order. What a block does on its lane is
worked out once and kept (``LevelPart``, ``ColourPart``, ``MovePart``,
``SpecialPart``: channel numbers, factors and the numbers its effect needs).

Between two edges (a block starts, ends, or a fade does) the same blocks run.
For that time an ``Epoch`` puts their parts together: which blocks calculate
together, which write is the last on each channel, and where its value comes
from. A frame is then: the effects, the fades, and one write of all channels.

``Epoch.v`` is the row of values everything is taken from:

    [0] always 1   [1 ...] the pixel levels of the last frame
    [...] levels of the running dimmer effects   [...] faded values
    [...] pan, pan fine, tilt, tilt fine of the running movements, then of
          the heads whose movements fade over each other

A channel is then ``factor * v[from]``, cut to a whole number.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import OrderedDict
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from config.models import primary_group
from effects import get_bpm, parse_speed
from effects.spread import is_spread, place
from effects.dimmer_effects import DIMMER_REGISTRY
from utils.artnet.dmx_manager import rgb_to_color_wheel
from utils.matrix_grid import lane_grid, segment_channels
from utils.orientation import calculate_pan_tilt, fixture_rotation_matrix
from utils.timeline_sampling import (
    LaneSublanePlan, SUBLANE_ATTRS, clamp_ramps, visible_layers)
from utils.yoke import solver_aim_dmx

from . import levels, moves
from .rig import (
    FADE, HALF, KEEP, OWN, RigTable, WHEEL_NEAREST, WHEEL_SET)

KINDS = tuple(SUBLANE_ATTRS.values())
EPOCHS_KEPT = 256


def _join(arrays, dtype=float) -> np.ndarray:
    arrays = list(arrays)
    return np.concatenate(arrays) if arrays else np.empty(0, dtype)


# -- time --------------------------------------------------------------------

class Clock:
    """What time it is for some lanes: the song, or a loop of the Live tab."""

    def __init__(self, structure=None):
        self.structure = structure
        self.now = 0.0


class Sublane:
    """The blocks of one kind on a lane, and when something changes."""

    def __init__(self, blocks: Sequence, kind: str):
        self.kind = kind
        self.entries = []
        edges = set()
        for entry in LaneSublanePlan(blocks).entries:
            block = entry.block
            start, end = block.start_time, block.end_time
            if not start < end:
                continue
            fade_in, fade_out = clamp_ramps(entry.ramp_in, entry.ramp_out,
                                            end - start)
            self.entries.append((block, start, end, fade_in, fade_out))
            edges.update((start, end))
            # Half way, too: what only one of two colours writes changes
            # hands there.
            if fade_in > 0:
                edges.update((start + fade_in, start + fade_in / 2))
            if fade_out > 0:
                edges.update((end - fade_out, end - fade_out / 2))
        self.edges = sorted(edges)
        self._layers: Dict[int, list] = {}

    @staticmethod
    def weight(entry, t: float) -> float:
        _block, start, end, fade_in, fade_out = entry
        weight = 1.0
        if fade_in > 0 and t - start < fade_in:
            weight = min(weight, (t - start) / fade_in)
        if fade_out > 0 and end - t < fade_out:
            weight = min(weight, (end - t) / fade_out)
        return max(0.0, min(1.0, weight))

    def layers(self, t: float) -> List[Tuple[tuple, float]]:
        """[(entry, weight at t)] bottom up, for a time between two edges."""
        turn = bisect_right(self.edges, t)
        found = self._layers.get(turn)
        if found is None:
            found = self._layers[turn] = visible_layers(
                [(e, self.weight(e, t)) for e in self.entries
                 if e[1] <= t < e[2]])
        return found


# -- parts -------------------------------------------------------------------

class Layout:
    """The channels a kind of block writes on the lamps of a lane."""

    def __init__(self, lamps, name: str, *more: str):
        parts = [(p, lamp, getattr(lamp.model, name))
                 for p, lamp in enumerate(lamps) if lamp is not None]
        self.channel = _join((lamp.base + m.offset for _p, lamp, m in parts),
                             np.int64)
        self.lamp = _join((np.full(len(m.offset), p) for p, _lamp, m
                           in parts), np.int64)
        for field in ("first", "next", *more):
            setattr(self, field, _join((getattr(m, field) for _p, _l, m
                                        in parts), np.int64))
        self.count = len(self.channel)


class LevelPart:
    """A dimmer block. ``source``: which of its levels each channel takes,
    -1 where it is constant."""

    def __init__(self, lane: "Lane", block):
        self.block = block
        effect = block.effect_type
        if effect not in DIMMER_REGISTRY:
            effect = "static"
        count = len(lane.lamps)
        layout = lane.layout("dimmer")
        self.start = block.start_time
        self.speed = parse_speed(block.effect_speed)
        intensity = float(block.intensity)
        spread = is_spread(block)
        self.sparkle = None

        def number(values):
            return np.asarray(values, dtype=float)

        # Which levels there are, and which one a pixel of a lamp takes.
        if effect == "static" or (count <= 1 and not spread and effect in (
                "ping_pong", "random_stroke")):
            effect = None
        numbers = {}
        if effect is None:
            self.count, by_pixel = 0, None
        elif effect in levels.UNIFORM:
            self.count = 1
            by_pixel = np.zeros_like(lane.pixel_of)
            by_sparkle = by_pixel
        elif spread:
            places = lane.places(block)
            different = sorted(set(places))
            where = {p: n for n, p in enumerate(different)}
            by_pixel = np.array([where[p] for p in places], dtype=np.int64)
            by_sparkle = None
            at, of = (number([p[n] for p in different]) for n in (0, 1))
            self.count = len(different)
            if effect == "fill":
                if block.spread == "centre":
                    at, of = of - 1 + at, 2 * of - 1
                at, of = at + 1, of + 2
            numbers = {"place": at, "count": of}
            if effect == "fill":
                numbers["whole"] = np.zeros(self.count, bool)
            elif effect == "pulse":
                numbers["share"] = np.where(of > 1, at / of, 0.0)
            elif effect == "sparkle":
                self.sparkle = lane.sparkle(
                    tuple(f"{lane.grid(block).seed} {p[0]}_seg0"
                          for p in different))
            elif of.max() <= 1 and effect in ("ping_pong", "random_stroke"):
                effect, self.count, by_pixel = None, 0, None
        elif effect in levels.BY_LAMP:
            self.count = count
            by_pixel, by_sparkle = lane.pixel_of, None
            at = np.arange(count, dtype=float)
            numbers = {"place": at, "count": np.full(count, float(count))}
            if effect == "pulse":
                numbers["share"] = at / count \
                    if block.phase_offset_per_fixture and count > 1 \
                    else np.zeros(count)
        elif effect == "sparkle":
            self.count = len(lane.sparkle_lamp)
            by_pixel = lane.sparkle_first[lane.pixel_of] + lane.pixel
            by_sparkle = lane.sparkle_first
            self.sparkle = lane.sparkle(tuple(
                f"{lane.fixtures[p].name}_seg{n}" for p, n in zip(
                    lane.sparkle_lamp.tolist(), lane.sparkle_nth.tolist())))
        else:
            self.count = len(lane.pixel)
            by_pixel, by_sparkle = np.arange(self.count), None
            segmented = lane.segmented[lane.pixel_of]
            at = np.where(segmented, lane.pixel, lane.pixel_of).astype(float)
            of = np.where(segmented, lane.segments[lane.pixel_of],
                          count).astype(float)
            if effect == "chase" and block.chase_scope == "global":
                at = np.where(segmented, lane.pixel_of * of + at, at)
                of = np.where(segmented, of * count, of)
            numbers = {"place": at, "count": of}
            if effect == "fill":
                numbers["whole"] = ~segmented
        if effect == "chase":
            numbers["tail"] = np.maximum(1, numbers["count"] // 2)
        elif effect == "waterfall":
            offset, seed = np.zeros(self.count), np.zeros(self.count)
            drifts = np.zeros(self.count)
            if not spread:
                drifts = lane.segmented[lane.pixel_of].astype(float)
                for n in np.flatnonzero(drifts).tolist():
                    offset[n], seed[n] = lane.waterfall[lane.pixel_of[n]]
            numbers.update(offset=offset, seed=seed, drifts=drifts,
                           alone=(drifts == 0) & (numbers["count"] <= 1),
                           down=np.full(self.count,
                                        block.direction == "down"))
        self.effect = effect
        self.numbers = numbers
        if self.count:
            numbers["speed"] = np.full(self.count, self.speed)
            numbers["start"] = np.full(self.count, float(self.start))
            if effect in ("cascade", "fade"):
                numbers["length"] = np.array(
                    [float(block.end_time - block.start_time)])
                numbers["build"] = np.array([float(block.build_fraction)])
                numbers["out"] = np.array([block.direction == "out"])

        # The channels.
        segment, fixed = layout.segment, lane.fixed
        self.factor = np.where(fixed >= 0, fixed, np.where(
            fixed == -1.0, float(int(intensity)), intensity))
        moving = fixed == -2.0
        if by_pixel is None:
            self.source = np.full(layout.count, -1)
            self.pixels = np.full(lane.level_count, -1)
        else:
            if effect == "sparkle" and by_sparkle is not None:
                own = by_sparkle[layout.lamp] + np.maximum(layout.sparkle, 0)
            else:
                own = by_pixel[lane.pixel_first[layout.lamp]
                               + np.maximum(segment, 0)]
            self.source = np.where(moving, own, -1)
            self.pixels = by_pixel[lane.level_pixel]
        self.moves = (self.source >= 0).astype(np.int64)
        self.pixels_move = (self.pixels >= 0).astype(np.int64)
        # What is constant takes the 1 at place 0.
        self.source = self.source + 1 - self.moves
        self.pixels = self.pixels + 1 - self.pixels_move


class ColourPart:
    def __init__(self, lane: "Lane", block):
        self.layout = lane.layout(
            "colour_wheel" if block.color_mode == "Wheel" else "colour")
        red, green, blue, white = (block.red, block.green, block.blue,
                                   block.white)
        mixed = [min(255, c + white) if white > 0 else c
                 for c in (red, green, blue)]
        what = np.array([
            red, green, blue, *mixed, white, block.amber, block.cyan,
            block.magenta, block.yellow, block.uv, block.lime, 0.0,
            int(block.color_wheel_position)], dtype=float)
        if block.color_mode != "Wheel":
            what[WHEEL_NEAREST] = rgb_to_color_wheel(red, green, blue)
        self.factor = what[self.layout.what]


class SpecialPart:
    def __init__(self, lane: "Lane", block):
        layout = lane.layout("special")
        self.factor = np.array([
            float(min(255, block.gobo_index * 25)),
            128.0 if block.prism_enabled else 0.0,
            float(block.focus), float(block.zoom)])[layout.what]


class MovePart:
    """A movement block: one row of numbers for each head."""

    def __init__(self, lane: "Lane", block):
        config = lane.program.rig.config
        self.shape = block.effect_type \
            if block.effect_type in moves.SHAPES else "static"
        total = len(lane.lamps)
        plane = lane.planes.get(block.target_plane_name) \
            if block.target_plane_name and lane.planes else None
        spot = None
        if plane is None and block.target_spot_name:
            spot = config.spots.get(block.target_spot_name)
        point = None
        if plane is None:
            point = (spot.x, spot.y, spot.z) if spot is not None \
                else getattr(block, "target_point", None)
        ratio = block.lissajous_ratio.split(":")
        try:
            ratio = int(ratio[0]), int(ratio[1])
        except (ValueError, IndexError):
            ratio = 1, 2
        shifted = block.phase_offset_enabled and total > 1
        metres = block.pan_amplitude / 20.0
        rows, planes, self.lamps, self.positions = [], [], [], []
        for index, lamp in enumerate(lane.lamps):
            if lamp is None or not (lamp.map.pan_channels
                                    or lamp.map.tilt_channels):
                continue
            fm, f = lamp.map, lamp.fixture
            fine = (bool(fm.pan_fine_channels), bool(fm.tilt_fine_channels))
            pan, tilt = block.pan, block.tilt
            wide, high = block.pan_amplitude, block.tilt_amplitude
            on_plane = [0.0] * moves.PLANE_FIELDS
            if plane is not None or point:
                group = primary_group(config, f)
                mounting, yaw, pitch, roll = \
                    f.get_effective_orientation(group)
                z = f.get_effective_z(group)
                if plane is not None:
                    pan = tilt = 127.5
                    wide = high = 50.0
                    on_plane = [
                        *plane.point, *(metres * c for c in plane.u_axis),
                        *(metres * c for c in plane.v_axis),
                        *fixture_rotation_matrix(yaw, pitch, roll).ravel(),
                        f.x, f.y, z]
                else:
                    pan, tilt = solver_aim_dmx(*calculate_pan_tilt(
                        f.x, f.y, z, *point, mounting, yaw, pitch, roll,
                        fm.pan_range, fm.tilt_range),
                        fm.pan_range, fm.tilt_range, fine)
            degrees = block.phase_offset_degrees
            rows.append((
                index * (degrees * np.pi / 180.0) if shifted else 0.0,
                index * degrees / 360.0 if shifted else 0.0,
                pan, tilt, wide, high, *ratio,
                2 * index / (total - 1) - 1 if total > 1 else 0.0,
                block.pan_min, block.pan_max, block.tilt_min, block.tilt_max,
                fm.pan_range, fm.tilt_range, *fine,
                lamp.mover >= 0 and lane.program.rig.movers.flipped[
                    lamp.mover],
                block.start_time, block.end_time - block.start_time,
                parse_speed(block.effect_speed), plane is not None))
            planes.append(on_plane)
            self.lamps.append(lamp)
            self.positions.append(index)
        self.count = len(rows)
        self.table = np.array(rows, dtype=float).reshape(
            -1, len(moves.FIELDS)).T
        self.plane = np.array(planes, dtype=float).reshape(
            -1, moves.PLANE_FIELDS).T
        self.length = block.end_time - block.start_time
        self.start = block.start_time
        self.speed = parse_speed(block.effect_speed)
        row_of = {p: n for n, p in enumerate(self.positions)}
        layout = lane.layout("movement")
        self.row = np.array([row_of[p] for p in layout.lamp.tolist()],
                            dtype=np.int64)
        self.mover = np.array([lamp.mover for lamp in self.lamps],
                              dtype=np.int64)
        self.referenced = np.array([lamp.referenced for lamp in self.lamps],
                                   dtype=bool)
        self._tracks: Dict[object, tuple] = {}

    def cycles(self, bpm: float) -> float:
        """effects.timing.movement_total_cycles."""
        return (self.length / (60.0 / bpm * 4)) * self.speed * 0.25

    def track(self, bpm: float):
        """(x, pan, tilt, first sample of each row, samples of each row) of
        the tracks of all rows, one after another."""
        cycles = self.cycles(bpm)
        key = moves.cycle_key(cycles)
        found = self._tracks.get(key)
        if found is None:
            wanted = np.flatnonzero(self.referenced)
            r = numbers_of(self.table)
            built = moves.tracks(self.shape, r, self.plane,
                                 np.full(self.count, cycles), wanted)
            xs, us, vs, sizes = [], [], [], []
            for row in range(self.count):
                track = built.get(row)
                x, u, v = track[:3] if track else ((0.0,), (0.0,), (0.0,))
                if len(x) == 1:         # a fixed aim
                    x, u, v = (0.0, 1.0), u * 2, v * 2
                xs += x
                us += u
                vs += v
                sizes.append(len(x))
            if len(self._tracks) > 16:      # the tempo changes all the time
                self._tracks.clear()
            found = self._tracks[key] = (
                np.array(xs), np.array(us), np.array(vs),
                np.array(sizes, dtype=np.int64))
        return found


def numbers_of(table: np.ndarray) -> Dict[str, np.ndarray]:
    r = dict(zip(moves.FIELDS, table))
    for name in ("pan_fine", "tilt_fine", "flipped", "on_plane"):
        r[name] = r[name] > 0
    return r


PARTS = {"dimmer": LevelPart, "colour": ColourPart, "movement": MovePart,
         "special": SpecialPart}


class Lane:
    """Fixtures with the blocks that run on them."""

    def __init__(self, program: "Program", fixtures, envelopes, clock: Clock,
                 space=0, planes=None):
        self.program = program
        self.fixtures = sorted(fixtures, key=lambda f: f.x)
        self.lamps = [program.rig.lamp(f) for f in self.fixtures]
        self.clock = clock
        self.planes = planes or {}
        self.envelopes = envelopes
        self.space = space
        self._layouts: Dict[str, Layout] = {}
        self._sparkles: Dict[tuple, levels.Sparkle] = {}
        self._parts: Dict[tuple, object] = {}
        self._grids: Dict[int, object] = {}
        self._pixels()
        self.sublanes: Dict[str, Sublane] = {}
        self.refresh()

    def _pixels(self) -> None:
        """Pixels of the lane one after another: ``pixel_of`` its lamp,
        ``pixel`` its number there."""
        models = [lamp.model if lamp else None for lamp in self.lamps]
        self.segmented = np.array([bool(m and m.segmented) for m in models],
                                  dtype=bool)
        self.segments = np.array([m.segments if m else 1 for m in models],
                                 dtype=np.int64)
        sparkles = np.array([m.sparkles if m else 1 for m in models],
                            dtype=np.int64)

        def spread_out(counts):
            first = np.cumsum(counts) - counts
            lamp = np.repeat(np.arange(len(counts)), counts)
            return first, lamp, np.arange(int(counts.sum())) - first[lamp]
        self.pixel_first, self.pixel_of, self.pixel = \
            spread_out(self.segments)
        self.sparkle_first, self.sparkle_lamp, self.sparkle_nth = \
            spread_out(sparkles)
        self.waterfall = {p: levels.waterfall_seed(self.fixtures[p].name)
                          for p in np.flatnonzero(self.segmented).tolist()}
        self.fixed = _join((m.dimmer.fixed for m in models if m))
        # The pixels whose level goes into the colours.
        inside = np.array([bool(m and m.in_colour) for m in models],
                          dtype=bool)
        self.level_pixel = np.flatnonzero(inside[self.pixel_of])
        self.level_count = len(self.level_pixel)
        self.level_ids, self.level_first = self.program.level_ids(
            self.space, [lamp for lamp, m in zip(self.lamps, models)
                         if m and m.in_colour])
        dimmed = np.array([bool(m and m.has_dimmer) for m in models])
        self.level_fades = np.where(
            dimmed[self.pixel_of[self.level_pixel]], OWN, FADE) \
            if self.level_count else np.empty(0, np.int64)

    def layout(self, name: str) -> Layout:
        found = self._layouts.get(name)
        if found is None:
            more = {"dimmer": ("segment", "sparkle")}.get(name, ("what",))
            if name.startswith("colour"):
                more = ("what", "pixel")
            found = self._layouts[name] = Layout(self.lamps, name, *more)
            if name.startswith("colour"):
                # Which pixel level each channel takes; the last is none.
                first = np.array(
                    [self.level_first.get(lamp.number, 0) if lamp else 0
                     for lamp in self.lamps], dtype=np.int64)
                found.level = np.where(
                    found.pixel >= 0, first[found.lamp] + found.pixel, -1)
        return found

    def sparkle(self, seeds: tuple) -> levels.Sparkle:
        found = self._sparkles.get(seeds)
        if found is None:
            found = self._sparkles[seeds] = levels.Sparkle(list(seeds))
        return found

    def grid(self, block):
        return lane_grid(self.program.rig.config, self.fixtures, [block])

    def places(self, block) -> list:
        """The place of every pixel for a spread."""
        grid = self.grid(block)
        found = []
        for index, lamp in enumerate(self.lamps):
            if lamp is None:
                found.append((0, 1))
                continue
            segments = None
            fm = lamp.map
            if lamp.model.segmented:
                segments = segment_channels(
                    [fm.red_channels, fm.green_channels, fm.blue_channels,
                     fm.white_channels] if lamp.model.has_colour_pixels
                    else [fm.dimmer_channels], lamp.model.segments)
            found += grid.places(index, block.spread, block.spread_mirror,
                                 block.spread_blocks, segments)
        return found

    def refresh(self) -> None:
        """The blocks were moved, added or removed."""
        envelopes = tuple(self.envelopes)
        self.sublanes = {}
        for attribute, kind in SUBLANE_ATTRS.items():
            blocks = [b for envelope in envelopes for b in
                      tuple(getattr(envelope, attribute, None) or ())]
            if blocks:
                self.sublanes[kind] = Sublane(blocks, kind)

    def part(self, kind: str, block):
        key = (kind, id(block))
        found = self._parts.get(key)
        if found is None:
            found = self._parts[key] = PARTS[kind](self, block)
            found.kept_for = block      # so that its id stays its own
        return found

    def forget(self, block) -> None:
        """``block`` was changed."""
        for kind in KINDS:
            self._parts.pop((kind, id(block)), None)


# -- a stretch of time with the same blocks ------------------------------------

class Folds:
    """Layers that fade over each other: for each of ``count`` values from
    ``first`` on its layers bottom up (utils.timeline_sampling.
    blend_channels)."""

    def __init__(self, whole: bool):
        self.whole = whole      # cut and round to whole numbers
        self.steps: List[list] = []
        self.first = self.count = 0

    def add(self, depth: int, at, source, factor, how, layer: int) -> None:
        while len(self.steps) <= depth:
            self.steps.append([])
        self.steps[depth].append((at, source, factor, how,
                                  np.full(len(at), layer)))

    def close(self, first: int) -> None:
        self.first = first
        self.steps = [tuple(_join(c) for c in zip(*step))
                      for step in self.steps if step]
        self.steps = [(at.astype(np.int64), source.astype(np.int64), factor,
                       how == OWN, how == HALF, how == KEEP,
                       layer.astype(np.int64))
                      for at, source, factor, how, layer in self.steps]

    def run(self, v, weights) -> None:
        if not self.count:
            return
        total = np.zeros(self.count)
        for at, source, factor, own, half, keep, layer in self.steps:
            new = v[source] * factor
            if self.whole:
                new = np.trunc(np.minimum(np.maximum(new, 0.0), 255.0))
            w = weights[layer]
            w = np.where(own, 1.0, np.where(half, w >= 0.5, np.where(
                keep, 0.0, w)))
            total[at] = total[at] * (1.0 - w) + new * w
        if self.whole:
            np.floor(total + 0.5, out=total)
        v[self.first:self.first + self.count] = total


class HeadFolds:
    """Movements that fade over each other (DMXManager.
    _apply_movement_layers): each head goes from the aim of the lower block to
    that of the upper one. The results are rows of their own, after the ones
    of the blocks."""

    def __init__(self):
        self.steps: List[list] = []
        self.count = 0

    def add(self, rows, layers) -> int:
        """``rows``: the rows of the same heads in each block, bottom up.
        Returns the first row of the result, counted from 0."""
        first, count = self.count, len(rows[0])
        for depth, (row, layer) in enumerate(zip(rows, layers)):
            while len(self.steps) <= depth:
                self.steps.append([])
            self.steps[depth].append((np.arange(first, first + count), row,
                                      np.full(count, layer)))
        self.count += count
        return first

    def close(self) -> None:
        self.steps = [tuple(_join(c) for c in zip(*step))
                      for step in self.steps]
        self.rows = _join((row for _at, row, _layer in self.steps), np.int64)

    def run(self, values, weights) -> np.ndarray:
        total = np.empty(self.count)
        for depth, (at, row, layer) in enumerate(self.steps):
            if depth:
                w = weights[layer]
                total[at] = total[at] * (1.0 - w) + values[row] * w
            else:
                total[at] = values[row]
        return total


class Epoch:
    def __init__(self, program: "Program", times: Dict[Clock, float]):
        self.program = program
        rig = program.rig
        clocks = self.clocks = []
        clock_number: Dict[int, int] = {}

        def number_of(clock):
            found = clock_number.get(id(clock))
            if found is None:
                found = clock_number[id(clock)] = len(clocks)
                clocks.append(clock)
            return found

        # Who runs.
        running = []
        by_effect: Dict[str, list] = {}
        by_shape: Dict[str, list] = {}
        level_total = program.level_total
        source_of = np.zeros(level_total + 1, dtype=np.int64)
        for lane in program.lanes:
            t = times[lane.clock]
            for kind, sublane in lane.sublanes.items():
                layers = sublane.layers(t)
                if not layers:
                    continue
                parts = [lane.part(kind, e[0]) for e, _w in layers]
                clock = number_of(lane.clock)
                running.append((lane, kind, clock, layers, parts))
                if kind == "dimmer":
                    source_of[lane.level_ids] = lane.level_ids + 1
                    for part in parts:
                        if part.effect:
                            by_effect.setdefault(part.effect, []).append(
                                (part, clock))
                elif kind == "movement":
                    for part in parts:
                        by_shape.setdefault(part.shape, []).append(
                            (part, clock))

        # The levels, the same effects side by side.
        at = 1 + level_total
        base: Dict[int, int] = {}
        self.kernels, self.sparkles, self.strokes = [], [], []
        for effect, members in by_effect.items():
            first = at
            for part, clock in members:
                base[id(part)] = at
                if effect == "sparkle":
                    self.sparkles.append((at, at + part.count, part, clock))
                elif effect == "random_stroke":
                    self.strokes.append((at, at + part.count, part, clock,
                                         part.numbers))
                at += part.count
            if effect in levels.KERNELS:
                numbers = {name: _join(p.numbers[name] for p, _c in members)
                           for name in members[0][0].numbers}
                self.kernels.append((
                    levels.KERNELS[effect], first, at, numbers.pop("start")
                    if effect != "waterfall" else numbers["start"],
                    np.repeat([c for _p, c in members],
                              [p.count for p, _c in members]), numbers))

        # The heads, the same shapes side by side.
        self.rows = sum(p.count for ps in by_shape.values() for p, _c in ps)
        self.shapes, self.moving = [], []
        row_at: Dict[int, int] = {}
        row = 0
        for shape, members in by_shape.items():
            first = row
            for part, _clock in members:
                row_at[id(part)] = row
                row += part.count
            self.moving += members
            if row > first:
                self.shapes.append((moves.SHAPES[shape], first, row))
        if self.rows:
            parts = [p for p, _c in self.moving]
            counts = [p.count for p in parts]
            self.numbers = numbers_of(np.concatenate(
                [p.table for p in parts], axis=1))
            self.shape_numbers = [
                {k: v[a:b] for k, v in self.numbers.items()}
                for _f, a, b in self.shapes]
            self.planes = moves.on_planes(self.numbers, np.concatenate(
                [p.plane for p in parts], axis=1))
            self.row_clock = np.repeat([c for _p, c in self.moving], counts)

        # The writes in their order.
        pixels = Folds(whole=False)
        faded = Folds(whole=True)
        self.head_folds = HeadFolds()
        self.layers: List[tuple] = []
        channel, source, factor = [], [], []
        head = []       # (place in these lists, rows, pan or tilt)
        self.row_of_mover = np.full(rig.movers.count, -1, dtype=np.int64)
        later = []      # places in ``source`` that take faded values
        for lane, kind, clock, layers, parts in running:
            part = parts[-1]
            single = len(layers) == 1 and layers[0][1] >= 1.0
            if kind == "movement":
                if part.count:
                    layout = lane.layout("movement")
                    begin = row_at[id(part)]
                    if len(layers) > 1:
                        begin = self.rows + self.head_folds.add(
                            [row_at[id(p)] + np.arange(p.count)
                             for p in parts],
                            [len(self.layers) + n
                             for n in range(len(layers))])
                        self.layers += [(*e[1:], clock) for e, _w in layers]
                    channel.append(layout.channel)
                    factor.append(np.ones(layout.count))
                    head.append((len(source), begin + part.row, layout.what))
                    source.append(None)
                    known = part.referenced & (part.mover >= 0)
                    self.row_of_mover[part.mover[part.mover >= 0]] = -1
                    self.row_of_mover[part.mover[known]] = \
                        begin + np.flatnonzero(known)
                continue
            if kind == "special":
                layout = lane.layout("special")
                channel.append(layout.channel)
                source.append(np.zeros(layout.count, np.int64))
                factor.append(part.factor)
                continue
            if single:
                if kind == "dimmer":
                    layout = lane.layout("dimmer")
                    begin = base.get(id(part), 0)
                    source.append(part.source + begin * part.moves)
                    if lane.level_count:
                        source_of[lane.level_ids] = \
                            part.pixels + begin * part.pixels_move
                else:
                    layout = part.layout
                    source.append(source_of[layout.level])
                channel.append(layout.channel)
                factor.append(part.factor)
                continue
            # Several layers, or one that fades.
            numbers = [len(self.layers) + n for n in range(len(layers))]
            self.layers += [(e[1], e[2], e[3], e[4], clock)
                            for e, _w in layers]
            if kind == "dimmer":
                layout = lane.layout("dimmer")
                begins = [base.get(id(p), 0) for p in parts]
                sources = [p.source + b * p.moves
                           for p, b in zip(parts, begins)]
                if lane.level_count:
                    places = pixels.count + np.arange(lane.level_count)
                    ones = np.ones(lane.level_count)
                    for depth, (p, b) in enumerate(zip(parts, begins)):
                        pixels.add(depth, places,
                                   p.pixels + b * p.pixels_move, ones,
                                   lane.level_fades if depth == 0
                                   else np.full(lane.level_count, FADE),
                                   numbers[depth])
                    source_of[lane.level_ids] = -1 - places
                    pixels.count += lane.level_count
                alike = True
            else:
                layout = parts[0].layout
                sources = [source_of[p.layout.level] for p in parts]
                alike = all(p.layout is layout for p in parts)
            if alike:
                channels, count = layout.channel, layout.count
                places = faded.count + np.arange(count)
                for depth, (p, s) in enumerate(zip(parts, sources)):
                    faded.add(depth, places, s, p.factor,
                              layout.next if depth else layout.first,
                              numbers[depth])
            else:
                channels = self._different(faded, layers, parts, sources,
                                           numbers)
                count = len(channels)
                places = faded.count + np.arange(count)
            faded.count += count
            later.append(len(source))
            channel.append(channels)
            source.append(places)
            factor.append(np.ones(count))

        # Now the places of what was calculated are known.
        pixels_at = at
        at += pixels.count
        faded_at = at
        at += faded.count
        self.heads_at = at
        for n in later:
            source[n] = source[n] + faded_at
        self.head_folds.close()
        self.all_rows = self.rows + self.head_folds.count
        for n, rows, what in head:
            source[n] = self.heads_at + rows + self.all_rows * what
        self.v = np.zeros(at + 4 * self.all_rows)
        self.v[0] = 1.0

        def settle(sources):
            return np.where(sources < 0, pixels_at - 1 - sources, sources)
        self.kept_levels = settle(source_of[:-1])
        pixels.close(pixels_at)
        faded.close(faded_at)
        faded.steps = [(a, settle(s), *rest) for a, s, *rest in faded.steps]
        self.pixels, self.faded = pixels, faded
        if self.layers:
            start, end, fade_in, fade_out, clock = map(
                np.array, zip(*self.layers))
            self.fades = (start, end, fade_in > 0, np.where(
                fade_in > 0, fade_in, 1.0), fade_out > 0, np.where(
                fade_out > 0, fade_out, 1.0), clock)

        # The last write on a channel counts.
        channel = _join(channel, np.int64)
        source, factor = _join(source, np.int64), _join(factor)
        last = np.full(rig.size, -1, dtype=np.int64)
        last[channel] = np.arange(len(channel))
        claimed = np.flatnonzero(last >= 0)
        last = last[claimed]
        source, factor = settle(source[last]), factor[last]
        moving = source > 0
        self.row = program.idle.copy()
        self.mask = program.idle_mask.copy()
        self.mask[claimed] = True
        still = ~moving
        self.row[claimed[still]] = np.clip(factor[still], 0, 255).astype(
            np.uint8)
        self.channel = claimed[moving]
        self.source, self.factor = source[moving], factor[moving]
        self._tempo = None
        self.referenced = np.flatnonzero(self.row_of_mover >= 0)
        self.reference_rows = self.row_of_mover[self.referenced]
        # The rows whose tracks are read: also those of a fold's blocks.
        self.track_rows = self.reference_rows
        if self.head_folds.count:
            self.track_rows = np.concatenate([
                self.reference_rows[self.reference_rows < self.rows],
                self.head_folds.rows])

    def _different(self, faded, layers, parts, sources, numbers):
        """Layers that do not write the same channels (a colour wheel set by
        hand next to a mixed colour): the channels they leave behind."""
        modes = [dict(zip(p.layout.channel.tolist(), zip(
            s.tolist(), p.factor.tolist(), p.layout.first.tolist(),
            p.layout.next.tolist()))) for p, s in zip(parts, sources)]
        kept: Dict[int, int] = {}
        steps = []
        for depth, (own, (_e, w)) in enumerate(zip(modes, layers)):
            step = {}
            for channel, (source, factor, first, following) in own.items():
                step[channel] = (source, factor, following
                                 if channel in kept else first)
                kept[channel] = following
            for channel in list(kept):
                if channel in own:
                    continue
                if kept[channel] == FADE and self._scales(modes, channel):
                    step[channel] = (0, 0.0, FADE)
                elif w < 0.5:
                    step[channel] = (0, 0.0, KEEP)
                else:
                    del kept[channel]
            steps.append(step)
        channels = sorted(kept)
        for depth, step in enumerate(steps):
            here = [(n, *step[c]) for n, c in enumerate(channels)
                    if c in step]
            if here:
                n, source, factor, how = zip(*here)
                faded.add(depth, faded.count + np.array(n),
                          np.array(source), np.array(factor), np.array(how),
                          numbers[depth])
        return np.array(channels, dtype=np.int64)

    @staticmethod
    def _scales(modes, channel) -> bool:
        return any(own[channel][2] == FADE for own in modes if channel in own)

    # -- a frame ----------------------------------------------------------

    def tempo(self, bpms) -> None:
        """What depends on the tempo of the clocks."""
        self._tempo = bpms
        self.beat = np.array([60.0 / b for b in bpms])
        if not self.rows:
            return
        self.cycles = np.array([p.cycles(bpms[c]) for p, c in self.moving])
        counts = [p.count for p, _c in self.moving]
        self.row_cycles = np.repeat(self.cycles, counts)
        tracks = [p.track(bpms[c]) for p, c in self.moving]
        x, u, w, sizes = (np.concatenate(parts) for parts in zip(*tracks))
        row = np.repeat(np.arange(self.rows), sizes)
        self.track_x, self.track_pan, self.track_tilt = x, u, w
        # Each row gets a range of its own: one search for all.
        self.track_step = 2.0 + float(x.max(initial=0.0))
        self.track_key = x + self.track_step * row
        self.track_first = np.cumsum(sizes) - sizes
        self.track_last = self.track_first + sizes - 2
        self.track_end = x[self.track_last + 1]
        self.row_cyclic = self.row_cycles >= 1.0

    def run(self, before: Optional[np.ndarray]) -> None:
        """One frame at the times of the clocks. ``before``: the pixel
        levels of the frame before."""
        v, program = self.v, self.program
        now = np.array([c.now for c in self.clocks])
        bpms = [get_bpm(c.structure, c.now) for c in self.clocks]
        if bpms != self._tempo:
            self.tempo(bpms)
        beat = self.beat
        if program.level_total:
            v[1:1 + program.level_total] = before
        for kernel, a, b, start, clock, numbers in self.kernels:
            v[a:b] = kernel(now[clock] - start, beat[clock], numbers)
        for a, b, part, clock in self.sparkles:
            part.sparkle.write(v[a:b], float(now[clock]) - part.start,
                               part.speed)
        for a, b, part, clock, numbers in self.strokes:
            t = float(now[clock]) - part.start
            line = np.empty(int(numbers["count"][0]))
            levels.random_stroke(line, t, float(beat[clock]), part.start,
                                 part.speed)
            v[a:b] = line[numbers["place"].astype(np.int64)]
        weights = None
        if self.layers:
            start, end, ins, fade_in, outs, fade_out, clock = self.fades
            t = now[clock]
            weights = np.clip(np.minimum(
                np.where(ins, (t - start) / fade_in, 1.0),
                np.where(outs, (end - t) / fade_out, 1.0)), 0.0, 1.0)
            self.pixels.run(v, weights)
            self.faded.run(v, weights)
        if self.rows:
            self._move(now, weights)
        if program.level_total:
            before[:] = v[self.kept_levels]
        values = v[self.source] * self.factor
        np.maximum(values, 0.0, out=values)
        np.minimum(values, 255.0, out=values)
        self.row[self.channel] = values.astype(np.uint8)

    def _move(self, now, weights) -> None:
        r = self.numbers
        self.progress = progress = (now[self.row_clock] - r["start"]) \
            / r["length"]
        pan, tilt = np.empty(self.rows), np.empty(self.rows)
        for (shape, a, b), some in zip(self.shapes, self.shape_numbers):
            pan[a:b], tilt[a:b] = shape(progress[a:b], self.row_cycles[a:b],
                                        some)
        pan, tilt = moves.finish(pan, tilt, r, self.planes)
        self.weights = weights
        if self.head_folds.count:
            pan, tilt = (np.concatenate([p, self.head_folds.run(p, weights)])
                         for p in (pan, tilt))
        n, at = self.all_rows, self.heads_at
        for place, value in ((0, pan), (2, tilt)):
            coarse, fine = moves.split(value)
            self.v[at + place * n:at + (place + 1) * n] = coarse
            self.v[at + (place + 1) * n:at + (place + 2) * n] = fine

    def references(self) -> Tuple[np.ndarray, np.ndarray]:
        """(pan, tilt) of the track of each mover, NaN without one."""
        count = len(self.row_of_mover)
        pan, tilt = np.full(count, np.nan), np.full(count, np.nan)
        rows = self.track_rows
        if not len(self.referenced):
            return pan, tilt
        x = self.progress[rows] * self.row_cycles[rows]
        x = np.where(self.row_cyclic[rows], x % 1.0,
                     np.minimum(np.maximum(x, 0.0), self.track_end[rows]))
        i = np.searchsorted(self.track_key, x + self.track_step * rows,
                            side="right") - 1
        i = np.clip(i, self.track_first[rows], self.track_last[rows])
        a = self.track_x[i]
        width = self.track_x[i + 1] - a
        share = np.where(width > 0, (x - a) / np.where(width > 0, width, 1.0),
                         0.0)
        for out, track in ((pan, self.track_pan), (tilt, self.track_tilt)):
            found = track[i] + share * (track[i + 1] - track[i])
            if self.head_folds.count:
                of_blocks = np.empty(self.rows)
                of_blocks[rows] = found
                found = np.concatenate([of_blocks, self.head_folds.run(
                    of_blocks, self.weights)])[self.reference_rows]
            out[self.referenced] = found
        return pan, tilt


# -- all lanes ---------------------------------------------------------------

class Program:
    """Lanes in their order, the last one on top."""

    def __init__(self, rig: RigTable, idle: bool):
        self.rig = rig
        self.lanes: List[Lane] = []
        self.idle = np.zeros(rig.size, np.uint8)
        self.idle_mask = np.zeros(rig.size, bool)
        if idle:
            self._safe_idle()
        self.level_total = 0
        self._levels: Dict[tuple, Tuple[int, int]] = {}
        self.before = np.ones(0)
        self.epoch: Optional[Epoch] = None
        self._epochs: "OrderedDict[tuple, Epoch]" = OrderedDict()
        self._timing: Optional[list] = None

    def _safe_idle(self) -> None:
        """DMXManager._set_safe_idle_state."""
        for lamp in self.rig.lamps:
            fm = lamp.map
            for offsets, value in (
                    (fm.color_wheel_channels, 0), (fm.pan_channels, 127),
                    (fm.tilt_channels, 127), (fm.pan_fine_channels, 127),
                    (fm.tilt_fine_channels, 127)):
                for offset, one in [*((o, v) for o, v in
                                      fm.shutter_open.items()
                                      if offsets is fm.color_wheel_channels),
                                    *((o, value) for o in offsets)]:
                    self.idle[lamp.base + offset] = one
                    self.idle_mask[lamp.base + offset] = True

    def level_ids(self, space, lamps):
        """Places for the pixel levels of ``lamps``; the lanes of one space
        see each other's."""
        ids, first = [], {}
        for lamp in lamps:
            key = (space, lamp.number)
            if key not in self._levels:
                self._levels[key] = (self.level_total, lamp.model.segments)
                self.level_total += lamp.model.segments
            start, count = self._levels[key]
            first[lamp.number] = start
            ids.append(np.arange(start, start + count))
        return _join(ids, np.int64), first

    def set_lanes(self, lanes: List[Lane]) -> None:
        self.lanes = lanes
        self.changed()

    def changed(self) -> None:
        """Lanes or blocks changed: what they put together is void."""
        self._epochs.clear()
        self.epoch = None
        self._timing = None
        if len(self.before) != self.level_total:
            grown = np.ones(self.level_total)
            grown[:len(self.before)] = self.before
            self.before = grown

    def _edges(self) -> list:
        """[(clock, its edges)] of the clocks for which anything changes."""
        edges: Dict[int, tuple] = {}
        for lane in self.lanes:
            known = edges.setdefault(id(lane.clock), (lane.clock, set()))[1]
            for sublane in lane.sublanes.values():
                known.update(sublane.edges)
        return [(clock, sorted(known)) for clock, known in edges.values()]

    def epoch_at(self) -> Epoch:
        if self._timing is None:
            self._timing = self._edges()
        key = tuple([bisect_right(edges, clock.now)
                     for clock, edges in self._timing])
        found = self._epochs.get(key)
        if found is None:
            times = {}
            for turn, (clock, edges) in zip(key, self._timing):
                times[clock] = (edges[turn - 1] + edges[turn]) / 2 \
                    if 0 < turn < len(edges) else clock.now
            found = self._epochs[key] = Epoch(self, times)
            if len(self._epochs) > EPOCHS_KEPT:
                self._epochs.popitem(last=False)
        return found

    def render(self) -> Epoch:
        """The frame at the times of the clocks: ``row`` and ``mask`` of
        what comes back."""
        epoch = self.epoch = self.epoch_at()
        epoch.run(self.before)
        return epoch

    def prepare(self) -> None:
        """Everything the blocks will need, before they start."""
        for lane in self.lanes:
            for kind, sublane in lane.sublanes.items():
                for entry in sublane.entries:
                    part = lane.part(kind, entry[0])
                    if kind == "dimmer" and part.sparkle:
                        for step in range(3):
                            part.sparkle.step(step)
                    if kind == "movement" and part.count:
                        part.track(get_bpm(lane.clock.structure, entry[1]))
