"""The rig as arrays. A channel is one number: 512 * place of its universe
+ channel. A lamp is its number in the channel maps."""
from __future__ import annotations

import numpy as np

from config.models import primary_group
from utils.artnet.dmx_manager import SAFE_IDLE_PAN_TILT, channel_map_of
from utils.artnet.arbiter import (
    _COLOUR_CHANNEL_ATTRS, render_visible_floor, universe_mapping_from_config)
from utils.orientation import fixture_rotation_matrix
from utils.timeline_sampling import (
    CHANNEL_CLASSES, DEFAULT_CLASS, LERP, SCALE, SNAP)
from utils import yoke

from .dimmers import Sparkles

CLASS = {SCALE: 0, LERP: 1, SNAP: 2}
COLOURS = ("red", "green", "blue", "white", "amber", "cyan", "magenta",
           "yellow", "uv", "lime")
#: In the order of DMXManager._blend_classes: later ones win.
_KINDS = (("colour_wheel", "color_wheel_channels"),
          ("gobo", "gobo_channels"), ("prism", "prism_channels"),
          ("shutter", "strobe_channels"), ("focus", "focus_channels"),
          ("zoom", "zoom_channels"), ("pan", "pan_channels"),
          ("tilt", "tilt_channels"), ("pan", "pan_fine_channels"),
          ("tilt", "tilt_fine_channels"),
          *((c, f"{c}_channels") for c in (
              "cyan", "magenta", "yellow", "red", "green", "blue", "white",
              "amber", "uv", "lime", "dimmer")))


class Rig:
    """``maps``: the channel maps (DMXManager.fixture_maps). ``universes``:
    more than the config and the maps have."""

    def __init__(self, config, maps, universes=()):
        self.config = config
        self.maps = maps
        self.lamps = list(self.maps.values())
        self.number = {id(m): n for n, m in enumerate(self.lamps)}
        #: Those of the lamps, then the ones without a definition: they stay
        #: dark, but have a place among the others in a grid.
        self.fixtures = [m.fixture for m in self.lamps]
        known = set(map(id, self.fixtures))
        self.fixtures += [f for f in config.fixtures if id(f) not in known]
        self.universes = sorted(
            {int(u) for u in tuple(config.universes)}
            | {int(m.universe) for m in self.lamps}
            | {int(u) for u in universes}
            | set(universe_mapping_from_config(config)))
        self.place = {u: n for n, u in enumerate(self.universes)}
        self.size = 512 * len(self.universes)
        #: How each channel blends (0 scale, 1 lerp, 2 snap).
        self.blend = np.full(self.size, CLASS[DEFAULT_CLASS], np.int8)
        self.sparkles = Sparkles()
        #: Counts the changes of ``look_again``.
        self.version = 0
        #: A lamp turned into another kind: a new Rig is needed.
        self.outdated = False
        #: A lamp became another one: this rig is of no use any more.
        self.outdated = False
        self._build_segments()
        self._build_masks()
        self._build_heads()

    # -- addresses -----------------------------------------------------------

    def at(self, lamp, offset) -> int:
        """The channel, -1 where it lies outside of the universe."""
        channel = lamp.base_address + offset
        return 512 * self.place[lamp.universe] + channel \
            if 0 <= channel < 512 else -1

    def all_at(self, lamp, offsets) -> list:
        return [a for a in (self.at(lamp, o) for o in offsets) if a >= 0]

    def lamp_of(self, fixture):
        """The number of the fixture's lamp, None without a definition."""
        found = channel_map_of(self.maps, fixture)
        return None if found is None else self.number[id(found)]

    # -- what does not change ------------------------------------------------

    def _build_segments(self):
        """Every colour segment of the rig has a number, for the levels a
        dimmer effect leaves to the colour."""
        self.segments = []
        self.first_segment = []
        self.segment_scales = []        # else it is interpolated
        total = 0
        for lamp in self.lamps:
            count = max(len(lamp.red_channels), len(lamp.green_channels),
                        len(lamp.blue_channels), len(lamp.white_channels), 1)
            self.segments.append(count)
            self.first_segment.append(total)
            self.segment_scales += [not lamp.dimmer_channels] * count
            total += count
        self.segment_count = total
        self.segment_scales = np.array(self.segment_scales, bool)

    def _build_masks(self):
        size = self.size
        self.htp = np.zeros(size, bool)
        self.master = np.zeros(size, bool)
        self.idle = np.zeros(size, np.uint8)
        self.idle_claims = np.zeros(size, bool)
        for lamp in self.lamps:
            for kind, attribute in _KINDS:
                self.blend[self.all_at(lamp, getattr(lamp, attribute))] = \
                    CLASS[CHANNEL_CLASSES.get(kind, DEFAULT_CLASS)]
            self.master[self.master_channels(lamp)] = True
            self.htp[self.all_at(lamp, lamp.dimmer_channels)] = True

            def idle(offsets, value):
                where = self.all_at(lamp, offsets)
                self.idle[where] = value
                self.idle_claims[where] = True
            for offset, value in lamp.shutter_open.items():
                idle([offset], value)
            idle(lamp.color_wheel_channels, 0)
            for name in ("pan", "tilt", "pan_fine", "tilt_fine"):
                idle(getattr(lamp, f"{name}_channels"), SAFE_IDLE_PAN_TILT)
        self.floor = np.zeros(size, np.uint8)
        for universe, (values, claims) in \
                render_visible_floor(self.maps).items():
            start = 512 * self.place[int(universe)]
            self.floor[start:start + 512] = np.where(
                np.frombuffer(claims, np.uint8),
                np.frombuffer(values, np.uint8), 0)

    def master_channels(self, lamp) -> list:
        """What the grandmaster scales."""
        if lamp.dimmer_channels:
            return self.all_at(lamp, lamp.dimmer_channels)
        return [a for name in _COLOUR_CHANNEL_ATTRS
                for a in self.all_at(lamp, getattr(lamp, name))]

    def _build_heads(self):
        """Place, orientation and yoke of every lamp, one row each."""
        count = len(self.lamps)
        self.xyz = np.zeros((count, 3))
        self.to_local = np.zeros((count, 3, 3))
        self.ranges = np.array([(m.pan_range, m.tilt_range)
                                for m in self.lamps]).reshape(count, 2)
        self.fine = np.array([(bool(m.pan_fine_channels),
                               bool(m.tilt_fine_channels))
                              for m in self.lamps], bool).reshape(count, 2)
        self.converts = np.zeros(count, bool)
        self.flipped = np.zeros(count, bool)
        self.has_track = np.zeros(count, bool)
        wire = []           # rows of the lamps the hardware pass rewrites
        self._seen = [None] * len(self.fixtures)
        self._kinds = [self._kind_of(n) for n in range(count)]
        for n in range(len(self.fixtures)):
            self.look_again(n)
        for n, lamp in enumerate(self.lamps):
            fixture = lamp.fixture
            if not (lamp.pan_channels and lamp.tilt_channels):
                continue
            self.converts[n], self.flipped[n] = yoke.fixture_yoke(
                fixture.manufacturer, fixture.model, lamp.mode_name)
            self.has_track[n] = self.converts[n] \
                and lamp.pan_range / 2.0 >= 180.0
            if self.converts[n] or fixture.invert_pan or fixture.invert_tilt:
                wire.append(n)
        self.wire = np.array(wire, int)
        self.inverted = np.array(
            [(bool(self.lamps[n].fixture.invert_pan),
              bool(self.lamps[n].fixture.invert_tilt)) for n in wire],
            bool).reshape(len(wire), 2)

    def _kind_of(self, n: int):
        """What this rig is built from and the program changes in place."""
        fixture = self.fixtures[n]
        return (fixture.type, bool(fixture.invert_pan),
                bool(fixture.invert_tilt), yoke.fixture_yoke(
                    fixture.manufacturer, fixture.model,
                    self.lamps[n].mode_name))

    def look_again(self, n: int) -> bool:
        """Take over where a fixture hangs and how. True when that
        changed."""
        if n < len(self.lamps) and self._kind_of(n) != self._kinds[n]:
            self.outdated = True
        fixture = self.fixtures[n]
        group = primary_group(self.config, fixture)
        matrix = [group.matrix and (group.matrix.rows_from, tuple(
                      group.matrix.rows.items()))
                  for group in map(self.config.groups.get, fixture.groups)
                  if group is not None]
        now = (fixture.x, fixture.y, fixture.get_effective_z(group),
               fixture.get_effective_orientation(group), matrix)
        if now == self._seen[n]:
            return False
        self._seen[n] = now
        self.version += 1
        if n >= len(self.lamps):
            return True
        self.xyz[n] = now[:3]
        _, *angles = now[3]
        self.to_local[n] = fixture_rotation_matrix(*angles).T
        return True

    # -- frames as the layers of today have them -----------------------------

    def arrays(self, frame):
        """(values, claims) of {universe: (values, mask)}. KeyError: a
        universe the rig does not know."""
        values = np.zeros(self.size, np.uint8)
        claims = np.zeros(self.size, bool)
        for universe, (own, mask) in frame.items():
            at = 512 * self.place[int(universe)]
            values[at:at + 512] = np.frombuffer(own, np.uint8)
            claims[at:at + 512] = np.frombuffer(mask, np.uint8)
        return values, claims

    def universes_of(self, values) -> dict:
        """{universe: 512 bytes}"""
        data = values.tobytes()
        return {u: data[512 * n:512 * n + 512]
                for n, u in enumerate(self.universes)}
