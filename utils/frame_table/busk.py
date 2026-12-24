"""What the Live tab puts on top of the song (utils/artnet/live_layer.py and
live_engine.py), as arrays.

The state of the Live tab is looked at in every frame, so nobody has to
report a touch. What a group writes is worked out when something about the
group changed; faders, FLASH and the strobe only change a level. Per frame
only what moves is calculated: running effects and shapes (a LaneSet of
their own), looks, the rainbow."""
from __future__ import annotations

import numpy as np

from effects.content import look_content
from utils.artnet.dmx_manager import rgb_to_color_wheel
from utils.artnet.live_layer import (
    RAINBOW_PERIOD_S, RAINBOW_SPREAD, STROBE_MAX_HZ, STROBE_MIN_HZ,
    BuskStateSnapshot, LiveBuskLayer, _hex_to_rgb)
from utils.artnet.look_writer import LookPlan
from utils.matrix_grid import group_grid
from utils.position_presets import (
    compute_presets, group_has_movers, resolve_position_target)

from .heads import aim_degrees, encode16
from .lanes import Lane, LaneSet
from .looks import Look, LookSet
from .program import last_of_each

#: rgb_to_color_wheel as a table: colour and slot.
_WHEEL = np.array([(255, 255, 255), (255, 0, 0), (255, 255, 0),
                   (173, 216, 230), (0, 255, 0), (255, 170, 0),
                   (238, 130, 238), (0, 0, 255)], float)
_SLOTS = np.array([12, 37, 63, 88, 113, 138, 163, 188])
# What a channel shows of the rainbow of its lamp.
RED, GREEN, BLUE, WHITE, CYAN, MAGENTA, YELLOW, DARK, WHEEL = range(9)


class Busk:
    """``live``: the LiveBuskLayer of today; its state, its engine and what
    it asks are used, only not its ``render``. ``before``: the Busk of the
    rig as it was."""

    def __init__(self, rig, live: LiveBuskLayer, before=None):
        self.rig, self.live = rig, live
        self.lanes = LaneSet(rig, None, tracks=False, idle=False)
        self._records = []
        self._clocks = []
        self._groups = {}               # name -> (what it shows, _Writes)
        self._shown = self._passes = None
        self._members = []              # of each number in the levels
        self._claims = {}
        self._look_plans = {}
        self.look_beats = dict(before.look_beats) if before else {}
        self.looks_at = before.looks_at if before else None

    # -- running effects and shapes ------------------------------------------

    def _stage(self, records) -> None:
        """The running effects and shapes as lanes, each on a clock."""
        lanes, planes, clocks = [], {}, []
        for scope, record in enumerate(records):
            planes.update(getattr(record.manager, "_stage_planes", None)
                          or {})
            entries = sorted(((entry[0], entry[1], float(entry[2]) if
                               len(entry) > 2 else 0.0)
                              for entry in record.lanes), key=lambda e: e[2])
            for fixtures, blocks, offset in entries:
                clock = scope, offset
                if not clocks or clocks[-1] != clock:
                    clocks.append(clock)
                lanes.append(Lane(fixtures, blocks, len(clocks) - 1, scope))
        self._records = records
        self.lanes.planes = planes
        self.lanes.set_lanes(lanes)
        self._record_of = np.array([scope for scope, _ in clocks], int)
        self._offsets = np.array([offset for _, offset in clocks])
        self._build_bpm = np.array([r.build_bpm for r in records], float)[
            self._record_of]
        self._loops = np.array([r.loop_beats for r in records], float)[
            self._record_of] * 60.0 / self._build_bpm

    def _times(self, now: float) -> np.ndarray:
        """The place of every clock in its loop (LiveEngine.render)."""
        beats = np.empty(len(self._records))
        bpm = self.live._engine._bpm
        for number, record in enumerate(self._records):
            if not record.paused:
                if record.last_now is not None:
                    record.beat_pos = (
                        record.beat_pos + max(0.0, now - record.last_now)
                        * bpm / 60.0) % record.loop_beats
                record.last_now = now
            beats[number] = record.beat_pos
        return (beats[self._record_of] * 60.0 / self._build_bpm
                + self._offsets) % self._loops

    def _run_engine(self, now: float):
        engine = self.live._engine
        if engine is None:
            return None
        slots = engine._slots
        records = [r for r in map(slots.get, engine._ordered_slots())
                   if r is not None]
        if [*map(id, records)] != [*map(id, self._records)]:
            self._stage(records)
        if not records:
            return None
        times = self._times(now)
        program = self.lanes.program_at(times)
        return program, program.run(times, self._build_bpm)

    # -- what is written on top ----------------------------------------------

    def _look_at_state(self, state):
        """Work out anew what changed since the last frame."""
        live, config = self.live, self.rig.config
        shapes = live._shape_groups_provider() \
            if live._shape_groups_provider else frozenset()
        patterns = live._dimmer_groups_provider() \
            if live._dimmer_groups_provider else frozenset()
        scene = live._scene_provider(state.scene) \
            if state.scene and live._scene_provider else None
        scene = scene and (scene.color or "", frozenset(scene.groups or ()),
                           dict(scene.positions or {}))
        looks = {name: live._look_of(config, key)
                 for name, key in state.looks.items()}
        saved = [vars(look[2]).copy() for look in looks.values()
                 if look and look[2] is not None]
        shown = (state.colours, state.colour_fx, state.looks, state.flash,
                 state.positions, shapes, patterns, scene, saved,
                 [*map(id, config.groups.values())], self.rig.version,
                 self._stage_of(config)
                 if state.positions or scene and scene[2] else None)
        if shown == self._shown:
            return
        self._shown = shown
        writes, members = [], []
        scene_colour, scene_groups, scene_aims = scene or ("", (), {})
        aimed, groups = [], {}
        for name, group in config.groups.items():
            swatch = state.colours.get(name)
            rainbow = name in state.colour_fx
            in_scene = scene_colour and name in scene_groups
            look = looks.get(name)
            position = state.positions.get(name) or scene_aims.get(name)
            if position and name not in shapes and group_has_movers(group):
                aimed.append((group, position))
            if not (swatch is not None or in_scene or rainbow or look
                    or name in state.flash):
                continue
            first = second = None
            if not rainbow:
                first, second = live._swatch_colors.get(
                    swatch, (None, None)) if swatch is not None \
                    else (scene_colour if in_scene else None, None)
            yields = name in patterns and name not in state.flash
            grid = group_grid(config, group) if look else None
            effect = state.colour_fx.get(name)
            key = (id(group), tuple((id(f), f.x) for f in group.fixtures),
                   first, second,
                   effect, yields, id(grid), look and (
                       look[0], name in state.flash,
                       look[2] and tuple(vars(look[2]).values())))
            known = self._groups.get(name)
            if known is None or known[0] != key:
                known = key, _Writes(self.rig)
                if look:
                    self._look_group(known[1], name, group, grid, look,
                                     first, second, yields,
                                     name in state.flash, rainbow)
                else:
                    self._plain_group(known[1], group, first, second, effect,
                                      yields)
                known[1].close()
            groups[name] = known
            writes.append(known[1])
            members.append(name)
        self._groups = groups
        self._members = members
        rest = _Writes(self.rig)
        for name in patterns:
            if name in groups or name not in config.groups:
                continue
            for fixture in config.groups[name].fixtures:
                lamp = self.rig.lamp_of(fixture)
                if lamp is not None:
                    rest.open_shutter(self.rig.lamps[lamp])
        if aimed:
            self._aim(rest, aimed)
        rest.close()
        writes.append(rest)
        self._passes = _passes(self.rig, writes)
        self._claims.clear()

    @staticmethod
    def _stage_of(config):
        """What the presets and marks are made from."""
        return (config.stage_width, config.stage_height,
                [(name, s.x, s.y, s.z) for name, s in config.spots.items()],
                [(e.element_id, e.kind, e.x, e.y, e.layer)
                 for e in config.stage_elements],
                [(layer.name, layer.z_height)
                 for layer in config.stage_layers])

    def _plain_group(self, writes, group, first, second, effect, yields):
        rig = self.rig
        fixtures = sorted(group.fixtures, key=lambda f: f.x)
        for index, fixture in enumerate(fixtures):
            number = rig.lamp_of(fixture)
            if number is None:
                continue
            lamp = rig.lamps[number]
            scaled = not lamp.dimmer_channels
            if not scaled and not yields:
                writes.fixed(rig.all_at(lamp, lamp.dimmer_channels), 255,
                             True)
            if effect == "rainbow":
                writes.add_rainbow(lamp, index / len(fixtures), scaled)
            elif first or scaled:
                writes.add_colour(lamp, _hex_to_rgb(
                    second if second and index % 2 else first)
                    if first else (255, 255, 255), scaled)
            writes.open_shutter(lamp)

    def _look_group(self, writes, name, group, grid, look, first, second,
                    yields, full, rainbow):
        plan = self._look_plan(name, group, grid)
        if grid.cells:
            effect, _, saved = look
            writes.add_look(Look(
                plan, effect, _hex_to_rgb(first or "#FFFFFF"),
                _hex_to_rgb(second) if second else None, full=full,
                rainbow=rainbow, content=saved and look_content(
                    saved, grid.rows, grid.cols)), yields, name)

    def _look_plan(self, name, group, grid):
        plan = self._look_plans.get(name)
        if plan is None or plan.grid is not grid:
            plan = self._look_plans[name] = LookPlan(
                grid, list(group.fixtures), self.rig.maps)
        return plan

    def _aim(self, writes, aimed) -> None:
        """aim_fixture_at_position for all heads."""
        rig = self.rig
        presets = {p.preset_id: p for p in compute_presets(rig.config)}
        lamps, targets = [], []
        for group, position in aimed:
            for fixture in group.fixtures:
                lamp = rig.lamp_of(fixture)
                if lamp is None or not (rig.lamps[lamp].pan_channels
                                        or rig.lamps[lamp].tilt_channels):
                    continue
                target = resolve_position_target(rig.config, presets,
                                                 position, fixture)
                if target is not None:
                    lamps.append(lamp)
                    targets.append(target[:3])
        if not lamps:
            return
        degrees = aim_degrees(rig, lamps, np.array(targets, float))
        values = encode16(degrees, rig.ranges[lamps]).astype(int)
        for lamp, pair in zip(lamps, values.tolist()):
            lamp = rig.lamps[lamp]
            for axis, value in zip(("pan", "tilt"), pair):
                for part, byte in (("", value >> 8), ("_fine", value & 255)):
                    writes.fixed(rig.all_at(lamp, getattr(
                        lamp, f"{axis}{part}_channels")), byte, False)

    # -- a frame -------------------------------------------------------------

    def frame(self, now: float):
        """(values, claims) of the Live layer, None when nothing is on."""
        state = BuskStateSnapshot(self.live._state)
        running = self._run_engine(now)
        last, self.looks_at = self.looks_at, now
        beats = max(0.0, now - (now if last is None else last)) \
            * state.bpm / 60.0
        self.look_beats = {
            look: self.look_beats[look]
            + (0.0 if look in state.paused_looks else beats)
            if look in self.look_beats else 0.0
            for look in set(state.looks.values())}
        self._look_at_state(state)
        if not self._passes:
            return None if running is None else running[1][:2]
        program = None
        if running is None:
            values = np.zeros(self.rig.size, np.uint8)
            claims = np.zeros(self.rig.size, bool)
        else:
            program, (values, claims, _) = running
        lit = True
        if state.strobe_on:
            frequency = STROBE_MIN_HZ + (STROBE_MAX_HZ - STROBE_MIN_HZ) \
                * (state.strobe_rate / 100.0)
            lit = (now * frequency) % 1.0 < 0.5
        levels = np.array([state.group_level_local(name) if lit else 0.0
                           for name in self._members] + [1.0])
        for one in self._passes:
            one.write(values, now, levels, self._beat_of(state))
        known = self._claims.get(id(program))
        if known is None or known[0] is not program:
            claims = claims.copy()
            for one in self._passes:
                claims |= one.claims
            if len(self._claims) > 64:
                self._claims.clear()
            known = self._claims[id(program)] = program, claims
        return values, known[1]

    def _beat_of(self, state):
        def beat(name):
            key = state.looks[name]
            return self.look_beats[key] \
                * self.live._look_of(self.rig.config, key)[1]
        return beat

    def prepare(self, until) -> bool:
        """What the next frames need, then what a look on any group would.
        False: there is more to do."""
        running = list(self.lanes.programs.values())[-1:]
        if not all(program.draw_ahead(until) for program in running
                   if "time" in program.values):
            return False
        for name, group in tuple(self.rig.config.groups.items()):
            if name not in self._look_plans:
                if until():
                    return False
                self._look_plan(name, group, group_grid(self.rig.config,
                                                        group))
        return True


class LazyManager:
    """In place of a DMXManager for the slots of the LiveEngine: Busk needs
    only the planes of it. The real one takes a while to make and is there
    when somebody asks for anything else (LiveEngine.render)."""

    def __init__(self, make):
        self._make = make
        self._stage_planes = {}

    def set_stage_planes(self, planes) -> None:
        self._stage_planes = planes

    def __getattr__(self, name):
        if name.startswith("__") or name == "_make":
            raise AttributeError(name)
        manager = self._make()
        manager.set_stage_planes(self._stage_planes)
        self.__dict__.update(vars(manager))
        self.__class__ = type(manager)
        return getattr(self, name)


class _Writes:
    """What one group writes, in order. ``*_at``: the channel."""

    def __init__(self, rig):
        self.rig = rig
        self._fixed = [], [], []        # channel, value, takes the level
        self._rainbow = [], [], []      # channel, lamp, what
        self._lamps = []                # fan, takes the level
        self.look = self.name = None
        self._order = []                # every write: channel, kind, number
        self._slots = {}

    def _add(self, kind, columns, *items):
        self._order.append((items[0], kind, len(columns[0])))
        for column, item in zip(columns, items):
            column.append(item)

    def fixed(self, channels, value, scaled) -> None:
        value = max(0, min(255, int(value)))
        for channel in channels:
            self._add(0, self._fixed, channel, value, scaled)

    def open_shutter(self, lamp) -> None:
        for offset, value in lamp.shutter_open.items():
            self.fixed(self.rig.all_at(lamp, [offset]), value, False)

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

    def add_colour(self, lamp, colour, scaled) -> None:
        red, green, blue = colour
        amounts = {RED: red, GREEN: green, BLUE: blue,
                   WHITE: 255 if colour == (255, 255, 255) else 0,
                   CYAN: 255 - red, MAGENTA: 255 - green, YELLOW: 255 - blue,
                   DARK: 0}
        for what, offsets in self._colour_channels(lamp):
            channels = self.rig.all_at(lamp, offsets)
            if what != WHEEL:
                self.fixed(channels, amounts[what], scaled)
            elif channels:
                if colour not in self._slots:
                    self._slots[colour] = rgb_to_color_wheel(*colour)
                self.fixed(channels, self._slots[colour], False)

    def add_rainbow(self, lamp, fan, scaled) -> None:
        for what, offsets in self._colour_channels(lamp):
            for channel in self.rig.all_at(lamp, offsets):
                self._add(1, self._rainbow, channel, len(self._lamps), what)
        self._lamps.append((fan * RAINBOW_SPREAD, scaled))

    def add_look(self, look, keep, name) -> None:
        """``keep``: a pattern already runs on the dimmers, the look goes on
        top."""
        self.look, self.name, self.keep = look, name, keep
        plan, place = look.plan, self.rig.place

        def rows(table, chosen):
            at = np.array([512 * place[table.rows[n].universe]
                           + table.rows[n].channel for n in chosen], int)
            return last_of_each(at, chosen)
        colours, dimmers = plan.colours, plan.dimmers
        self.look_at, self.look_row = rows(colours, np.arange(
            len(colours.rows)))
        lamps = np.array([r.fixture in plan.undimmed for r in colours.rows],
                         bool)
        self.look_scaled = (lamps & colours.lit)[self.look_row]
        chosen = np.flatnonzero(dimmers.lit) if keep \
            else np.arange(len(dimmers.rows))
        self.dim_at, self.dim_row = rows(dimmers, chosen)
        for universe, channel, value in plan.shutters:
            self.fixed([512 * place[universe] + channel], value, False)

    def close(self) -> None:
        """Keep the last write of each channel, by what moves. (Those of a
        look are never written twice by the same group.)"""
        last = {channel: (kind, number)
                for channel, kind, number in self._order}
        kept = [], []
        for kind, number in last.values():
            kept[kind].append(number)

        def chosen(columns, rows, *kinds):
            rows = np.sort(np.array(rows, int))
            return [np.array(c, k)[rows] for c, k in zip(columns, kinds)]
        self.fixed_rows = chosen(self._fixed, kept[0], int, float, bool)
        self.rainbow_rows = chosen(self._rainbow, kept[1], int, int, int)
        self.lamps = np.array(self._lamps, float).reshape(-1, 2)
        del self._fixed, self._rainbow, self._order, self._lamps

    def channels(self):
        yield self.fixed_rows[0]
        yield self.rainbow_rows[0]
        if self.look is not None:
            yield self.look_at
            yield self.dim_at


def _passes(rig, writes) -> list:
    """The groups one after the other, the last one wins. A look over a
    pattern dims what was written before it, so it begins a new pass when a
    group before it wrote there."""
    found, now = [], []
    claims = np.zeros(rig.size, bool)
    for number, one in enumerate(writes):
        if one.look is not None and one.keep and claims[one.dim_at].any():
            found.append(now)
            now = []
            claims[:] = False
        now.append((number, one))
        for channels in one.channels():
            claims[channels] = True
    found.append(now)
    return [p for p in (_Pass(rig, members) for members in found)
            if p.claims.any()]


class _Pass:
    """The writes of several groups at once."""

    def __init__(self, rig, members):
        self.claims = np.zeros(rig.size, bool)
        owner = np.full(rig.size, -1)
        at = 0
        parts = []
        for _, one in members:
            starts = []
            for channels in one.channels():
                owner[channels] = at + np.arange(len(channels))
                starts.append((channels, at))
                at += len(channels)
                self.claims[channels] = True
            parts.append(starts)

        def wins(part):
            channels, first = part
            return owner[channels] == first + np.arange(len(channels))
        fixed, rainbow, fans, looks, dims, keeps = [], [], [], [], [], []
        self.names, found, lamp_count = [], [], 0
        for (number, one), part in zip(members, parts):
            keep = wins(part[0])
            where, value, scaled = (c[keep] for c in one.fixed_rows)
            fixed.append((where, value, np.where(scaled, number, -1)))
            keep = wins(part[1])
            where, lamp, what = (c[keep] for c in one.rainbow_rows)
            rainbow.append((where, lamp + lamp_count, what))
            fans.append((one.lamps[:, 0],
                         np.where(one.lamps[:, 1] > 0, number, -1)))
            lamp_count += len(one.lamps)
            if one.look is None:
                continue
            nth = len(found)
            found.append(one.look)
            self.names.append(one.name)
            keep = wins(part[2])
            looks.append((one.look_at[keep], one.look_row[keep], np.where(
                one.look_scaled[keep], number, -1), nth))
            keep = wins(part[3])
            (keeps if one.keep else dims).append(
                (one.dim_at[keep], one.dim_row[keep],
                 np.full(keep.sum(), number), nth))

        def joined(rows, *kinds):
            return [np.concatenate([np.zeros(0, k), *(r[n] for r in rows)])
                    .astype(k) for n, k in enumerate(kinds)]
        self.fixed = joined(fixed, int, float, int)
        self.rainbow = joined(rainbow, int, int, int)
        self.fans = joined(fans, float, int)
        self.looks = LookSet(found) if found else None
        if found:
            def shifted(rows, starts):
                return joined([(at, row + starts[nth], number)
                               for at, row, number, nth in rows],
                              int, int, int)
            self.colours = shifted(looks, self.looks.colour_starts)
            self.dims = shifted(dims, self.looks.light_starts)
            self.keeps = shifted(keeps, self.looks.light_starts)

    # ``levels``: of each group, and a 1 at the end (number -1).

    def write(self, values, now, levels, beat_of) -> None:
        at, value, number = self.fixed
        values[at] = np.rint(value * levels[number]).astype(np.uint8)
        if len(self.rainbow[0]):
            self._write_rainbow(values, now, levels)
        if self.looks is None:
            return
        colours, lights = self.looks.run(
            np.array([beat_of(name) for name in self.names], float),
            now / RAINBOW_PERIOD_S)

        def put(at, amounts):
            values[at] = np.clip(np.floor(amounts + 0.5), 0, 255) \
                .astype(np.uint8)
        at, row, number = self.colours
        put(at, colours[row] * levels[number])
        at, row, number = self.dims
        put(at, 255 * levels[number] * lights[row])
        at, row, _ = self.keeps
        if len(at):
            put(at, values[at] * lights[row])

    def _write_rainbow(self, values, now, levels) -> None:
        fan, number = self.fans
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
        table = np.zeros((len(hue), 9))
        table[:, RED:BLUE + 1] = colour
        table[:, WHITE] = 255 * (colour == 255).all(axis=1)
        table[:, CYAN:YELLOW + 1] = 255 - colour
        table = np.rint(table * levels[number][:, None])
        far = ((colour[:, None, :] - _WHEEL) ** 2).sum(axis=2)
        table[:, WHEEL] = _SLOTS[far.argmin(axis=1)]
        at, lamp, what = self.rainbow
        values[at] = table[lamp, what].astype(np.uint8)

