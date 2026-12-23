"""The light from the Rust library (utils/artnet/rust_core.py) must be the
light of today's code: the same project, positions and Live tab through both.
The library is built with ``cargo build --release`` in native/lightcore."""

import random
import socket
import struct
import time

import pytest

from config.models import (
    ColourBlock, DimmerBlock, LightBlock, LightLane, MovementBlock, ShowPart,
    Song, SpecialBlock, Spot, TimelineData,
)
from demos.generate_large_rig import SONG, build_large_rig, build_large_show
from effects.dimmer_effects import DIMMER_REGISTRY
from effects.looks import LOOK_REGISTRY
from effects.movement_effects import MOVEMENT_REGISTRY
from effects.spread import SPREADS
from scripts import frame_referee as referee
from utils.artnet import rust_core

pytestmark = pytest.mark.skipif(
    rust_core.library_path() is None, reason="native/lightcore is not built")


def differences(config, case, engines=(referee.Today, rust_core.RustEngine)):
    """None, or the first channel that is not the same to the last bit."""
    results = []
    for engine_class in engines:
        engine = engine_class(config, SONG)
        results.append(referee.play(engine, case, config))
        pairs = engine.fine_pairs()
        engine.close()
    reference = {**results[0], "pairs": pairs, "positions": [
        float("nan") if p is None else p for p in case.positions]}
    verdict = referee.compare(reference, results[1], 0)
    return None if verdict["correct"] else verdict["first"]


def test_every_effect_is_known_there():
    assert set(rust_core.DIMMERS) == set(DIMMER_REGISTRY)
    assert set(rust_core.MOVEMENTS) == set(MOVEMENT_REGISTRY)
    assert set(rust_core.LOOKS) == set(LOOK_REGISTRY)


def test_a_wrong_light_would_be_found():
    class Late(rust_core.RustEngine):
        def frame(self, position, now):
            return super().frame(position and position - 0.05, now)

    case = referee.Case(None, [4.0 + n / 11 for n in range(20)])
    assert differences(build_large_show(1, bars=8), case,
                       (referee.Today, Late))


# -- projects nobody thought of ------------------------------------------------

def _block(draw, kind, start, end):
    when = {"start_time": start, "end_time": end}
    speed = draw.choice(["1/4", "1/2", "1", "2", "4", "nonsense"])
    fades = {"ramp_in": draw.choice([0, 0, 0.4, 3.0]),
             "ramp_out": draw.choice([0, 0, 0.6]),
             "crossfade": draw.random() < 0.5}
    if kind == "dimmer":
        return DimmerBlock(
            **when, **fades, effect_type=draw.choice(
                [*DIMMER_REGISTRY, "unknown"]), effect_speed=speed,
            intensity=draw.uniform(0, 255),
            direction=draw.choice(["up", "down", "in", "out"]),
            chase_scope=draw.choice(["fixture", "global"]),
            phase_offset_per_fixture=draw.random() < 0.5,
            build_fraction=draw.uniform(0.1, 0.9),
            spread=draw.choice(SPREADS), spread_mirror=draw.random() < 0.5,
            spread_blocks=draw.randint(1, 3))
    if kind == "colour":
        return ColourBlock(
            **when, **fades, color_mode=draw.choice(["RGB", "Wheel"]),
            color_wheel_position=draw.randint(0, 255),
            **{c: draw.choice([0.0, draw.uniform(0, 255)]) for c in (
                "red", "green", "blue", "white", "amber", "cyan", "magenta",
                "yellow", "uv", "lime")})
    if kind == "special":
        return SpecialBlock(
            **when, gobo_index=draw.randint(0, 12),
            prism_enabled=draw.random() < 0.5, focus=draw.uniform(0, 255),
            zoom=draw.uniform(0, 255))
    return MovementBlock(
        **when, crossfade=fades["crossfade"], effect_type=draw.choice(
            [*MOVEMENT_REGISTRY, "unknown"]), effect_speed=speed,
        pan=draw.uniform(0, 255), tilt=draw.uniform(0, 255),
        pan_min=draw.uniform(0, 60), pan_max=draw.uniform(180, 255),
        pan_amplitude=draw.uniform(0, 127), tilt_amplitude=draw.uniform(0, 90),
        lissajous_ratio=draw.choice(["1:2", "3:4", "wrong"]),
        phase_offset_enabled=draw.random() < 0.7,
        phase_offset_degrees=draw.uniform(-180, 360),
        target_spot_name=draw.choice([None, None, "Drums", "Gone"]),
        target_plane_name=draw.choice([None, None, "Floor", "Gone"]),
        target_point=draw.choice([None, [draw.uniform(-9, 9), -5.0, 1.0]]))


def random_project(seed: int):
    draw = random.Random(seed)
    config = build_large_rig(3)
    config.spots["Drums"] = Spot("Drums", 1.0, 3.0, 1.2)
    for fixture in config.fixtures:
        fixture.invert_pan = draw.random() < 0.2
        fixture.invert_tilt = draw.random() < 0.2
        if draw.random() < 0.3:
            fixture.orientation_uses_group_default = False
            fixture.yaw, fixture.pitch, fixture.roll = (
                draw.uniform(-180, 180) for _ in range(3))
    draw.choice(config.fixtures).model = "nobody has this one"
    last = config.fixtures[-1]
    last.address = 508                  # hangs over the end of the universe
    config.fixtures[1].address = config.fixtures[0].address
    lanes, names = [], list(config.groups)
    for number in range(9):
        envelopes = []
        for _ in range(3):
            envelope = LightBlock(start_time=0, end_time=12, effect_name="")
            for kind in ("dimmer", "colour", "movement", "special"):
                for _ in range(draw.randint(0, 2)):
                    start = draw.uniform(0, 9)
                    getattr(envelope, f"{kind}_blocks").append(_block(
                        draw, kind, start, start + draw.uniform(0.2, 5)))
            envelopes.append(envelope)
        targets = draw.sample(names, draw.randint(1, 3))
        if draw.random() < 0.3:
            targets[0] += f":{draw.randint(0, 3)}"
        lanes.append(LightLane(
            name=f"L{number}", fixture_targets=targets, light_blocks=envelopes,
            muted=draw.random() < 0.15, lane_id=f"r{number}"))
    config.songs[SONG] = Song(name=SONG, parts=[
        ShowPart("A", "#4477cc", "4/4", 97.0, 2, "instant"),
        ShowPart("B", "#4477cc", "3/4", 160.0, 2, "gradual"),
        ShowPart("C", "#4477cc", "4/4", 120.0, 1, "instant")],
        timeline_data=TimelineData(lanes=lanes))
    return config, draw


def random_live(draw, config, riffs):
    """A few things at random on the Live tab, at random frames."""
    from gui.tabs.live_tab import COLOUR_SWATCHES
    groups = list(config.groups)

    def some(values):
        return {g: draw.choice(values) for g in groups if draw.random() < 0.4}

    def change(_config):
        everything = {
            "colours": some([s[0] for s in COLOUR_SWATCHES]),
            "looks": some(list(LOOK_REGISTRY)),
            "intensities": some([r for r in riffs if r != "custom/test"]),
            "shapes": some([s for s in MOVEMENT_REGISTRY if s != "static"]),
            "positions": some(["preset:centre", "preset:audience", "gone"]),
            "colour_fx": some(["rainbow"]),
            "flash": set(some([1])),
            "submasters": {g: draw.randint(0, 100) for g in groups},
            "grandmaster": draw.randint(0, 100),
            "blackout": draw.random() < 0.2, "dbo": draw.random() < 0.1,
            "strobe_on": draw.random() < 0.3,
            "strobe_rate": draw.randint(0, 100),
            "bpm": draw.uniform(60, 180),
            "shape_stagger": draw.choice([0, 40]),
            "running": [
                {"kind": kind, "key": key, "groups": groups[::2],
                 "paused": draw.random() < 0.5}
                for kind, key in (("intensity", "x"), ("shape", "x"),
                                  ("look", draw.choice(rust_core.LOOKS)))],
        }
        chosen = draw.sample(sorted(everything), draw.randint(2, 8))
        return {name: everything[name] for name in chosen}
    return change


class SamePlan:
    """The changes of one case, drawn once for both engines."""

    def __init__(self, change):
        self.change, self.found = change, None

    def __call__(self, config):
        if self.found is None:
            self.found = self.change(config)
        return self.found


@pytest.mark.parametrize("seed", range(12))
def test_random_projects(seed):
    from riffs.riff_library import RiffLibrary
    config, draw = random_project(seed)
    positions = [n / 9 for n in range(100)]
    for _ in range(3):
        at = draw.randrange(90)
        positions[at:at + 6] = [None] * 6
    live = {} if seed % 3 == 0 else {
        draw.randrange(100): SamePlan(
            random_live(draw, config, sorted(RiffLibrary().riffs)))
        for _ in range(8)}
    case = referee.Case(None, positions, live=live, step=1 / 9)
    assert differences(config, case) is None


# -- changes while it plays ------------------------------------------------------

def _frames(engine, start=0.0, count=25):
    return [engine.frame(start + n / 6, 1000.0 + n / 6) for n in range(count)]


def test_a_changed_block_and_a_muted_lane():
    config = build_large_show(1, bars=4)
    lanes = config.songs[SONG].timeline_data.lanes
    engine = rust_core.RustEngine(config, SONG)
    before = _frames(engine)
    lanes[1].light_blocks[0].dimmer_blocks[0].effect_type = "chase"
    lanes[1].light_blocks[0].movement_blocks[0].pan_amplitude = 90.0
    engine.change_lane(1)
    lanes[0].muted = True
    engine.change_audible()
    changed = _frames(engine)
    fresh = rust_core.RustEngine(config, SONG)
    assert changed == _frames(fresh)
    assert changed != before
    engine.close()
    fresh.close()


def test_a_changed_rig_goes_on_where_it_was():
    config = build_large_show(1, bars=4)
    live = {"colours": dict.fromkeys(config.groups, "red"),
            "intensities": dict.fromkeys(config.groups, "intensity/Pulse"),
            "shapes": dict.fromkeys(config.groups, "circle"),
            "looks": {list(config.groups)[0]: "wave"}}
    engines = [rust_core.RustEngine(config, SONG) for _ in range(2)]
    for engine in engines:
        engine.live(**live)
        _frames(engine)
    engines[0].change_rig()             # to the same rig
    assert engines[0].frame(None, 1004.3) == engines[1].frame(None, 1004.3)
    old = config.fixtures[0].address
    config.fixtures[-1].address, config.fixtures[0].address = \
        old, config.fixtures[-1].address
    engines[0].change_rig()
    assert engines[0].frame(1.0, 1004.4) != engines[1].frame(1.0, 1004.4)
    for engine in engines:
        engine.close()


# -- the output ------------------------------------------------------------------

def test_it_sends_by_itself():
    """Only to 127.x: the node and the 3D view on this computer."""
    config = build_large_show(2, bars=4)
    engine = rust_core.RustEngine(config, SONG)
    expected = engine.frame(1.0, 1000.0)
    sockets = []
    for ip in ("127.0.0.2", "127.0.0.1"):
        sockets.append(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        sockets[-1].bind((ip, sockets[0].getsockname()[1]
                          if len(sockets) > 1 else 0))
        sockets[-1].settimeout(5)
    engine.core.clock(1.0, runs=False)
    engine.core.start_output(44.0, sockets[0].getsockname()[1], "127.0.0.1",
                             ["127.0.0.2"] * 2)
    try:
        for receiver, frame in zip(sockets, expected):
            packets = {}
            while len(packets) < 2:
                data = receiver.recv(1024)
                universe, = struct.unpack("<H", data[14:16])
                assert data[:12] == b"Art-Net\0\x00\x50\x00\x0e"
                assert 1 <= data[12] <= 255 and len(data) == 530
                packets[universe] = data[18:]
            assert packets == frame
        time.sleep(0.5)
        assert 15 <= engine.core.counts()["frames"] <= 60
        assert engine.core.counts()["errors"] == 0
    finally:
        engine.core.stop_output()
        engine.close()
        for receiver in sockets:
            receiver.close()


def test_nonsense_is_an_error_not_a_crash():
    with pytest.raises(rust_core.CoreError):
        rust_core.Core([3, 1])
