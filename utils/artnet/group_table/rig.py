"""The lamps as numbers. Every channel of the rig has one number: 512 times
the place of its universe, plus the channel."""
from __future__ import annotations

from types import SimpleNamespace
from typing import Dict, List, Optional

import numpy as np

from utils.artnet.dmx_manager import channel_map_of
from utils.timeline_sampling import CHANNEL_CLASSES, DEFAULT_CLASS, LERP, SCALE
from utils.yoke import fixture_yoke

SEGMENTED = ("PIXELBAR", "BAR", "SUNSTRIP")

#: How a layer goes over the one below: see program.Folds.
OWN, FADE, HALF, KEEP = 0, 1, 2, 3
_FIRST = {SCALE: FADE, LERP: OWN}       # nothing below yet
_NEXT = {SCALE: FADE, LERP: FADE}

#: What a colour block can put on a channel, see program.ColourPart.
(RED, GREEN, BLUE, RED_W, GREEN_W, BLUE_W, WHITE, AMBER, CYAN, MAGENTA,
 YELLOW, UV, LIME, WHEEL_NEAREST, WHEEL_SET) = range(15)

_KINDS = (          # as in DMXManager._blend_classes, later ones win
    ("colour_wheel", "color_wheel_channels"), ("gobo", "gobo_channels"),
    ("prism", "prism_channels"), ("shutter", "strobe_channels"),
    ("focus", "focus_channels"), ("zoom", "zoom_channels"),
    ("pan", "pan_channels"), ("tilt", "tilt_channels"),
    ("pan", "pan_fine_channels"), ("tilt", "tilt_fine_channels"),
    ("cyan", "cyan_channels"), ("magenta", "magenta_channels"),
    ("yellow", "yellow_channels"), ("red", "red_channels"),
    ("green", "green_channels"), ("blue", "blue_channels"),
    ("white", "white_channels"), ("amber", "amber_channels"),
    ("uv", "uv_channels"), ("lime", "lime_channels"),
    ("dimmer", "dimmer_channels"))


def _ints(values) -> np.ndarray:
    return np.array(list(values), dtype=np.int64)


def _last(entries) -> list:
    """Of several writes to one channel only the last counts."""
    return list({entry[0]: entry for entry in entries}.values())


class Model:
    """What the blocks write on one kind of lamp, by channel offset."""

    def __init__(self, fm, kind: str):
        self.has_colour_pixels = bool(fm.red_channels or fm.white_channels)
        self.segmented = kind in SEGMENTED and (
            self.has_colour_pixels or len(fm.dimmer_channels) > 1)
        #: Its brightness goes into its colours, pixel by pixel.
        self.in_colour = self.segmented and self.has_colour_pixels
        dimmers = len(fm.dimmer_channels)
        if self.in_colour:
            self.segments = max(map(len, (
                fm.red_channels, fm.green_channels, fm.blue_channels,
                fm.white_channels)))
        else:
            self.segments = dimmers if self.segmented else 1
        self.sparkles = self.segments if self.segmented else max(dimmers, 1)
        self.has_dimmer = bool(dimmers)

        blend = {}
        for name, attribute in _KINDS:
            for offset in getattr(fm, attribute):
                blend[offset] = CHANNEL_CLASSES.get(name, DEFAULT_CLASS)

        def layout(entries, *names):
            entries = _last(entries)
            part = SimpleNamespace(
                offset=_ints(e[0] for e in entries),
                first=_ints(_FIRST.get(blend.get(e[0]), OWN)
                            for e in entries),
                next=_ints(_NEXT.get(blend.get(e[0]), HALF)
                           for e in entries))
            for number, name in enumerate(names, 1):
                setattr(part, name, np.array([e[number] for e in entries],
                                             dtype=float if name == "fixed"
                                             else np.int64))
            return part

        # A dimmer block: (offset, segment or -1, sparkle or -1, fixed).
        self.dimmer = layout(
            [(o, *((-1, -1, -1.0) if self.in_colour else
                   (n if self.segmented else 0, n, -2.0)))
             for n, o in enumerate(fm.dimmer_channels)]
            + [(o, -1, -1, float(v)) for o, v in fm.shutter_open.items()],
            "segment", "sparkle", "fixed")

        # A colour block: (offset, what, pixel or -1).
        mixed = 0 if fm.white_channels else 3
        lists = [(fm.red_channels, RED + mixed),
                 (fm.green_channels, GREEN + mixed),
                 (fm.blue_channels, BLUE + mixed),
                 (fm.white_channels, WHITE), (fm.amber_channels, AMBER),
                 (fm.cyan_channels, CYAN), (fm.magenta_channels, MAGENTA),
                 (fm.yellow_channels, YELLOW), (fm.uv_channels, UV),
                 (fm.lime_channels, LIME)]
        entries = [(o, what, n if self.in_colour and n < self.segments
                    else -1)
                   for offsets, what in lists for n, o in enumerate(offsets)]
        rgb = fm.red_channels or fm.green_channels or fm.blue_channels
        self.colour = layout(entries + ([] if rgb else [
            (o, WHEEL_NEAREST, -1) for o in fm.color_wheel_channels]),
            "what", "pixel")
        self.colour_wheel = layout(entries + [
            (o, WHEEL_SET, -1) for o in fm.color_wheel_channels],
            "what", "pixel")

        # A special block: (offset, 0 gobo, 1 prism, 2 focus, 3 zoom).
        self.special = layout(
            [(o, n) for n, offsets in enumerate((
                fm.gobo_channels, fm.prism_channels, fm.focus_channels,
                fm.zoom_channels)) for o in offsets], "what")

        # A movement: (offset, 0 pan, 1 pan fine, 2 tilt, 3 tilt fine).
        self.movement = layout(
            [(o, n) for n, offsets in enumerate((
                fm.pan_channels, fm.pan_fine_channels, fm.tilt_channels,
                fm.tilt_fine_channels))
             for o in offsets], "what")


class Lamp:
    __slots__ = ("number", "fixture", "map", "model", "base", "mover",
                 "referenced")


class RigTable:
    """All lamps of a project, from the channel maps the output uses."""

    def __init__(self, config, fixture_maps: Dict):
        self.config = config
        self.maps = fixture_maps
        universes = {int(u) for u in config.universes} | {
            int(f.universe) for f in config.fixtures}
        self.universes: List[int] = sorted(universes)
        self.place = {u: 512 * n for n, u in enumerate(self.universes)}
        self.size = 512 * len(self.universes)
        #: Why this rig cannot be calculated here, or None.
        self.problem: Optional[str] = None
        self.lamps: List[Lamp] = []
        self._by_id: Dict[int, Optional[Lamp]] = {}
        models: Dict[tuple, Model] = {}
        for fm in fixture_maps.values():
            f = fm.fixture
            key = (id(fm.fixture_def), fm.mode_name, f.type)
            if key not in models:
                models[key] = Model(fm, f.type)
            lamp = Lamp()
            lamp.number, lamp.fixture, lamp.map = len(self.lamps), f, fm
            lamp.model, lamp.mover = models[key], -1
            lamp.referenced = False
            lamp.base = self.place[int(fm.universe)] + fm.base_address
            self.lamps.append(lamp)
            self._by_id[id(f)] = lamp
        for f in config.fixtures:
            if id(f) not in self._by_id:
                fm = channel_map_of(fixture_maps, f)
                self._by_id[id(f)] = None if fm is None else \
                    self._by_id[id(fm.fixture)]
        self._check()
        self._movers()

    def lamp(self, fixture) -> Optional[Lamp]:
        found = self._by_id.get(id(fixture), self)
        if found is self:       # a copy of a fixture
            fm = channel_map_of(self.maps, fixture)
            found = None if fm is None else self._by_id[id(fm.fixture)]
        return found

    def _check(self) -> None:
        used = np.zeros(self.size, dtype=np.int64)
        for lamp in self.lamps:
            model, fm = lamp.model, lamp.map
            if lamp.fixture.type == "SUNSTRIP" and model.in_colour:
                self.problem = f"{lamp.fixture.name}: a strip with colours"
            offsets = {o for name in vars(fm) if name.endswith("_channels")
                       for o in getattr(fm, name)} | set(fm.shutter_open)
            if not offsets:
                continue
            if fm.base_address < 0 or fm.base_address + max(offsets) > 511:
                self.problem = f"{lamp.fixture.name}: beyond its universe"
                continue
            channels = lamp.base + _ints(offsets)
            if used[channels].any():
                self.problem = f"{lamp.fixture.name}: shares its channels"
            used[channels] = 1

    def _movers(self) -> None:
        """What the packets for the lamps need: the real yoke."""
        rows, channels, movers, parts = [], [], [], []
        for lamp in self.lamps:
            fm, f = lamp.map, lamp.fixture
            if not (fm.pan_channels and fm.tilt_channels):
                continue
            convert, flipped = fixture_yoke(f.manufacturer, f.model,
                                            fm.mode_name)
            turned = bool(getattr(f, "invert_pan", False)), \
                bool(getattr(f, "invert_tilt", False))
            lamp.referenced = convert and fm.pan_range / 2 >= 180.0
            if not convert and not any(turned):
                continue
            lamp.mover = len(rows)
            first = [lamp.base + o[0] if o else -1 for o in (
                fm.pan_channels, fm.pan_fine_channels, fm.tilt_channels,
                fm.tilt_fine_channels)]
            rows.append((*first, fm.pan_range, fm.tilt_range, convert,
                         flipped, *turned))
            for part, offsets in enumerate((
                    fm.pan_channels, fm.pan_fine_channels, fm.tilt_channels,
                    fm.tilt_fine_channels)):
                for offset in offsets:
                    channels.append(lamp.base + offset)
                    movers.append(lamp.mover)
                    parts.append(part)
        table = np.array(rows, dtype=float).reshape(-1, 10)
        self.movers = SimpleNamespace(
            count=len(rows), read=table[:, :4].astype(np.int64).T,
            pan_range=table[:, 4], tilt_range=table[:, 5],
            convert=table[:, 6] > 0, flipped=table[:, 7] > 0,
            invert_pan=table[:, 8] > 0, invert_tilt=table[:, 9] > 0,
            channel=_ints(channels), of=_ints(parts) * len(rows)
            + _ints(movers))
        self.movers.fine = self.movers.read[[1, 3]] >= 0

    # -- between universes and one long row -------------------------------

    def flat(self, by_universe) -> np.ndarray:
        """From {universe: 512 bytes}."""
        row = np.zeros(self.size, np.uint8)
        for universe, values in by_universe.items():
            at = self.place[int(universe)]
            row[at:at + 512] = np.frombuffer(bytes(values), np.uint8)
        return row

    def flat_frame(self, frame):
        """(values, claimed) from the frame of an arbiter layer."""
        return (self.flat({u: v for u, (v, _m) in frame.items()}),
                self.flat({u: m for u, (_v, m) in frame.items()}) > 0)
