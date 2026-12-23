"""The light calculated by a library in Rust (native/lightcore), without
Python's lock. Trial C of docs/profiling-plan.md, results in docs/trials/c.md.

Python stays the one who knows the project: it turns rig, song and Live tab
into lists of numbers and hands them over whenever something changes
(``Flat...`` below, in the order native/lightcore/src reads them). A frame is
then one call. With ``start_output`` the library also keeps the time and
sends the packets, and Python is not needed for a frame at all.

``RustEngine`` has the interface of ``scripts/frame_referee.py``.

Build the library:  cd native/lightcore && cargo build --release
"""
from __future__ import annotations

import copy
import ctypes
import math
import os
import sys
from typing import Dict, List, Optional, Tuple

import numpy as np

from config.models import audible_lanes, primary_group
from effects.spread import is_spread
from effects.timing import parse_speed
from utils.artnet import arbiter as arbiter_module
from utils.artnet.dmx_manager import (
    DMXManager, FixtureChannelMap, add_channel_map, channel_map_of)
from utils.artnet.live_engine import (
    SLOTS, LiveGroupEffectsBinder, LiveMovementBinder)
from utils.artnet.live_layer import (
    STROBE_MAX_HZ, STROBE_MIN_HZ, BuskStateSnapshot, _hex_to_rgb,
    aim_fixture_at_position)
from utils.artnet.look_writer import LookPlan
from utils.matrix_grid import group_grid, lane_grid, segment_channels
from utils.orientation import fixture_rotation_matrix
from utils.position_presets import compute_presets, group_has_movers
from utils.target_resolver import resolve_targets_unique
from utils.timeline_sampling import (
    LERP, SCALE, LaneSublanePlan, clamp_ramps, lane_sublane_blocks)
from utils.yoke import fixture_yoke

REPO_ROOT = os.path.abspath(
    os.path.join(os.path.dirname(__file__), "..", ".."))

# A name is its place in these lists over there (NAMES in dimmer.rs,
# motion.rs, looks.rs); an unknown effect is static, as in the effects.
DIMMERS = ("static", "stroke", "throb", "ping_pong", "chase", "wave",
           "waterfall", "fill", "random_stroke", "sparkle", "pulse",
           "strobe", "fade", "cascade", "heartbeat")
MOVEMENTS = ("static", "circle", "diamond", "square", "triangle", "figure_8",
             "lissajous", "random", "bounce", "linear_sweep", "fan")
LOOKS = ("roll", "wave", "ripple", "plasma", "rain", "sparkle", "checker",
         "gradient", "rainbow")
CHANNELS = ("dimmer", "red", "green", "blue", "white", "amber", "cyan",
            "magenta", "yellow", "uv", "lime", "pan", "tilt", "pan_fine",
            "tilt_fine", "color_wheel", "gobo", "prism", "focus", "zoom")
(SONG, LANE, AUDIBLE, LIVE, LOOK_PLAN, STAGE, KILL, PAUSE) = range(8)


# -- the library ---------------------------------------------------------------

def library_path() -> Optional[str]:
    """Where the built library is, or None."""
    name = {"win32": "lightcore.dll", "darwin": "liblightcore.dylib"}.get(
        sys.platform, "liblightcore.so")
    folder = os.path.join(REPO_ROOT, "native", "lightcore")
    for path in (os.environ.get("LIGHTCORE", ""),
                 os.path.join(folder, "target", "release", name),
                 os.path.join(folder, name)):
        if path and os.path.exists(path):
            return path
    return None


_library = None


def library():
    global _library
    if _library is None:
        path = library_path()
        if path is None:
            raise OSError("the library is not built (native/lightcore)")
        lib = ctypes.CDLL(path)
        numbers, handle = ctypes.c_void_p, ctypes.c_void_p
        size, double = ctypes.c_size_t, ctypes.c_double
        whole, big = ctypes.c_int, ctypes.c_int64
        for name, result, arguments in (
                ("lc_new", handle, (numbers, size)),
                ("lc_free", None, (handle,)),
                ("lc_error", size, (ctypes.c_char_p, size)),
                ("lc_change", whole, (handle, whole, big, big, numbers, size)),
                ("lc_take_clocks", whole, (handle, handle)),
                ("lc_frame", whole, (handle, double, double, numbers,
                                     numbers)),
                ("lc_clock", whole, (handle, double, whole)),
                ("lc_output_start", whole, (handle, numbers, size)),
                ("lc_output_stop", whole, (handle,)),
                ("lc_output_counts", whole, (handle, numbers))):
            function = getattr(lib, name)
            function.restype, function.argtypes = result, arguments
        _library = lib
    return _library


class CoreError(RuntimeError):
    pass


def _failed():
    room = ctypes.create_string_buffer(500)
    count = library().lc_error(room, len(room))
    raise CoreError(room.raw[:count].decode(errors="replace"))


class Core:
    """One rig in the library."""

    def __init__(self, tape: list):
        numbers = np.asarray(tape, dtype=np.float64)
        self._lib = library()
        self._handle = self._lib.lc_new(numbers.ctypes.data, len(numbers))
        if not self._handle:
            _failed()

    def _call(self, name: str, *arguments) -> None:
        if getattr(self._lib, name)(self._handle, *arguments):
            _failed()

    def change(self, kind: int, tape=(), a: int = 0, b: int = 0) -> None:
        numbers = np.asarray(tape, dtype=np.float64)
        self._call("lc_change", kind, a, b, numbers.ctypes.data, len(numbers))

    def take_clocks(self, other: "Core") -> None:
        self._call("lc_take_clocks", other._handle)

    def frame(self, position: Optional[float], now: float, node: np.ndarray,
              viewer: np.ndarray) -> None:
        self._call("lc_frame", math.nan if position is None else position,
                   now, node.ctypes.data, viewer.ctypes.data)

    def clock(self, position: Optional[float], runs: bool = True) -> None:
        self._call("lc_clock", math.nan if position is None else position,
                   int(runs))

    def start_output(self, hertz: float, port: int, viewer_ip: str,
                     node_ips: List[str]) -> None:
        tape = [hertz, port, *_text(viewer_ip), len(node_ips)]
        for ip in node_ips:
            tape += _text(ip)
        numbers = np.asarray(tape, dtype=np.float64)
        self._call("lc_output_start", numbers.ctypes.data, len(numbers))

    def stop_output(self) -> None:
        self._call("lc_output_stop")

    def counts(self) -> dict:
        found = np.zeros(4, dtype=np.uint64)
        self._call("lc_output_counts", found.ctypes.data)
        return dict(zip(("frames", "late", "worst_us", "errors"),
                        map(int, found)))

    def close(self) -> None:
        if self._handle:
            self._lib.lc_free(self._handle)
            self._handle = None


# -- the project as numbers ------------------------------------------------------

def _text(text: str) -> list:
    data = text.encode()
    return [len(data), *data]


class _Kind:
    """What all lamps of one model and mode have in common."""

    def __init__(self, fixture, definition, config):
        self.map = FixtureChannelMap(fixture, definition, config)
        self.base = self.map.base_address
        fm = self.map
        numbers, channels = [], []      # the second: is it a channel?

        def add(values, are_channels):
            numbers.extend(values)
            channels.extend([are_channels] * len(values))

        for name in CHANNELS:
            offsets = getattr(fm, f"{name}_channels")
            add([len(offsets)], False)
            add(offsets, True)
        add([len(fm.shutter_open)], False)
        for offset, value in fm.shutter_open.items():
            add([offset], True)
            add([value], False)
        blends = DMXManager._blend_classes(None, fm)
        del fm._blend_class_table       # holds the addresses of this lamp
        add([len(blends)], False)
        for (_universe, channel), blend in blends.items():
            add([channel - self.base], True)
            add([0 if blend == SCALE else 1 if blend == LERP else 2], False)
        self.numbers = np.array(numbers, dtype=float)
        self.channels = np.array(channels, dtype=bool)
        self.yoke = fixture_yoke(fixture.manufacturer, fixture.model,
                                 fm.mode_name)
        # As DMXManager._apply_dimmer_block, for the places on a grid.
        colours = [fm.red_channels, fm.green_channels, fm.blue_channels,
                   fm.white_channels]
        self.of_segments = {}
        for kind in ("PIXELBAR", "BAR", "SUNSTRIP"):
            if fm.red_channels or fm.white_channels:
                self.of_segments[kind] = segment_channels(
                    colours, max(map(len, colours)))
            elif len(fm.dimmer_channels) > 1:
                self.of_segments[kind] = segment_channels(
                    [fm.dimmer_channels], len(fm.dimmer_channels))

    def map_of(self, fixture) -> FixtureChannelMap:
        own = copy.copy(self.map)
        own.fixture, own.universe = fixture, fixture.universe
        own.base_address = fixture.address - 1
        return own

    def tape(self, place: int, base: int) -> list:
        """The channels of a lamp at ``base`` in the universe at ``place``."""
        channels = self.numbers[self.channels] + base
        outside = (channels < 0) | (channels >= 512)
        channels += 512 * place
        channels[outside] = -1
        numbers = self.numbers.copy()
        numbers[self.channels] = channels
        return numbers.tolist()


class _Silent:
    """A sender for the arbiter that only answers questions here."""
    target_ip = "127.0.0.1"

    def send_dmx(self, *_args, **_kwargs):
        return True

    def close(self):
        pass


class FlatRig:
    """The patch: channel maps as everywhere in the program, and the same as
    numbers."""

    def __init__(self, config, definitions=None):
        from utils.fixture_utils import load_fixture_definitions_from_qlc
        self.config = config
        if definitions is None:
            definitions = load_fixture_definitions_from_qlc(
                {(f.manufacturer, f.model) for f in config.fixtures})
        self.definitions = definitions
        self.maps: Dict[str, FixtureChannelMap] = {}
        kinds: Dict[tuple, _Kind] = {}
        self._kind_of: List[_Kind] = []
        for fixture in config.fixtures:
            definition = definitions.get(
                f"{fixture.manufacturer}_{fixture.model}")
            if not definition:
                continue
            key = (fixture.manufacturer, fixture.model, fixture.current_mode)
            if key not in kinds:
                kinds[key] = _Kind(fixture, definition, config)
            add_channel_map(self.maps, kinds[key].map_of(fixture))
            self._kind_of.append(kinds[key])
        self.index = {id(m): n for n, m in enumerate(self.maps.values())}
        self._of_fixture = {id(m.fixture): n
                            for n, m in enumerate(self.maps.values())}

        # The arbiter answers what goes where; it never runs here.
        self.arbiter = arbiter_module.OutputArbiter(config, _Silent())
        self.arbiter.set_fixture_maps(self.maps)
        self.universes = sorted(
            set(self.arbiter._universes) | {int(u) for u in config.universes}
            | {int(f.universe) for f in config.fixtures})
        self.place = {u: n for n, u in enumerate(self.universes)}
        self.wires = [self.arbiter._wire_universe(u) for u in self.universes]
        self.group_number = {g: n for n, g in enumerate(config.groups)}
        self._planes = None
        self._resolved: Dict[tuple, tuple] = {}

    @property
    def planes(self) -> dict:
        if self._planes is None:
            from autogen.spatial import compute_stage_planes
            self._planes = {p.name: p
                            for p in compute_stage_planes(self.config)}
        return self._planes

    def lamp(self, fixture) -> int:
        """The number of a lamp, -1 without a definition."""
        found = self._of_fixture.get(id(fixture))
        if found is None:
            own = channel_map_of(self.maps, fixture)
            found = -1 if own is None else self.index[id(own)]
        return found

    def lamps(self, fixtures) -> list:
        return [len(fixtures), *map(self.lamp, fixtures)]

    def _mask(self, masks) -> list:
        found = [512 * self.place[u] + int(c) for u, mask in masks.items()
                 for c in np.flatnonzero(np.frombuffer(mask, np.uint8))]
        return [len(found), *found]

    def tape(self) -> list:
        config = self.config
        tape = [len(self.wires), *(-1 if w is None else w
                                   for w in self.wires), len(self.maps)]
        turns: Dict[tuple, list] = {}
        for kind, fm in zip(self._kind_of, self.maps.values()):
            fixture = fm.fixture
            group = primary_group(config, fixture)
            angles = fixture.get_effective_orientation(group)[1:]
            if angles not in turns:
                turns[angles] = fixture_rotation_matrix(
                    *angles).ravel().tolist()
            tape += _text(fixture.name)
            tape.append({"PIXELBAR": 1, "BAR": 1, "SUNSTRIP": 2}.get(
                fixture.type, 0))
            tape += [fm.pan_range, fm.tilt_range, fixture.x, fixture.y,
                     fixture.get_effective_z(group), *turns[angles],
                     *kind.yoke, bool(getattr(fixture, "invert_pan", False)),
                     bool(getattr(fixture, "invert_tilt", False))]
            tape += kind.tape(self.place[fm.universe], fm.base_address)
        tape.append(len(config.groups))
        for group in config.groups.values():
            tape += self.lamps(sorted(group.fixtures, key=lambda f: f.x))
        floor = [(512 * self.place[u] + int(c), values[c])
                 for u, (values, mask) in self.arbiter._floor.items()
                 for c in np.flatnonzero(np.frombuffer(mask, np.uint8))]
        tape.append(len(floor))
        for entry in floor:
            tape += entry
        tape += self._mask(self.arbiter._htp_masks)
        tape += self._mask(self.arbiter._gm_masks)
        return tape

    def lit(self, fixtures) -> list:
        """The intensity channels of these lamps."""
        maps = {n: m for n, m in enumerate(
            channel_map_of(self.maps, f) for f in fixtures) if m is not None}
        return self._mask(
            arbiter_module.build_channel_class_masks(maps)[1])

    # -- lanes -------------------------------------------------------------

    def song_tape(self, structure, lanes) -> list:
        tape = [structure.default_bpm, len(structure.parts)]
        before = None
        for part in structure.parts:
            tape += [part.start_time, part.duration, part.bpm,
                     part.bpm if before is None else before,
                     part.transition != "instant"]
            before = part.bpm
        heard = set(map(id, audible_lanes(lanes)))
        tape.append(len(lanes))
        for lane in lanes:
            tape += self.lane_tape(lane, id(lane) in heard)
        return tape

    def lane_tape(self, lane, heard: bool = True) -> list:
        targets = tuple(lane.fixture_targets or ())
        if targets not in self._resolved:
            self._resolved[targets] = resolve_targets_unique(
                list(targets), self.config)
        return self.blocks_tape(self._resolved[targets], lane.light_blocks,
                                self.planes, heard)

    def blocks_tape(self, fixtures, light_blocks, planes, heard=True) -> list:
        """A lane: its lamps and its blocks, those of all envelopes in the
        order they start, with the fades they really have."""
        ordered = sorted(fixtures, key=lambda f: f.x)
        tape = [heard, *self.lamps(ordered), *self.lamps(list(fixtures))]
        if not fixtures:
            return tape + [0, 0, 0, 0]
        lane = _Envelopes(light_blocks)
        places: Dict[tuple, list] = {}
        for attribute, flat in (
                ("dimmer_blocks", lambda b: self._dimmer(b, ordered, places)),
                ("colour_blocks", _colour),
                ("movement_blocks", lambda b: self._movement(b, planes)),
                ("special_blocks", _special)):
            entries = LaneSublanePlan(
                lane_sublane_blocks(lane, attribute)).entries
            tape.append(len(entries))
            for entry in entries:
                block = entry.block
                tape += [block.start_time, block.end_time, *clamp_ramps(
                    entry.ramp_in, entry.ramp_out,
                    block.end_time - block.start_time)]
                tape += flat(block)
        return tape

    def _dimmer(self, block, ordered, places) -> list:
        tape = [_number(DIMMERS, block.effect_type),
                parse_speed(block.effect_speed), block.intensity,
                block.direction == "down", block.direction == "out",
                block.chase_scope == "global",
                block.phase_offset_per_fixture, block.build_fraction]
        if not is_spread(block):
            return tape + [False]
        key = (block.spread, block.spread_mirror, block.spread_blocks)
        if key not in places:
            grid = lane_grid(self.config, ordered, [block])
            count, found = 1, [len(ordered)]
            for number, fixture in enumerate(ordered):
                lamp = self.lamp(fixture)
                if lamp < 0:
                    found.append(0)
                    continue
                own = grid.places(number, *key, self._kind_of[
                    lamp].of_segments.get(fixture.type))
                count = own[0][1]
                found += [len(own), *(n for n, _count in own)]
            places[key] = [count, *_text(grid.seed), *found]
        return tape + [True, block.spread == "centre", *places[key]]

    def _movement(self, block, planes) -> list:
        try:
            ratio = [int(n) for n in block.lissajous_ratio.split(":")[:2]]
            ratio = [ratio[0], ratio[1]]
        except (ValueError, IndexError):
            ratio = [1, 2]
        tape = [_number(MOVEMENTS, block.effect_type),
                parse_speed(block.effect_speed), block.pan, block.tilt,
                block.pan_min, block.pan_max, block.tilt_min, block.tilt_max,
                block.pan_amplitude, block.tilt_amplitude, *ratio]
        tape += [True, block.phase_offset_degrees] \
            if block.phase_offset_enabled else [False]
        plane = planes.get(block.target_plane_name) \
            if block.target_plane_name else None
        if plane is not None:
            return tape + [2, *plane.point, *plane.u_axis, *plane.v_axis]
        spot = self.config.spots.get(block.target_spot_name) \
            if block.target_spot_name else None
        if spot is not None:
            return tape + [1, spot.x, spot.y, spot.z]
        if block.target_point:
            return tape + [1, *block.target_point[:3]]
        return tape + [0]


class _Envelopes:
    def __init__(self, light_blocks):
        self.light_blocks = light_blocks


def _number(names, name) -> int:
    return names.index(name) if name in names else 0


def _colour(block) -> list:
    return [block.red, block.green, block.blue, block.white, block.amber,
            block.cyan, block.magenta, block.yellow, block.uv, block.lime,
            int(block.color_wheel_position)
            if block.color_mode == "Wheel" else -1]


def _special(block) -> list:
    return [min(255, block.gobo_index * 25), 128 if block.prism_enabled else 0,
            int(block.focus), int(block.zoom)]


def look_plan_tape(plan: LookPlan, place: Dict[int, int]) -> list:
    p = plan.places
    tape = [len(p.u)]
    for cell in zip(p.u, p.v, p.row, p.col, p.nth):
        tape += cell
    tape += [p.rows, p.cols, len(plan._undimmed), *sorted(plan._undimmed)]
    for targets in (plan.red, plan.green, plan.blue, plan.white,
                    plan.white_only, *plan.cmy, plan.dark, plan.wheel,
                    plan.master, plan.dimmer, plan.plain):
        pairs = [n for universe, channels, cells in targets.arrays
                 for pair in zip((channels + 512 * place[universe]).tolist(),
                                 cells.tolist()) for n in pair]
        tape += [len(pairs) // 2, *pairs]
    tape.append(len(plan.shutters))
    for universe, channel, value in plan.shutters:
        tape += [512 * place[universe] + channel, value]
    return tape


class _Slots:
    """Takes the place of LiveEngine for the binders of the Live tab: what
    they start and stop runs in the library."""

    def __init__(self, engine: "RustEngine"):
        self._engine = engine
        self._numbers: Dict[str, int] = {}
        self._active: Dict[str, None] = {}

    def forget(self) -> None:
        self._active.clear()

    def _number(self, slot: str) -> int:
        return self._numbers.setdefault(slot, len(self._numbers))

    def order(self) -> list:
        return [self._number(s) for s in sorted(
            self._active,
            key=lambda s: (SLOTS.index(s.split(":", 1)[0]), s))]

    # -- what the binders call -----------------------------------------------

    def set_bpm(self, bpm: float) -> None:
        pass                    # part of the Live state

    def is_active(self, slot: str) -> bool:
        return slot in self._active

    def stage(self, slot, lanes, loop_beats, bpm, config_override=None,
              stage_planes=None, phase_from=None) -> None:
        rig = self._engine.rig
        passes: Dict[float, list] = {}
        for entry in lanes:
            ahead = float(entry[2]) if len(entry) > 2 else 0.0
            passes.setdefault(ahead, []).append(entry)
        tape = [bpm, loop_beats, len(passes)]
        for ahead in sorted(passes):
            tape += [ahead, len(passes[ahead])]
            for entry in passes[ahead]:
                tape += rig.blocks_tape(entry[0], entry[1],
                                        stage_planes or {})
        donor = self._number(phase_from) if phase_from in self._active else -1
        self._engine.core.change(STAGE, tape, self._number(slot), donor)
        self._active[slot] = None

    def kill(self, slot: str) -> None:
        if slot in self._active:
            self._engine.core.change(KILL, a=self._number(slot))
            del self._active[slot]

    def pause(self, slot: str, paused: bool = True) -> None:
        if slot in self._active:
            self._engine.core.change(PAUSE, a=self._number(slot),
                                     b=int(bool(paused)))


class RustEngine:
    """Rig, song and Live tab of a project in the library."""

    def __init__(self, config, song: str):
        from gui.tabs.live_tab import COLOUR_SWATCHES, LiveState
        from riffs.riff_library import RiffLibrary
        from timeline.song_structure import SongStructure

        #: Why today's code runs instead; everything here is on the new path.
        self.fallback_reason: Optional[str] = None
        self.config = config
        self.song = config.songs[song]
        self.structure = SongStructure()
        self.structure.load_from_show_parts(self.song.parts)
        self.state = LiveState()
        self.state.update_from_config(config.groups)
        self.swatches = {s[0]: (s[2], s[3]) for s in COLOUR_SWATCHES}
        self.slots = _Slots(self)
        self.riffs = RiffLibrary().riffs
        self.binders = (
            LiveGroupEffectsBinder(
                self.state, self.slots, lambda: self.config, self.riffs.get,
                category="intensity", state_attr="intensities",
                record_kind="intensity"),
            LiveMovementBinder(self.state, self.slots, lambda: self.config))
        self.core: Optional[Core] = None
        self._load()

    def _load(self, definitions=None) -> None:
        self.rig = FlatRig(self.config, definitions)
        self.core = Core(self.rig.tape())
        self._planned = set()
        self.core.change(SONG, self.rig.song_tape(
            self.structure, self.song.timeline_data.lanes))
        count = len(self.rig.universes)
        self._node = np.zeros((count, 512), np.uint8)
        self._viewer = np.zeros((count, 512), np.uint8)
        self._sent = [(n, wire) for n, wire in enumerate(self.rig.wires)
                      if wire is not None]

    # -- changes -------------------------------------------------------------

    def change_lane(self, number: int) -> None:
        """A block of this lane was changed, added or removed."""
        lanes = self.song.timeline_data.lanes
        heard = any(lane is lanes[number] for lane in audible_lanes(lanes))
        self.core.change(LANE, self.rig.lane_tape(lanes[number], heard),
                         number)

    def change_audible(self) -> None:
        """MUTE or SOLO of a lane."""
        lanes = self.song.timeline_data.lanes
        heard = set(map(id, audible_lanes(lanes)))
        self.core.change(AUDIBLE, [id(lane) in heard for lane in lanes])

    def change_rig(self) -> None:
        """Lamps, groups or the stage were changed. The old core goes on
        until the new one is complete."""
        old, definitions = self.core, self.rig.definitions
        known = {f"{f.manufacturer}_{f.model}" for f in self.config.fixtures}
        self._load(definitions if known <= set(definitions) else None)
        self.slots.forget()
        for binder in self.binders:
            binder.restage()
        self._hand_over_live()
        self.core.take_clocks(old)
        old.close()

    # -- the interface of the referee ------------------------------------------

    def live(self, **state) -> None:
        for name, value in state.items():
            if not hasattr(self.state, name):
                raise AttributeError(f"the Live tab has no {name!r}")
            setattr(self.state, name, value)
        for names, known in ((self.state.colours, self.swatches),
                             (self.state.looks, LOOKS),
                             (self.state.intensities, self.riffs),
                             (self.state.shapes, MOVEMENTS)):
            unknown = set(names.values()) - set(known)
            if unknown:
                raise ValueError(f"unknown on the Live tab: {sorted(unknown)}")
        for binder in self.binders:
            binder.sync()
        self._hand_over_live()

    def _hand_over_live(self) -> None:
        """LiveBuskLayer.render without what changes from frame to frame."""
        state, rig = BuskStateSnapshot(self.state), self.rig
        groups = self.config.groups
        patterns = self.binders[0].dimmer_groups()
        shaped = self.binders[1].active_groups()
        held = [f for g in state.flash if g in groups
                for f in groups[g].fixtures]
        order = self.slots.order()
        tape = [len(order), *order, state.bpm]
        tape += [True, STROBE_MIN_HZ + (STROBE_MAX_HZ - STROBE_MIN_HZ)
                 * (state.strobe_rate / 100.0)] if state.strobe_on else [False]
        tape += [self.state.grandmaster, bool(self.state.dbo),
                 bool(state.blackout), *rig.lit(held)]
        tape += [look in state.paused_looks for look in LOOKS]

        busks, count, claimed = [], 0, set()
        aims, presets = [], None

        def aim(fm, offsets, value):
            for offset in offsets:
                channel = fm.base_address + offset
                if 0 <= channel < 512:
                    aims.append((512 * rig.place[fm.universe] + channel,
                                 max(0, min(255, int(value)))))

        for name, group in groups.items():
            fx, look = state.colour_fx.get(name), state.looks.get(name)
            coloured = name in state.colours or name in state.colour_fx
            if coloured or name in state.flash or look:
                claimed.add(name)
                count += 1
                first, second = (None, None) if fx else self.swatches.get(
                    state.colours.get(name), (None, None))
                busks += [rig.group_number[name], coloured, bool(first)]
                if first:
                    busks += [*_hex_to_rgb(first), bool(second),
                              *(_hex_to_rgb(second) if second else ())]
                busks += [0 if not fx else 1 if fx == "rainbow" else 2,
                          state.group_level_local(name), name in state.flash,
                          name in patterns, LOOKS.index(look) if look else -1]
                if look and name not in self._planned:
                    self.core.change(LOOK_PLAN, look_plan_tape(
                        LookPlan(group_grid(self.config, group),
                                 list(group.fixtures), rig.maps), rig.place),
                        rig.group_number[name])
                    self._planned.add(name)
            position = state.positions.get(name)
            if position and name not in shaped and group_has_movers(group):
                if presets is None:
                    presets = {p.preset_id: p
                               for p in compute_presets(self.config)}
                for fixture in group.fixtures:
                    fm = channel_map_of(rig.maps, fixture)
                    if fm is not None:
                        aim_fixture_at_position(aim, self.config, presets,
                                                position, fixture, fm)
        tape += [count, *busks]
        dark = [rig.group_number[g] for g in patterns - claimed]
        tape += [len(dark), *dark, len(aims)]
        for entry in aims:
            tape += entry
        self.core.change(LIVE, tape)

    def frame(self, position: Optional[float], now: float
              ) -> Tuple[Dict[int, bytes], Dict[int, bytes]]:
        self.core.frame(position, now, self._node, self._viewer)
        node, viewer = self._node.tobytes(), self._viewer.tobytes()
        return ({wire: node[512 * n:512 * n + 512] for n, wire in self._sent},
                {wire: viewer[512 * n:512 * n + 512]
                 for n, wire in self._sent})

    def fine_pairs(self) -> List[Tuple[int, int, int]]:
        pairs = set()
        for lamp in self.rig.maps.values():
            wire = self.rig.arbiter._wire_universe(lamp.universe)
            for coarse, fine in (
                    (lamp.pan_channels, lamp.pan_fine_channels),
                    (lamp.tilt_channels, lamp.tilt_fine_channels)):
                for pair in zip(coarse, fine):
                    pair = [lamp.get_absolute_address(c)[1] for c in pair]
                    if wire is not None and max(pair) < 512:
                        pairs.add((wire, *pair))
        return sorted(pairs)

    def close(self) -> None:
        self.core.close()
