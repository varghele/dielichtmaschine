"""The exported shows in the real QLC+, against the app's own output.

Exports a show, plays it in QLC+ (in the sandbox, on a virtual screen) and
records its ArtNet. Every frame must be what the app itself would put on the
wire at that moment. Plays in real time: run this tier with ``-n 6``.

Not compared, because it is no difference in the light:
- everything but the dimmer of a lamp that is dark in the app,
- the fine channels of pan and tilt, which the export leaves out,
- two shutter values that are both open,
- a dimmer of built-in colour programs (MagicBlade), which never run,
- pan and tilt of a head without a movement block: the app parks it, QLC+
  leaves it at the last position or at 0,
- the moment one block ends and the next begins: QLC+ stops the one
  sequence before it starts the next and is dark for a tick or two.
"""

import json
import os
import shutil
import xml.etree.ElementTree as ET

import numpy as np
import pytest

from config.models import (
    ColourBlock, Configuration, DimmerBlock, LightBlock, LightLane,
    MovementBlock, Setlist, ShowPart, Song, TimelineData)
from tests.desk import sandbox

NS = "{http://www.qlcplus.org/Workspace}"
VERSIONS = pytest.mark.parametrize("version", [4, pytest.param(
    5, marks=pytest.mark.skipif(not os.path.exists(sandbox.QLC5),
                                reason="QLC+ 5 is not unpacked"))])
SHOWS = ["band_midsize", "club_band", "dj_edm", "festival_mainstage",
         "theatre_static"]
GRID_MS = 10            # how finely the app's own output is sampled
WINDOW_MS = 100         # QLC+ ticks at 50 Hz, a step holds its value
EDGE_MS = 80            # around the edges of a block
TOLERANCE = 3           # DMX steps

_reason = sandbox.missing()
pytestmark = [pytest.mark.desk,
              pytest.mark.skipif(_reason is not None, reason=str(_reason))]


class _Wire:
    """A sender that keeps what the arbiter would send."""

    target_ip = "127.0.0.2"

    def __init__(self):
        self.frame = {}

    def send_dmx(self, universe, data, force=False):
        self.frame[universe] = bytes(data)
        return True

    def close(self):
        pass


def native_output(config, song, length_ms):
    """({wire universe: [frame every GRID_MS]}, the channel maps) of the
    app's own playback."""
    from timeline.song_structure import SongStructure
    from utils.artnet import OutputArbiter, ShowsArtNetController
    from utils.fixture_utils import load_fixture_definitions_from_qlc
    structure = SongStructure()
    structure.load_from_show_parts(song.parts)
    wire = _Wire()
    arbiter = OutputArbiter(config=config, sender=wire)
    controller = ShowsArtNetController(
        config, load_fixture_definitions_from_qlc(
            {(f.manufacturer, f.model) for f in config.fixtures}),
        song_structure=structure, arbiter=arbiter)
    try:
        controller.set_light_lanes(song.timeline_data.lanes)
        controller.output_enabled = True
        assert controller.start_playback()
        frames = {}
        for ms in range(0, length_ms + 1, GRID_MS):
            controller.update_position(ms / 1000)
            arbiter.tick_once(ms / 1000)
            for universe, frame in wire.frame.items():
                frames.setdefault(universe, []).append(frame)
        return frames, dict(controller.dmx_manager.fixture_maps)
    finally:
        controller.cleanup()


def play_in_qlcplus(version, config, song, tmp_path):
    """[(ms, universe, frame)] as QLC+ sends the exported song."""
    from utils.create_workspace import create_qlc_workspace
    workspace = str(tmp_path / "show.qxw")
    create_qlc_workspace(config, {"generate_vc": False}, workspace)
    show = next(f for f in ET.parse(workspace).getroot().iter(NS + "Function")
                if f.get("Type") == "Show" and f.get("Name") == song.name)
    home = tmp_path / "home"
    shutil.copytree(os.path.join(sandbox.REPO_ROOT, "custom_fixtures"),
                    home / ".qlcplus" / "fixtures")
    recording = tmp_path / "recording.json"
    seconds = sum(p.duration for p in song.parts)
    screen, program, platform = [], ["qlcplus"], "offscreen"
    if version == 5:    # has no offscreen platform
        screen = ["xvfb-run", "-a", "-s",
                  "-screen 0 1600x1000x24 +extension GLX"]
        program, platform = [sandbox.QLC5], "xcb"
    result = sandbox.run(
        [*screen, "/usr/bin/python3", os.path.join(os.path.dirname(__file__),
                                          "qlc_player.py"),
         workspace, show.get("ID"), seconds, recording, *program],
        home, qlc=True, timeout=seconds + 60, QT_QPA_PLATFORM=platform,
        LIBGL_ALWAYS_SOFTWARE="1",
        PYTHONPATH="", LD_LIBRARY_PATH="")
    assert result.returncode == 0, result.stdout[-3000:]
    with open(recording) as f:
        return [(at, u, bytes.fromhex(h)) for at, u, h in json.load(f)]


def _open_ranges(fixture_map, channel):
    from utils.shutter import _open_ranges, _shutter_channels
    return _open_ranges(_shutter_channels(
        fixture_map.fixture_def, fixture_map.mode_name)[channel])


class Lamp:
    """What to compare on one fixture, and when."""

    def __init__(self, fixture, fixture_map, song, config):
        from utils.effects_utils import get_channels_by_property
        from utils.target_resolver import resolve_targets_unique
        self.name = fixture.name
        self.universe = fixture.universe - 1
        self.base = fixture.address - 1
        real = {c["channel"] for channels in get_channels_by_property(
            fixture_map.fixture_def, fixture_map.mode_name,
            ["IntensityMasterDimmer", "IntensityDimmer"]).values()
            for c in channels}
        self.dimmer = real or set(fixture_map.dimmer_channels)
        unused = set(fixture_map.dimmer_channels) - self.dimmer
        self.emitters = {
            n for colour in ("red", "green", "blue", "white")
            for n in getattr(fixture_map, colour + "_channels")}
        self.moves = set(fixture_map.pan_channels + fixture_map.tilt_channels)
        fine = set(fixture_map.pan_fine_channels
                   + fixture_map.tilt_fine_channels)
        self.shutters = {n: _open_ranges(fixture_map, n)
                         for n in fixture_map.shutter_open}
        mode = next(m for m in fixture.available_modes
                    if m.name == fixture.current_mode)
        self.channels = [n for n in range(mode.channels) if n not in fine | unused]
        blocks = [b for lane in song.timeline_data.lanes
                  if any(f is fixture for f in
                         resolve_targets_unique(lane.fixture_targets, config))
                  for b in lane.light_blocks]
        parts = [p for b in blocks for p in (
            b, *b.dimmer_blocks, *b.colour_blocks, *b.movement_blocks,
            *b.special_blocks)]
        self.edges = {1000 * t for p in parts
                      for t in (p.start_time, p.end_time)}
        self.moving = [(1000 * m.start_time, 1000 * m.end_time)
                       for b in blocks for m in b.movement_blocks]

    def differences(self, ms, frame, near):
        """[(channel, QLC+, lowest, highest of the app)]"""
        if any(abs(ms - edge) <= EDGE_MS for edge in self.edges):
            return []
        light = self.dimmer or self.emitters
        dark = not any(f[self.base + n] for f in near for n in light)
        moving = any(start <= ms < end for start, end in self.moving)
        found = []
        for n in self.channels:
            if n not in light and (dark or n in self.moves and not moving):
                continue
            got = frame[self.base + n]
            low = min(f[self.base + n] for f in near)
            high = max(f[self.base + n] for f in near)
            if low - TOLERANCE <= got <= high + TOLERANCE:
                continue
            if n in self.shutters and any(
                    a <= got <= b for a, b in self.shutters[n]):
                continue
            found.append((n, got, low, high))
        return found


def differences(lamps, native, played, length_ms, latency):
    """[(ms, fixture, channel, QLC+, lowest, highest of the app)]"""
    found, checked, reach = [], 0, WINDOW_MS // GRID_MS
    for at, universe, frame in played:
        ms = at - latency
        if not 300 <= ms <= length_ms - 200 or universe not in native:
            continue
        middle = round(ms / GRID_MS)
        near = native[universe][max(0, middle - reach):middle + reach + 1]
        for lamp in lamps:
            if lamp.universe == universe:
                checked += len(lamp.channels)
                found += [(round(ms), lamp.name, *difference) for difference
                          in lamp.differences(ms, frame, near)]
    assert checked > 1000, "QLC+ sent next to nothing"
    return found, checked


def compare(version, config, song, tmp_path):
    from timeline.song_structure import SongStructure
    SongStructure().load_from_show_parts(song.parts)
    length_ms = int(sum(p.duration for p in song.parts) * 1000)
    native, maps = native_output(config, song, length_ms)
    lamps = [Lamp(f, maps[f.name], song, config) for f in config.fixtures]
    played = play_in_qlcplus(version, config, song, tmp_path)
    # How long QLC+ took to start is unknown: the best fit counts.
    best = min((differences(lamps, native, played, length_ms, latency)
                for latency in range(0, 201, 20)), key=lambda r: len(r[0]))
    return best, played


def report(found):
    kinds = {}
    for ms, name, n, got, low, high in found:
        kinds.setdefault((name, n), []).append((ms, got, low, high))
    return "\n".join(f"{name} channel {n}: {len(v)} x, e.g. (ms, QLC+, app "
                     f"low, app high) {v[:3]}"
                     for (name, n), v in list(kinds.items())[:25])


@VERSIONS
@pytest.mark.parametrize("name", SHOWS)
def test_a_demo_show_plays_the_same(qapp, tmp_path, name, version):
    config = Configuration.load(
        os.path.join(sandbox.REPO_ROOT, "demos", "shows", name + ".lms"))
    song = next(iter(config.songs.values()))
    (found, checked), _ = compare(version, config, song, tmp_path)
    assert len(found) <= checked * 0.002, (
        f"{len(found)} of {checked}\n{report(found)}")


def _block(start, end, **sublanes):
    return LightBlock(start, end, "bars.static", **sublanes)


@VERSIONS
def test_long_strobes_and_loops_play_to_the_end(qapp, tmp_path, version):
    """45 s of strobe exported as steady light up to v1.5.5; blocks this
    long are one repeat that QLC+ loops."""
    config = Configuration.load(
        os.path.join(sandbox.REPO_ROOT, "demos", "shows", "club_band.lms"))
    white = dict(red=255, green=255, blue=255)
    lanes = [LightLane(group, [group], light_blocks=[
        _block(0, 45, dimmer_blocks=[DimmerBlock(
            0, 45, effect_type="strobe", effect_speed="4")],
            colour_blocks=[ColourBlock(0, 45, **white)]),
        _block(46, 50, dimmer_blocks=[DimmerBlock(46, 50, intensity=100)],
               colour_blocks=[ColourBlock(46, 50, **white)]),
    ]) for group in ("Front PARs", "Back Wash", "Blinder")]
    lanes.append(LightLane("Movers", ["Movers"], light_blocks=[_block(
        0, 48, dimmer_blocks=[DimmerBlock(0, 48)],
        colour_blocks=[ColourBlock(0, 48, red=255)],
        movement_blocks=[MovementBlock(
            0, 48, effect_type="circle", pan_amplitude=30,
            tilt_amplitude=30)])]))
    song = Song("Loops", parts=[
        ShowPart("Part", "#F0562E", "4/4", 96.0, 20, "instant")],
        timeline_data=TimelineData(lanes=lanes))
    config.songs, config.setlist = {song.name: song}, Setlist()
    (found, checked), played = compare(version, config, song, tmp_path)
    assert len(found) <= checked * 0.002, (
        f"{len(found)} of {checked}\n{report(found)}")

    dimmer = [(at, frame[0]) for at, _, frame in played if 1000 < at < 44500]
    flashes = [at for (_, before), (at, now) in zip(dimmer, dimmer[1:])
               if now and not before]
    gaps = [b - a for a, b in zip(flashes, flashes[1:])]
    assert sum(gaps) / len(gaps) == pytest.approx(125, abs=0.5)
    assert 90 < min(gaps) and max(gaps) < 160


@VERSIONS
def test_dimmer_effects_over_a_surface_play_the_same(qapp, tmp_path, version):
    """Columns, rows and rings over three trusses, and over the pixels of
    the blinders and bars (docs/matrix-plan.md)."""
    config = Configuration.load(os.path.join(
        sandbox.REPO_ROOT, "demos", "shows", "festival_mainstage.lms"))

    def lane(name, groups, *looks):
        return LightLane(name, groups, light_blocks=[_block(
            at, at + 4,
            dimmer_blocks=[DimmerBlock(at, at + 4, effect_type=effect,
                                       spread=spread, **more)],
            colour_blocks=[ColourBlock(at, at + 4, red=255, blue=120)])
            for at, (effect, spread, more) in zip(range(0, 16, 4), looks)])

    song = Song("Surface", parts=[
        ShowPart("Part", "#F0562E", "4/4", 120.0, 8, "instant")],
        timeline_data=TimelineData(lanes=[
            lane("Trusses", ["Back Beam Truss", "Mid Spot Truss",
                             "Front Wash Truss"],
                 ("wave", "column", {}),
                 ("ping_pong", "row", {}),
                 ("chase", "centre", {"spread_blocks": 2}),
                 ("wave", "diagonal", {"spread_mirror": True})),
            lane("Pixels", ["Blinders", "Front Pixel Bars", "Matrix Panels"],
                 ("chase", "column", {"spread_blocks": 4}),
                 ("fill", "column", {}),
                 ("waterfall", "row", {}),
                 ("sparkle", "column", {})),
        ]))
    config.songs, config.setlist = {song.name: song}, Setlist()
    (found, checked), played = compare(version, config, song, tmp_path)
    assert len(found) <= checked * 0.002, (
        f"{len(found)} of {checked}\n{report(found)}")
    assert len({frame for _, _, frame in played}) > 100


@VERSIONS
def test_movement_over_a_surface_plays_the_same(qapp, tmp_path, version):
    """Columns, rows and rings of moving heads over three trusses, with a
    crossfade from one direction to another (docs/matrix-plan.md, stage 5)."""
    config = Configuration.load(os.path.join(
        sandbox.REPO_ROOT, "demos", "shows", "festival_mainstage.lms"))

    def moves(start, end, shape, spread, degrees, **more):
        return MovementBlock(start, end, effect_type=shape, spread=spread,
                             pan_amplitude=25, tilt_amplitude=25,
                             phase_offset_enabled=True,
                             phase_offset_degrees=degrees, **more)

    def part(start, end, *movement):
        return _block(start, end, dimmer_blocks=[DimmerBlock(start, end)],
                      colour_blocks=[ColourBlock(start, end, red=255)],
                      movement_blocks=list(movement))

    song = Song("Movement", parts=[
        ShowPart("Part", "#F0562E", "4/4", 120.0, 10, "instant")],
        timeline_data=TimelineData(lanes=[LightLane(
            "Trusses", ["Back Beam Truss", "Mid Spot Truss",
                        "Front Wash Truss"], light_blocks=[
                part(0, 4, moves(0, 4, "circle", "column", 30)),
                part(4, 8, moves(4, 8, "figure_8", "row", 90)),
                part(8, 12, moves(8, 12, "circle", "centre", 45,
                                  spread_blocks=2)),
                part(12, 19, moves(12, 17, "circle", "column", 60,
                                   spread_mirror=True),
                     moves(15, 19, "circle", "diagonal", 20,
                           crossfade=True)),
            ])]))
    config.songs, config.setlist = {song.name: song}, Setlist()
    (found, checked), played = compare(version, config, song, tmp_path)
    assert len(found) <= checked * 0.002, (
        f"{len(found)} of {checked}\n{report(found)}")
    assert len({frame for _, _, frame in played}) > 200


@VERSIONS
def test_looks_over_a_surface_play_the_same(qapp, tmp_path, version):
    """A moving bar, a random look and a hue over three trusses and over
    pixels, with a fade in and a crossfade (docs/matrix-plan.md, stage 4)."""
    config = Configuration.load(os.path.join(
        sandbox.REPO_ROOT, "demos", "shows", "festival_mainstage.lms"))
    blue = [0.0, 60.0, 255.0]

    def lane(name, groups, *looks):
        lane = LightLane(name, groups, light_blocks=[_block(
            at, at + 4, dimmer_blocks=[DimmerBlock(
                at, at + 4, effect_type=dimmer, intensity=220)],
            colour_blocks=[ColourBlock(at, at + 4, red=255, green=60,
                                       look=look, second_color=second)])
            for at, (look, second, dimmer) in zip(range(0, 12, 4), looks)])
        # One look into the next, with fades at both ends.
        lane.light_blocks.append(_block(
            12.5, 20, dimmer_blocks=[DimmerBlock(12.5, 20)], colour_blocks=[
                ColourBlock(12.5, 17, red=255, green=60, look="wave",
                            second_color=blue, ramp_in=1.5),
                ColourBlock(15, 20, look="rainbow", crossfade=True,
                            ramp_out=1.5)]))
        return lane

    song = Song("Looks", parts=[
        ShowPart("Part", "#F0562E", "4/4", 120.0, 11, "instant")],
        timeline_data=TimelineData(lanes=[
            lane("Trusses", ["Back Beam Truss", "Mid Spot Truss",
                             "Front Wash Truss"],
                 ("roll", blue, "static"), ("sparkle", None, "static"),
                 ("rainbow", None, "wave")),
            lane("Pixels", ["Blinders", "Front Pixel Bars", "Matrix Panels"],
                 ("roll", None, "wave"), ("rain", blue, "static"),
                 ("rainbow", None, "static")),
        ]))
    config.songs, config.setlist = {song.name: song}, Setlist()
    (found, checked), played = compare(version, config, song, tmp_path)
    assert len(found) <= checked * 0.002, (
        f"{len(found)} of {checked}\n{report(found)}")
    assert len({frame for _, _, frame in played}) > 200


@VERSIONS
def test_texts_and_pictures_play_the_same(qapp, tmp_path, version):
    """A running text and a drifting picture over two trusses and over pixels,
    as loops, with a fade in and a crossfade (docs/matrix-plan.md, stage 6)."""
    from PIL import Image
    from effects.content import read_picture
    config = Configuration.load(os.path.join(
        sandbox.REPO_ROOT, "demos", "shows", "festival_mainstage.lms"))
    x, y = np.meshgrid(np.linspace(0, 255, 60), np.linspace(0, 255, 40))
    path = str(tmp_path / "picture.png")
    Image.fromarray(np.stack([x, 255 - x, y], axis=-1).astype(np.uint8),
                    "RGB").save(path)
    picture = dict(look="picture", look_picture=read_picture(path),
                   look_drift=True)
    text = dict(look="text", look_text="HEY", red=255, green=60)

    def lane(name, groups):
        def block(start, end, *colours):
            return _block(start, end, dimmer_blocks=[
                DimmerBlock(start, end, intensity=220)],
                colour_blocks=list(colours))
        return LightLane(name, groups, light_blocks=[
            block(0, 6, ColourBlock(0, 6, second_color=[0.0, 60.0, 255.0],
                                    **text)),
            block(6, 10, ColourBlock(6, 10, effect_speed="4", **picture)),
            block(10.5, 18,
                  ColourBlock(10.5, 15, ramp_in=1.5, **text),
                  ColourBlock(13, 18, crossfade=True, ramp_out=1.5,
                              **picture)),
        ])

    song = Song("Content", parts=[
        ShowPart("Part", "#F0562E", "4/4", 120.0, 10, "instant")],
        timeline_data=TimelineData(lanes=[
            lane("Trusses", ["Back Beam Truss", "Mid Spot Truss"]),
            lane("Pixels", ["Front Pixel Bars", "Matrix Panels"])]))
    config.songs, config.setlist = {song.name: song}, Setlist()
    (found, checked), played = compare(version, config, song, tmp_path)
    assert len(found) <= checked * 0.002, (
        f"{len(found)} of {checked}\n{report(found)}")
    assert len({frame for _, _, frame in played}) > 100
