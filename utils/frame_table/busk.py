"""What the Live tab puts on top of the song (utils/artnet/live_layer.py and
live_engine.py), as arrays.

A touch on the Live tab goes through the binders of today, which decide what
runs where; then everything is worked out anew in ``_compile``. Per frame
only what moves is calculated: running effects and shapes (a LaneSet of
their own), looks, the rainbow."""
from __future__ import annotations

import numpy as np

from effects.looks import LOOK_REGISTRY, Places, _still, hue_to_rgb
from utils.artnet.live_engine import (
    LiveEngine, LiveGroupEffectsBinder, LiveMovementBinder)
from utils.artnet.live_layer import (
    RAINBOW_PERIOD_S, RAINBOW_SPREAD, STROBE_MAX_HZ, STROBE_MIN_HZ,
    BuskStateSnapshot, _hex_to_rgb, aim_fixture_at_position)
from utils.artnet.look_writer import LookPlan
from utils.matrix_grid import group_grid
from utils.position_presets import compute_presets, group_has_movers

from .dimmers import SPARKLES
from .lanes import Lane, LaneSet

#: rgb_to_color_wheel as a table: colour and slot.
_WHEEL = np.array([(255, 255, 255), (255, 0, 0), (255, 255, 0),
                   (173, 216, 230), (0, 255, 0), (255, 170, 0),
                   (238, 130, 238), (0, 0, 255)], float)
_SLOTS = np.array([12, 37, 63, 88, 113, 138, 163, 188])
#: Random numbers of a running "sparkle" drawn ahead in one frame.
SPARKLES_PER_FRAME = 400
# What a channel can follow.
(RED, GREEN, BLUE, WHITE, WHITE_ONLY, CYAN, MAGENTA, YELLOW, DARK, WHEEL,
 MASTER, DIMMER, PLAIN) = range(13)


def wheel_slots(colours):
    far = ((colours[:, None, :] - _WHEEL) ** 2).sum(axis=2)
    return _SLOTS[far.argmin(axis=1)]


class _Planes:
    """Stands in for the DMXManager of a slot: only holds the planes."""
    planes = {}

    def set_stage_planes(self, planes):
        self.planes = planes


class Busk:
    def __init__(self, rig):
        from gui.tabs.live_tab import COLOUR_SWATCHES, LiveState
        from riffs.riff_library import RiffLibrary
        self.rig = rig
        config = rig.config
        self.state = LiveState()
        self.state.update_from_config(config.groups)
        self.swatches = {s[0]: (s[2], s[3]) for s in COLOUR_SWATCHES}
        self.riffs = RiffLibrary().riffs
        self.slots = LiveEngine(lambda _structure, _config=None: _Planes())
        self.effects = LiveGroupEffectsBinder(
            self.state, self.slots, lambda: config, self.riffs.get,
            category="intensity", state_attr="intensities",
            record_kind="intensity")
        self.shapes = LiveMovementBinder(self.state, self.slots,
                                         lambda: config)
        self.lanes = LaneSet(rig, is_song=False)
        self.records = {}
        self.look_beats, self.looks_at = {}, None
        self.look_plans = {}
        self.pending = []

    # -- a change on the Live tab --------------------------------------------

    def change(self, state) -> None:
        for name, value in state.items():
            if not hasattr(self.state, name):
                raise AttributeError(f"the Live tab has no {name!r}")
            setattr(self.state, name, value)
        for names, known in ((self.state.colours, self.swatches),
                             (self.state.looks, LOOK_REGISTRY),
                             (self.state.intensities, self.riffs)):
            unknown = set(names.values()) - set(known)
            if unknown:
                raise ValueError(f"unknown on the Live tab: {unknown}")
        self.effects.sync()
        self.shapes.sync()
        records = {name: self.slots._slots[name]
                   for name in self.slots._ordered_slots()}
        if [*records.items()] != [*self.records.items()]:
            self.records = records
            self._stage()
        self._compile()

    def _stage(self) -> None:
        """The running effects and shapes as lanes, each on a clock."""
        lanes, planes, self.clocks = [], {}, []
        for scope, record in enumerate(self.records.values()):
            planes.update(record.manager.planes)
            entries = sorted(((entry[0], entry[1], float(entry[2]) if
                               len(entry) > 2 else 0.0)
                              for entry in record.lanes), key=lambda e: e[2])
            for fixtures, blocks, offset in entries:
                clock = record, offset
                if not self.clocks or self.clocks[-1] != clock:
                    self.clocks.append(clock)
                lanes.append(Lane(fixtures, blocks, len(self.clocks) - 1,
                                  scope, record))
        self.lanes.planes = planes
        self.lanes.set_lanes(lanes, lambda lane, _at: lane.source.build_bpm)
        self.offsets = np.array([o for _, o in self.clocks])
        self.build_bpm = np.array([r.build_bpm for r, _ in self.clocks])
        self.loops = np.array([r.loop_beats for r, _ in self.clocks]) \
            * 60.0 / self.build_bpm
        number = {id(r): n for n, r in enumerate(self.records.values())}
        self.record_of = np.array([number[id(r)] for r, _ in self.clocks],
                                  int)
        self.pending = [
            (piece.sparkles[0], step) for piece in {
                id(p): p for stack in self.lanes._all for p in stack.pieces
                if stack.attr == "dimmer_blocks" and p.sparkles}.values()
            for step in range(piece.sparkles[1])]
        self.pending.sort(key=lambda p: -p[1])      # taken from the end

    def _times(self, now: float) -> np.ndarray:
        """The place of every clock in its loop (LiveEngine.render)."""
        beats = np.empty(len(self.records))
        bpm = self.slots._bpm
        for number, record in enumerate(self.records.values()):
            if not record.paused:
                if record.last_now is not None:
                    record.beat_pos = (
                        record.beat_pos + max(0.0, now - record.last_now)
                        * bpm / 60.0) % record.loop_beats
                record.last_now = now
            beats[number] = record.beat_pos
        return (beats[self.record_of] * 60.0 / self.build_bpm
                + self.offsets) % self.loops

    # -- what is written on top ----------------------------------------------

    def _compile(self) -> None:
        config, rig = self.rig.config, self.rig
        state = self.shown = BuskStateSnapshot(self.state)
        self.plans = [Plan(rig)]
        covered = self.shapes.active_groups()
        patterns = self.effects.dimmer_groups()
        claimed, aimed = [], []
        for name, group in config.groups.items():
            if name in state.colours or name in state.flash \
                    or name in state.colour_fx or name in state.looks:
                claimed.append(name)
            position = state.positions.get(name)
            if position and name not in covered and group_has_movers(group):
                aimed.append((group, position))
        for name in claimed:
            self._add_group(state, name, config.groups[name],
                            name in patterns and name not in state.flash)
        plan = self.plans[-1]
        for name in sorted(patterns - set(claimed)):
            for fixture in config.groups[name].fixtures:
                lamp = rig.lamp_of(fixture)
                if lamp is not None:
                    plan.open_shutter(rig.lamps[lamp])
        if aimed:
            presets = {p.preset_id: p for p in compute_presets(config)}

            def write(lamp, offsets, value):
                plan.fixed(rig.all_at(lamp, offsets), value, value)
            for group, position in aimed:
                for fixture in group.fixtures:
                    lamp = rig.lamp_of(fixture)
                    if lamp is not None:
                        aim_fixture_at_position(
                            write, config, presets, position, fixture,
                            rig.lamps[lamp])
        for plan in self.plans:
            plan.close()
        self.plans = [p for p in self.plans if p.claims.any()]
        self.claims_of = {}
        for name in [n for n in self.look_plans if n not in state.looks]:
            del self.look_plans[name]

    def _add_group(self, state, name, group, yields) -> None:
        rig = self.rig
        level = state.group_level_local(name)
        rainbow = name in state.colour_fx
        primary = secondary = None
        if name in state.colours and not rainbow:
            primary, secondary = self.swatches.get(state.colours[name],
                                                   (None, None))
        look = state.looks.get(name)
        if look:
            grid = group_grid(rig.config, group)
            plan = self.look_plans.get(name)
            if plan is None or plan.grid is not grid:
                plan = self.look_plans[name] = LookPlan(
                    grid, list(group.fixtures), rig.maps)
            if self.plans[-1].add_look(
                    plan, look, _hex_to_rgb(primary or "#FFFFFF"),
                    _hex_to_rgb(secondary) if secondary else None, level,
                    name in state.flash, yields, rainbow):
                return
            # It dims what a group before it wrote: that comes first.
            self.plans.append(Plan(rig))
            self._add_group(state, name, group, yields)
            return
        plan = self.plans[-1]
        coloured = rainbow or (name in state.colours and primary)
        fixtures = sorted(group.fixtures, key=lambda f: f.x)
        for index, fixture in enumerate(fixtures):
            number = rig.lamp_of(fixture)
            if number is None:
                continue
            lamp = rig.lamps[number]
            if lamp.dimmer_channels:
                if not yields:
                    plan.fixed(rig.all_at(lamp, lamp.dimmer_channels),
                               round(255 * level), 0)
                scales = 1.0, 1.0
            else:
                scales = level, 0.0
            if rainbow:
                plan.add_rainbow(lamp, index / len(fixtures), scales)
            elif coloured or not lamp.dimmer_channels:
                colour = _hex_to_rgb(
                    secondary if secondary and index % 2 else primary) \
                    if coloured else (255, 255, 255)
                plan.add_colour(lamp, colour, scales)
            plan.open_shutter(lamp)

    # -- a frame -------------------------------------------------------------

    def frame(self, now: float):
        """(values, claims) of the Live layer, None when nothing is on."""
        state = self.shown
        last, self.looks_at = self.looks_at, now
        beats = max(0.0, now - (now if last is None else last)) \
            * state.bpm / 60.0
        self.look_beats = {
            look: self.look_beats[look]
            + (0.0 if look in state.paused_looks else beats)
            if look in self.look_beats else 0.0
            for look in set(state.looks.values())}
        program = None
        if self.records:
            self._draw_ahead()
            times = self._times(now)
            program = self.lanes.program_at(times)
            values, claims, _ = program.run(times, self.build_bpm)
        elif self.plans:
            values = np.zeros(self.rig.size, np.uint8)
            claims = np.zeros(self.rig.size, bool)
        else:
            return None
        lit = True
        if state.strobe_on:
            frequency = STROBE_MIN_HZ + (STROBE_MAX_HZ - STROBE_MIN_HZ) \
                * (state.strobe_rate / 100.0)
            lit = (now * frequency) % 1.0 < 0.5
        for plan in self.plans:
            plan.write(values, now, lit, self.look_beats)
        known = self.claims_of.get(id(program))
        if known is None or known[0] is not program:
            for plan in self.plans:
                claims = claims | plan.claims
            if len(self.claims_of) > 64:
                self.claims_of.clear()
            known = self.claims_of[id(program)] = program, claims
        return values, known[1]

    def _draw_ahead(self) -> None:
        budget = SPARKLES_PER_FRAME
        while self.pending and budget > 0:
            rows, step = self.pending.pop()
            if step + 1 > SPARKLES.table.shape[1] \
                    or np.isnan(SPARKLES.table[rows, step]).any():
                part, rest = rows[:budget], rows[budget:]
                SPARKLES.prepare(part, step + 1, step)
                budget -= len(part)
                if len(rest):
                    self.pending.append((rest, step))


class Plan:
    """Channels the Live tab writes, each once, and how."""

    def __init__(self, rig):
        self.rig = rig
        self._fixed = [], [], []            # channel, value, while strobed
        self._order = []                    # of all writes, as they come
        self._rainbow = [], [], []          # channel, lamp, what
        self._rainbow_lamps = []            # fan, scale, while strobed
        self._groups = []
        self._looks = [], [], []            # channel, cell, what
        self._dims = [], [], []             # channel, cell, plain or not
        self._cells = 0
        self.claims = np.zeros(rig.size, bool)

    def fixed(self, channels, value, strobed) -> None:
        value, strobed = (max(0, min(255, int(v))) for v in (value, strobed))
        for channel in channels:
            self._order.append((channel, 0, len(self._fixed[0])))
            for column, item in zip(self._fixed, (channel, value, strobed)):
                column.append(item)
            self.claims[channel] = True

    def open_shutter(self, lamp) -> None:
        for offset, value in lamp.shutter_open.items():
            self.fixed(self.rig.all_at(lamp, [offset]), value, value)

    @staticmethod
    def _colour_channels(lamp):
        yield from ((RED, lamp.red_channels), (GREEN, lamp.green_channels),
                    (BLUE, lamp.blue_channels), (WHITE, lamp.white_channels),
                    (CYAN, lamp.cyan_channels),
                    (MAGENTA, lamp.magenta_channels),
                    (YELLOW, lamp.yellow_channels),
                    (DARK, lamp.amber_channels), (DARK, lamp.uv_channels),
                    (DARK, lamp.lime_channels))
        if not (lamp.red_channels or lamp.green_channels
                or lamp.blue_channels):
            yield WHEEL, lamp.color_wheel_channels

    def add_colour(self, lamp, colour, scales) -> None:
        red, green, blue = colour
        amounts = {RED: red, GREEN: green, BLUE: blue,
                   WHITE: 255 if colour == (255, 255, 255) else 0,
                   CYAN: 255 - red, MAGENTA: 255 - green, YELLOW: 255 - blue,
                   DARK: 0}
        for what, offsets in self._colour_channels(lamp):
            channels = self.rig.all_at(lamp, offsets)
            if what == WHEEL:
                if channels:
                    slot = wheel_slots(np.array([colour], float))[0]
                    self.fixed(channels, slot, slot)
            else:
                self.fixed(channels, *(round(amounts[what] * s)
                                       for s in scales))

    def add_rainbow(self, lamp, fan, scales) -> None:
        for what, offsets in self._colour_channels(lamp):
            for channel in self.rig.all_at(lamp, offsets):
                self._order.append((channel, 1, len(self._rainbow[0])))
                for column, item in zip(self._rainbow, (
                        channel, len(self._rainbow_lamps), what)):
                    column.append(item)
                self.claims[channel] = True
        self._rainbow_lamps.append((fan * RAINBOW_SPREAD, *scales))

    def add_look(self, plan, look, first, second, level, full, keep,
                 rainbow) -> bool:
        """False when it has to dim what this plan writes before it."""
        def channels(targets):
            for universe, numbers, cells in targets.arrays:
                yield 512 * self.rig.place[universe] + numbers, cells
        if not plan.grid.cells:
            return True
        dims = [(at, cells, plain) for targets, plain in (
            (plan.dimmer, 0), (plan.plain, 1))
            for at, cells in channels(targets)] if keep else []
        if any(self.claims[at].any() for at, _, _ in dims):
            return False
        writes = [(plan.red, RED), (plan.green, GREEN), (plan.blue, BLUE),
                  (plan.white, WHITE), (plan.white_only, WHITE_ONLY),
                  *zip(plan.cmy, (CYAN, MAGENTA, YELLOW)),
                  (plan.dark, DARK), (plan.wheel, WHEEL)]
        if not keep:
            writes += [(plan.master, MASTER), (plan.dimmer, DIMMER),
                       (plan.plain, PLAIN)]

        def add(into, kind, at, cells, what):
            start = len(into[0])
            self._order += [(c, kind, start + n)
                            for n, c in enumerate(at.tolist())]
            into[0].extend(at.tolist())
            into[1].extend((cells + self._cells).tolist())
            into[2].extend([what] * len(at))
            self.claims[at] = True
        for targets, what in writes:
            for at, cells in channels(targets):
                add(self._looks, 2, at, cells, what)
        for at, cells, plain in dims:
            add(self._dims, 3, at, cells, plain)
        for universe, channel, value in plan.shutters:
            self.fixed([512 * self.rig.place[universe] + channel], value,
                       value)
        count = len(plan.grid.cells)
        self._groups.append({
            "places": plan.places, "look": look, "first": first,
            "second": second, "level": level, "full": full,
            "rainbow": rainbow, "undimmed": plan._undimmed,
            "plain": second is not None and bool(plan.plain.arrays
                                                 or plan.white_only.arrays),
            "cells": np.arange(self._cells, self._cells + count)})
        self._cells += count
        return True

    def close(self) -> None:
        """Keep the last write of each channel, and sort by what moves."""
        last = {}
        for channel, kind, number in self._order:
            last[channel] = kind, number
        kept = [[], [], [], []]
        for kind, number in last.values():
            kept[kind].append(number)

        def chosen(columns, kind):
            rows = np.sort(np.array(kept[kind], int))
            return [np.array(c, int)[rows] for c in columns]
        self.at, self.value, self.strobed = chosen(self._fixed, 0)
        self.rainbow = chosen(self._rainbow, 1)
        self.fans = np.array(self._rainbow_lamps, float).reshape(-1, 3)
        self.looks, self.dims = chosen(self._looks, 2), chosen(self._dims, 3)
        if self._groups:
            self._close_looks()

    def _close_looks(self) -> None:
        def of_cells(name):
            return np.concatenate([np.tile(np.array(g[name], float), (
                len(g["cells"]), 1)) for g in self._groups])
        for group in self._groups:
            group["second"] = group["second"] or group["first"]
            group["two"] = group["second"] is not group["first"]
        self.first, self.second = of_cells("first"), of_cells("second")
        self.level = of_cells("level")[:, 0]
        self.full = of_cells("full")[:, 0] > 0
        self.by_hue = np.flatnonzero(of_cells("rainbow")[:, 0])
        self.u = np.concatenate([g["places"].u for g in self._groups])
        self.undimmed = np.zeros(self._cells, bool)
        for group in self._groups:
            self.undimmed[group["cells"][list(group["undimmed"])]] = True
        self.clusters = self._cluster(
            [(g, g["two"]) for g in self._groups])
        self.plain_clusters = self._cluster(
            [(g, False) for g in self._groups if g["plain"]])
        self.wheels = np.unique(self.looks[1][self.looks[2] == WHEEL])
        self.gap = np.abs(self.first - self.second).sum(axis=1)

    @staticmethod
    def _cluster(members):
        """Cells that show the same look are one picture; two looks also
        ask how large their grid is."""
        found = {}
        for group, two in members:
            places, look = group["places"], group["look"]
            key = (look, two, places.cols if look == "roll" else 0,
                   places.rows if look == "rain" else 0)
            found.setdefault(key, []).append(group)
        return [(look, two, Places(*(np.concatenate(
            [getattr(g["places"], name) for g in groups])
            for name in ("u", "v", "row", "col", "nth")), rows, cols),
            np.concatenate([g["cells"] for g in groups]))
            for (look, two, cols, rows), groups in found.items()]

    # -- a frame -------------------------------------------------------------

    def write(self, values, now, lit, beats) -> None:
        values[self.at] = self.value if lit else self.strobed
        if len(self.rainbow[0]):
            self._write_rainbow(values, now, lit)
        if self._groups:
            self._write_looks(values, now, lit, beats)

    def _write_rainbow(self, values, now, lit) -> None:
        fan, *scales = self.fans.T
        scale = scales[0 if lit else 1]
        hue = (now / RAINBOW_PERIOD_S + fan) % 1.0
        # colorsys.hsv_to_rgb for full colours.
        part = (hue * 6.0).astype(int)
        rest = hue * 6.0 - part
        zero, one = np.zeros_like(hue), np.ones_like(hue)
        down, up = 1.0 - rest, 1.0 - (1.0 - rest)
        part %= 6
        colour = np.rint(255 * np.stack([
            np.choose(part, (one, down, zero, zero, up, one)),
            np.choose(part, (up, one, one, down, zero, zero)),
            np.choose(part, (zero, zero, up, one, one, down))], axis=1))
        table = np.zeros((len(hue), 13))
        table[:, RED:BLUE + 1] = colour
        table[:, WHITE] = 255 * (colour == 255).all(axis=1)
        table[:, CYAN:YELLOW + 1] = 255 - colour
        table = np.rint(table * scale[:, None])
        table[:, WHEEL] = wheel_slots(colour)
        at, lamp, what = self.rainbow
        values[at] = table[lamp, what].astype(np.uint8)

    def _write_looks(self, values, now, lit, beats) -> None:
        light = np.empty(self._cells)
        mix = np.empty(self._cells)
        hues = []
        for look, two, places, cells in self.clusters:
            picture = LOOK_REGISTRY.get(look, _still)(places, beats[look],
                                                      two)
            light[cells], mix[cells] = picture.brightness, picture.mix
            if picture.hue is not None:
                hues.append((cells, picture.hue))
        colour = self.first + mix[:, None] * (self.second - self.first)
        for cells, hue in hues:
            colour[cells] = 255 * hue_to_rgb(hue)
        if len(self.by_hue):
            colour[self.by_hue] = 255 * hue_to_rgb(
                (now / RAINBOW_PERIOD_S + self.u[self.by_hue]) % 1.0)
        plain = light
        if self.plain_clusters:
            plain = light.copy()
            for look, _, places, cells in self.plain_clusters:
                plain[cells] = LOOK_REGISTRY.get(look, _still)(
                    places, beats[look], False).brightness
            plain[self.full] = 1.0
        light[self.full] = 1.0
        level = self.level if lit else np.zeros_like(self.level)
        dimmed = np.where(self.undimmed, level, 1.0)
        scale = light * dimmed
        table = np.zeros((self._cells, 13))
        table[:, RED:BLUE + 1] = colour * scale[:, None]
        table[:, WHITE] = 255 * (np.round(colour) == 255).all(axis=1) * scale
        table[:, WHITE_ONLY] = 255 * plain * dimmed
        table[:, CYAN:YELLOW + 1] = 255 - colour
        if len(self.wheels):
            table[self.wheels, WHEEL] = self._slots(colour, self.wheels)
        table[:, MASTER] = 255 * level
        table[:, DIMMER] = 255 * level * light
        table[:, PLAIN] = 255 * level * plain
        at, cell, what = self.looks
        values[at] = np.clip(np.rint(table[cell, what]), 0, 255) \
            .astype(np.uint8)
        at, cell, what = self.dims
        if len(at):
            values[at] = np.rint(values[at] * np.where(
                what == 0, light[cell], plain[cell])).astype(np.uint8)

    def _slots(self, colour, cells):
        """LookPlan._wheel_slots: a mix is one of its two colours."""
        shown = colour[cells]
        first, second = self.first[cells], self.second[cells]
        near = np.abs(first - shown).sum(axis=1)
        far = np.abs(second - shown).sum(axis=1)
        between = np.isclose(near + far, self.gap[cells])
        ends = np.where((far < near)[:, None], second, first)
        return wheel_slots(np.where(between[:, None], ends, shown))
