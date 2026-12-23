"""The Live tab with tables: its running effects as one ``Program``, and what
is touched on top of them.

``TableLiveEngine`` keeps the slots and clocks of the LiveEngine (so the
binders of the Live tab work with it unchanged) and only renders differently.
``TableBusk`` does the same light as LiveBuskLayer. What stands still between
two touches is painted once, by LiveBuskLayer itself; looks and the rainbow
are worked out for all groups together in every frame."""
from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from typing import Dict, List

import numpy as np

from effects import looks
from effects.looks import LOOK_REGISTRY, Picture, Places, hue_to_rgb
from utils.artnet.dmx_manager import channel_map_of
from utils.artnet.live_engine import LiveEngine
from utils.artnet.live_layer import (
    BuskStateSnapshot, LiveBuskLayer, RAINBOW_PERIOD_S, RAINBOW_SPREAD,
    STROBE_MAX_HZ, STROBE_MIN_HZ, _hex_to_rgb)

from .program import Clock, Lane, Program

#: The colours of rgb_to_color_wheel and their slots.
_WHEEL = np.array([
    (255, 255, 255), (255, 0, 0), (255, 255, 0), (173, 216, 230), (0, 255, 0),
    (255, 170, 0), (238, 130, 238), (0, 0, 255)], dtype=float)
_SLOTS = np.array([12, 37, 63, 88, 113, 138, 163, 188], dtype=float)


def nearest_slot(colour: np.ndarray) -> np.ndarray:
    return _SLOTS[((colour[:, None] - _WHEEL) ** 2).sum(axis=2).argmin(axis=1)]


class TableLiveEngine(LiveEngine):
    """The slots of the Live tab in one program."""

    def __init__(self, rig):
        super().__init__(lambda structure, override=None: SimpleNamespace(
            structure=structure, planes={}, lanes=None,
            set_stage_planes=None))
        self.program = Program(rig, idle=False)
        self._built = None

    def stage(self, slot, lanes, loop_beats, bpm, config_override=None,
              stage_planes=None, phase_from=None):
        if config_override is not None:
            raise NotImplementedError("a slot with a project of its own")
        super().stage(slot, lanes, loop_beats, bpm, None, None, phase_from)
        self._slots[slot].manager.planes = dict(stage_planes or {})

    def _lanes(self, name, record) -> list:
        """[(offset, clock, lane)] of a slot, bottom up."""
        kept = record.manager
        if kept.lanes is None:
            clocks: Dict[float, Clock] = {}
            kept.lanes = []
            for entry in record.lanes:
                offset = float(entry[2]) if len(entry) > 2 else 0.0
                clock = clocks.setdefault(offset, Clock(kept.structure))
                kept.lanes.append((offset, clock, Lane(
                    self.program, entry[0], entry[1], clock, space=name,
                    planes=kept.planes)))
            kept.lanes.sort(key=lambda lane: lane[0])
            kept.clocks = list(clocks.items())
        return kept.lanes

    def render_table(self, now: float):
        """The epoch with this frame, None when nothing runs."""
        names = self._ordered_slots()
        if not names:
            return None
        records = [self._slots[name] for name in names]
        built = [(name, id(record)) for name, record in zip(names, records)]
        if built != self._built:
            self.program.set_lanes([
                lane for name, record in zip(names, records)
                for _offset, _clock, lane in self._lanes(name, record)])
            self._built = built
            self._kept = records        # so that their ids stay theirs
        for record in records:
            if not record.paused:
                if record.last_now is not None:
                    elapsed = max(0.0, now - record.last_now)
                    record.beat_pos = (record.beat_pos + elapsed * self._bpm
                                       / 60.0) % record.loop_beats
                record.last_now = now
            t = record.beat_pos * 60.0 / record.build_bpm
            loop = record.loop_beats * 60.0 / record.build_bpm
            for offset, clock in record.manager.clocks:
                clock.now = (t + offset) % loop
        return self.program.render()


# -- looks -------------------------------------------------------------------

def _roll(places, beat, two):
    half = np.maximum(0.2, 1.5 / np.maximum(1, places.cols - 1))
    turn, at = divmod(beat / 4, 1.0)
    far = np.abs(places.u - (at * (1 + 2 * half) - half)) / half
    return Picture(np.where(far < 1, looks._swing(
        (1 - np.minimum(far, 1)) / 2), 0.0), np.full_like(places.u, turn % 2))


def _rain(places, beat, two):
    clock = beat / 2.0 + looks._noise(places.col, 1)
    drop, at = np.floor(clock), clock % 1.0
    tail = np.maximum(0.35, 1.5 / np.maximum(1, places.rows - 1))
    behind = places.v - (1 - at * (1 + tail))
    level = np.where((behind >= 0) & (behind < tail), 1 - behind / tail, 0.0)
    return Picture(level * (looks._noise(places.col, drop, 2) < 0.75),
                   (looks._noise(places.col, drop, 3) < 0.5).astype(float))


#: The two that ask for the size of the grid, for many grids at once.
_PICTURES = {**LOOK_REGISTRY, "roll": _roll, "rain": _rain}

_OF_A_CELL = ("red", "green", "blue", "white", "white_only", "cyan",
              "magenta", "yellow", "dark", "wheel", "master", "dimmer",
              "plain", "one")


class Looks:
    """All groups with the same look: LookPlan.write for their cells."""

    def __init__(self, look: str, members, rig):
        self.look = look
        cells = 0
        places, numbers = [], []
        firsts, seconds = [], []
        channel, source, factor, scaled = [], [], [], []
        for plan, how in members:
            count = len(plan.grid.cells)
            if not count:
                continue
            p = plan.places
            places.append([p.u, p.v, p.row, p.col, p.nth,
                           np.full(count, p.rows), np.full(count, p.cols)])
            level = np.full(count, how.level)
            dimmed = np.ones(count)
            dimmed[list(plan._undimmed)] = how.level
            numbers.append([level, dimmed, np.full(count, how.full),
                            np.full(count, how.hue),
                            np.full(count, how.second is not None)])
            firsts.append(np.tile(np.array(how.first, float), (count, 1)))
            seconds.append(np.tile(np.array(
                how.second or how.first, float), (count, 1)))
            for kind, targets in enumerate((
                    plan.red, plan.green, plan.blue, plan.white,
                    plan.white_only, *plan.cmy, plan.dark, plan.wheel,
                    plan.master, plan.dimmer, plan.plain)):
                name = _OF_A_CELL[kind]
                if how.keep_dimmer and name == "master":
                    continue
                for universe, channels, cell in targets.arrays:
                    channel.append(rig.place[int(universe)] + channels)
                    source.append(np.stack([np.full(len(cell), kind),
                                            cell + cells]))
                    factor.append(np.ones(len(cell)))
                    scaled.append(np.full(len(cell), how.keep_dimmer and name
                                          in ("dimmer", "plain")))
            for universe, one, value in plan.shutters:
                channel.append(np.array([rig.place[int(universe)] + one]))
                source.append(np.array([[len(_OF_A_CELL) - 1], [cells]]))
                factor.append(np.array([float(value)]))
                scaled.append(np.array([False]))
            cells += count
        self.count = cells
        if not cells:
            self.channel = np.empty(0, np.int64)
            return
        self.places = Places(*(np.concatenate(c) for c in zip(*places)))
        self.level, self.dimmed, self.full, self.hue, self.two = (
            np.concatenate(c) for c in zip(*numbers))
        self.first, self.second = (np.concatenate(firsts),
                                   np.concatenate(seconds))
        channel = np.concatenate(channel)
        source = np.concatenate(source, axis=1)
        last = np.zeros(rig.size, dtype=np.int64)
        last[channel] = np.arange(len(channel))
        self.channel = np.unique(channel)
        last = last[self.channel]
        kind, cell = source[:, last]
        self.source = kind * cells + cell
        self.factor = np.concatenate(factor)[last]
        scaled = np.concatenate(scaled)[last]
        self.scaled = np.flatnonzero(scaled)
        self.scaled_channel = self.channel[scaled]
        self.wheels = np.unique(cell[kind == _OF_A_CELL.index("wheel")])
        self.by_two = [(bool(two), np.flatnonzero(self.two == two))
                       for two in np.unique(self.two)]
        self.needs_plain = bool(self.two.any() and np.isin(kind, [
            _OF_A_CELL.index("plain"), _OF_A_CELL.index("white_only")]).any())
        self.some_hue = np.flatnonzero(self.hue)

    def _picture(self, beat, two, cells=None):
        places = self.places
        if cells is not None and len(cells) < self.count:
            places = Places(*(getattr(places, f.name)[cells]
                              for f in dataclasses.fields(Places)))
        picture = _PICTURES.get(self.look, looks._still)(places, beat, two)
        return picture

    def write(self, row, mask, beat: float, hue_from: float) -> None:
        if not self.count:
            return
        light = np.empty(self.count)
        colour = np.empty((self.count, 3))
        for two, cells in self.by_two:
            picture = self._picture(beat, two, cells)
            light[cells] = picture.brightness
            if picture.hue is not None:
                colour[cells] = 255 * hue_to_rgb(picture.hue)
            else:
                first = self.first[cells]
                colour[cells] = first + picture.mix[:, None] * (
                    self.second[cells] - first)
        if len(self.some_hue):
            colour[self.some_hue] = 255 * hue_to_rgb(
                (hue_from + self.places.u[self.some_hue]) % 1.0)
        plain = light
        if self.needs_plain:
            plain = np.where(self.two, self._picture(beat, False).brightness,
                             light)
        light = np.where(self.full, 1.0, light)
        plain = np.where(self.full, 1.0, plain)
        scale = light * self.dimmed
        n = self.count
        table = np.zeros((len(_OF_A_CELL), n))
        table[0:3] = colour.T * scale
        table[3] = 255 * np.all(np.round(colour) == 255, axis=1) * scale
        table[4] = 255 * plain * self.dimmed
        table[5:8] = 255 - colour.T
        if len(self.wheels):
            table[9, self.wheels] = self._slots(colour[self.wheels])
        table[10] = 255 * self.level
        table[11] = 255 * self.level * light
        table[12] = 255 * self.level * plain
        table[13] = 1.0
        values = table.ravel()[self.source] * self.factor
        if len(self.scaled):
            amount = np.stack([light, plain]).ravel()[
                self.source[self.scaled] - 11 * n]
            values[self.scaled] = row[self.scaled_channel] * amount
        row[self.channel] = np.clip(np.round(values), 0, 255).astype(np.uint8)
        mask[self.channel] = True

    def _slots(self, shown):
        """LookPlan._wheel_slots."""
        first, second = self.first[self.wheels], self.second[self.wheels]
        to_first = np.abs(first - shown).sum(axis=1)
        to_second = np.abs(second - shown).sum(axis=1)
        mixed = self.two[self.wheels].astype(bool) & np.isclose(
            to_first + to_second, np.abs(first - second).sum(axis=1))
        nearer = np.where((to_first <= to_second)[:, None], first, second)
        return nearest_slot(np.where(mixed[:, None], nearer, shown))


class Rainbow:
    """The COLOUR FX "rainbow" of LiveBuskLayer.render, for all lamps."""

    def __init__(self, members, rig, maps):
        share, scale = [], []
        channel, source = [], []
        for group, level in members:
            fixtures = sorted(group.fixtures, key=lambda f: f.x)
            for index, fixture in enumerate(fixtures):
                fm = channel_map_of(maps, fixture)
                if fm is None:
                    continue
                lamp = rig.lamp(fixture)
                kinds = [fm.red_channels, fm.green_channels, fm.blue_channels,
                         fm.cyan_channels, fm.magenta_channels,
                         fm.yellow_channels]
                kinds.append([] if any(kinds[:3])
                             else fm.color_wheel_channels)
                for kind, offsets in enumerate(kinds):
                    for offset in offsets:
                        channel.append(lamp.base + offset)
                        source.append((kind, len(share)))
                share.append(index / len(fixtures) * RAINBOW_SPREAD)
                scale.append(1.0 if fm.dimmer_channels else level)
        self.count = len(share)
        self.share, self.scale = np.array(share), np.array(scale)
        self.channel = np.array(channel, dtype=np.int64)
        kind, lamp = np.array(source, dtype=np.int64).reshape(-1, 2).T
        self.source = kind * self.count + lamp
        self.wheel = bool((kind == 6).any())

    def write(self, row, mask, now: float) -> None:
        if not len(self.channel):
            return
        hue = (now / RAINBOW_PERIOD_S + self.share) % 1.0
        sector = np.trunc(hue * 6.0)
        part = hue * 6.0 - sector
        sector = sector.astype(np.int64) % 6
        falling, rising = 1.0 - part, 1.0 - (1.0 - part)
        one, zero = np.ones(self.count), np.zeros(self.count)
        ways = np.stack([one, falling, zero, zero, rising, one])
        lamps = np.arange(self.count)
        colour = np.round(np.stack([
            ways[(sector + shift) % 6, lamps] for shift in (0, 4, 2)]) * 255)
        table = np.empty((7, self.count))
        table[0:3] = np.round(colour * self.scale)
        table[3:6] = np.round((255 - colour) * self.scale)
        if self.wheel:
            table[6] = nearest_slot(colour.T)
        row[self.channel] = table.ravel()[self.source].astype(np.uint8)
        mask[self.channel] = True


# -- the surface ---------------------------------------------------------------

class Picked:
    """What the Live tab claims, for one state of it."""

    def __init__(self, busk: "TableBusk", state, open_: bool, shapes,
                 patterns):
        rig, config = busk.rig, busk.config
        self.steps: List[tuple] = []        # (Looks or Rainbow or None, ...)
        claimed = [n for n in config.groups
                   if n in state.colours or n in state.flash
                   or n in state.colour_fx or n in state.looks]
        level = {n: state.group_level_local(n) if open_ else 0.0
                 for n in claimed}

        # Groups that share a lamp go one after the other.
        turn: Dict[int, int] = {}
        turns: List[list] = []
        for name in claimed:
            ids = [id(f) for f in config.groups[name].fixtures]
            at = max((turn.get(i, -1) for i in ids), default=-1) + 1
            turn.update(dict.fromkeys(ids, at))
            while len(turns) <= at:
                turns.append([])
            turns[at].append(name)
        for names in turns:
            looking = [n for n in names if n in state.looks]
            rainbow = [n for n in names if n not in state.looks
                       and state.colour_fx.get(n) == "rainbow"]
            still = [n for n in names if n not in state.looks]
            self._paint(busk, state, open_, still, patterns & set(still))
            if rainbow:
                self.steps.append((Rainbow([
                    (config.groups[n], level[n]) for n in rainbow],
                    rig, busk.maps), None))
            by_look: Dict[str, list] = {}
            for name in looking:
                first, second = busk.swatches.get(
                    state.colours.get(name), (None, None)) \
                    if name not in state.colour_fx else (None, None)
                by_look.setdefault(state.looks[name], []).append((
                    busk.painter._look_plan(config, name,
                                            config.groups[name]),
                    SimpleNamespace(
                        level=level[name], full=name in state.flash,
                        keep_dimmer=name in patterns
                        and name not in state.flash,
                        hue=name in state.colour_fx,
                        first=_hex_to_rgb(first or "#FFFFFF"),
                        second=_hex_to_rgb(second) if second else None)))
            for look, members in by_look.items():
                self.steps.append((Looks(look, members, rig), None))
        self._paint(busk, state, open_, [], patterns - set(claimed),
                    positions=state.positions, shapes=shapes)

    def _paint(self, busk, state, open_, names, patterns, positions=None,
               shapes=frozenset()) -> None:
        """The part that stands still, by the original."""
        if not (names or patterns or positions):
            return
        painter = busk.painter
        painter._state = SimpleNamespace(
            colours={n: state.colours[n] for n in names if n in state.colours},
            colour_fx={n: state.colour_fx[n] for n in names
                       if n in state.colour_fx},
            looks={}, running=(), bpm=120.0,
            flash=state.flash & set(names), positions=positions or {},
            submasters=state.submasters, blackout=state.blackout,
            # A chop of 1 Hz: open in its first half.
            strobe_on=True, strobe_rate=0, scene=None)
        painter._shape_groups_provider = lambda: shapes
        painter._dimmer_groups_provider = lambda: frozenset(patterns)
        row, mask = busk.rig.flat_frame(painter.render(
            0.25 if open_ else 0.75))
        channel = np.flatnonzero(mask)
        if len(channel):
            self.steps.append((None, (channel, row[channel])))


class TableBusk:
    """LiveBuskLayer as one row of values. Scenes are not covered."""

    def __init__(self, rig, state, swatches, engine, shape_groups,
                 dimmer_groups):
        self.rig, self.config, self.maps = rig, rig.config, rig.maps
        self.state, self.engine = state, engine
        self.shape_groups, self.dimmer_groups = shape_groups, dimmer_groups
        self.swatches = {s[0]: (s[2], s[3]) for s in swatches}
        self.painter = LiveBuskLayer(None, lambda: self.config, swatches)
        self.painter.set_fixture_maps(rig.maps)
        self.runner = LiveBuskLayer(state, lambda: self.config, swatches)
        self._picked: Dict[bool, Picked] = {}
        self._touched = None

    def render(self, now: float):
        """(values, claimed), None while the Live tab does nothing."""
        state = BuskStateSnapshot(self.state)
        if state.scene:
            raise NotImplementedError("scenes")
        self.runner._run_looks(state, now)
        base = self.engine.render_table(now)
        touched = (state.colours, state.colour_fx, state.looks, state.flash,
                   state.positions, state.submasters, state.blackout,
                   self.shape_groups(), self.dimmer_groups())
        if touched != self._touched:
            self._touched = touched
            self._picked.clear()
        open_ = not state.strobe_on or (now * (
            STROBE_MIN_HZ + (STROBE_MAX_HZ - STROBE_MIN_HZ)
            * (state.strobe_rate / 100.0))) % 1.0 < 0.5
        picked = self._picked.get(open_)
        if picked is None:
            picked = self._picked[open_] = Picked(
                self, state, open_, touched[-2], touched[-1])
        if base is None and not picked.steps:
            return None
        if not picked.steps:
            return base.row, base.mask
        if base is None:
            row = np.zeros(self.rig.size, np.uint8)
            mask = np.zeros(self.rig.size, bool)
        else:
            row, mask = base.row.copy(), base.mask.copy()
        for moving, still in picked.steps:
            if moving is None:
                row[still[0]] = still[1]
                mask[still[0]] = True
            elif isinstance(moving, Looks):
                moving.write(row, mask, self.runner._look_beats[moving.look],
                             now / RAINBOW_PERIOD_S)
            else:
                moving.write(row, mask, now)
        return row, mask
