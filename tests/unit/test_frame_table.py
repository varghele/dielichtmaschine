"""Trial B (docs/trials/b.md): made up shows with everything in them, once
through today's output and once through the prepared table."""
import random

import numpy as np
import pytest

from config.models import (
    ColourBlock, DimmerBlock, LightBlock, LightLane, MovementBlock, ShowPart,
    Song, SpecialBlock, Spot, TimelineData)
from demos.generate_large_rig import build_large_rig, build_large_show
from effects.dimmer_effects import DIMMER_REGISTRY
from effects.looks import LOOK_REGISTRY
from effects.movement_effects import MOVEMENT_REGISTRY
from effects.spread import SPREADS
from scripts.frame_referee import Case, SONG, Today, compare, play
from utils.frame_table.engine import PreparedEngine

SWATCHES = ("white", "red", "red_cyan", "mag_amber", "blue")


def random_show(seed: int):
    """Blocks that overlap, fade, crossfade and lie inside each other, on
    lanes over several groups, with a tempo that changes."""
    draw = random.Random(seed)
    config = build_large_rig(3)
    config.spots["Mark"] = Spot("Mark", 1.0, -2.0, 1.0)
    groups = list(config.groups)
    some = draw.choice
    for fixture in draw.sample(config.fixtures, 12):
        fixture.invert_pan, fixture.invert_tilt = some((0, 1)), some((0, 1))

    def fades():
        return {"ramp_in": some((0, 0, 0.4, 3.0)), "ramp_out": some(
            (0, 0, 0.6)), "crossfade": draw.random() < 0.4}

    def times():
        start = round(draw.uniform(0, 7), 2)
        return {"start_time": start,
                "end_time": start + some((0.5, 1.5, 3.0))}

    def dimmer():
        return DimmerBlock(
            **times(), **fades(), intensity=some((255.0, 130.5)),
            effect_type=some([*DIMMER_REGISTRY, "unknown"]),
            effect_speed=some(("1", "2", "1/2", "4")),
            direction=some(("up", "down", "in", "out")),
            chase_scope=some(("fixture", "global")),
            phase_offset_per_fixture=some((True, False)),
            build_fraction=some((0.7, 0.3)), spread=some(SPREADS),
            spread_mirror=some((True, False)), spread_blocks=some((1, 2)))

    def colour():
        return ColourBlock(
            **times(), **fades(), color_mode=some(("RGB", "RGB", "Wheel")),
            color_wheel_position=draw.randrange(256), **{
                name: some((0.0, 0.0, 77.7, 255.0)) for name in (
                    "red", "green", "blue", "white", "amber", "cyan",
                    "magenta", "yellow", "uv", "lime")})

    def movement():
        return MovementBlock(
            **times(), effect_type=some([*MOVEMENT_REGISTRY]),
            effect_speed=some(("1", "4", "1/2")), pan=draw.uniform(0, 255),
            tilt=draw.uniform(0, 255), pan_min=some((0.0, 60.0)),
            tilt_max=some((255.0, 180.0)), pan_amplitude=some((20.0, 90.0)),
            lissajous_ratio=some(("1:2", "3:4", "bad")),
            phase_offset_enabled=some((True, False)),
            phase_offset_degrees=some((15.0, 90.0)),
            target_spot_name=some((None, None, "Mark", "Gone")),
            target_plane_name=some((None, None, "Floor", "Front")),
            target_point=some((None, [1.0, -4.0, 1.0])))

    def special():
        return SpecialBlock(
            **times(), gobo_index=draw.randrange(12), focus=some((3.7, 90.0)),
            zoom=draw.uniform(0, 255), prism_enabled=some((True, False)))
    lanes = []
    for number in range(10):
        targets = draw.sample(groups, some((1, 1, 2, 4)))
        if number == 3:
            targets.append(f"{groups[0]}:1")
        envelopes = []
        for _ in range(some((1, 2))):
            block = LightBlock(start_time=0, end_time=10, effect_name="")
            for blocks, make in ((block.dimmer_blocks, dimmer),
                                 (block.colour_blocks, colour),
                                 (block.movement_blocks, movement),
                                 (block.special_blocks, special)):
                blocks.extend(make() for _ in range(draw.randrange(4)))
            envelopes.append(block)
        lanes.append(LightLane(f"L{number}", targets, muted=number == 7,
                               light_blocks=envelopes))
    config.songs[SONG] = Song(name=SONG, parts=[
        ShowPart("A", "#4477cc", "4/4", 120.0, 2, "instant"),
        ShowPart("B", "#4477cc", "3/4", some((90.0, 133.0)), 3, some(
            ("gradual", "instant"))),
        ShowPart("C", "#4477cc", "4/4", 128.0, 8, "instant")],
        timeline_data=TimelineData(lanes=lanes))
    return config, draw


def random_live(draw, config):
    """A few touches on the Live tab, as the referee's cases have them."""
    from riffs.riff_library import RiffLibrary
    riffs = sorted(r for r in RiffLibrary().riffs
                   if r.startswith("intensity/"))
    groups = list(config.groups)

    def some_groups(choices):
        return {g: draw.choice(choices) for g in groups if draw.random() < .5}

    def touch():
        state = {
            "colours": some_groups(SWATCHES), "looks": some_groups(
                [*LOOK_REGISTRY]), "intensities": some_groups(riffs),
            "shapes": some_groups([s for s in MOVEMENT_REGISTRY]),
            "positions": some_groups(("preset:centre", "preset:cross",
                                      "mark:Mark", "mark:Gone")),
            "colour_fx": {g: "rainbow" for g in groups
                          if draw.random() < .2},
            "flash": {g for g in groups if draw.random() < .2},
            "submasters": {g: draw.randrange(101) for g in groups},
            "strobe_on": draw.random() < .3, "blackout": draw.random() < .2,
            "strobe_rate": draw.randrange(101),
            "grandmaster": draw.choice((100, 100, 63)),
            "shape_stagger": draw.choice((0, 40)),
            "dbo": draw.random() < .05}
        names = draw.sample(sorted(state), draw.randrange(3, len(state)))
        return {name: state[name] for name in names}
    return {frame: (lambda now: lambda _config: now)(touch())
            for frame in (0, 40, 70, 110, 140)}


def difference(config, case, tolerance=1):
    frames = []
    for make in (Today, PreparedEngine):
        engine = make(config, SONG)
        try:
            frames.append(play(engine, case, config))
            pairs = np.array(engine.fine_pairs()).reshape(-1, 3)
        finally:
            engine.close()
    assert engine.fallback_reason is None
    expected = {**frames[0], "pairs": pairs, "positions": np.array(
        [np.nan if p is None else p for p in case.positions])}
    verdict = compare(expected, frames[1], tolerance)
    return None if verdict["correct"] else verdict["first"]


@pytest.mark.parametrize("seed", range(4))
def test_a_made_up_song_is_the_same_light(qapp, seed):
    config, _ = random_show(seed)
    positions = [n / 17 for n in range(170)]
    assert difference(config, Case(None, positions)) is None


@pytest.mark.parametrize("seed", range(4))
def test_the_live_tab_on_top_is_the_same_light(qapp, seed):
    config, draw = random_show(seed)
    positions = [None if n % 90 > 70 else n / 17 for n in range(170)]
    case = Case(None, positions, live=random_live(draw, config))
    assert difference(config, case) is None


def test_an_edit_is_taken_over_as_if_it_had_always_been_there(qapp):
    config = build_large_show(3, bars=16)
    engine = PreparedEngine(config, SONG)
    engine.frame(9.0, 1000.0)
    lane = config.songs[SONG].timeline_data.lanes[0]
    envelope = lane.light_blocks[1]
    envelope.dimmer_blocks[0].effect_type = "strobe"
    envelope.movement_blocks[0].target_point = [3.0, -2.0, 1.0]
    envelope.movement_blocks[0].start_time = 8.5
    del envelope.colour_blocks[1]
    before = engine.frame(9.1, 1000.1)
    engine.lane_changed(lane)
    after = engine.frame(9.1, 1000.1)
    assert after != before
    assert after == PreparedEngine(config, SONG).frame(9.1, 1000.1)


def test_only_the_changed_block_is_worked_out_again(qapp):
    config = build_large_show(3, bars=16)
    engine = PreparedEngine(config, SONG)
    pieces = dict(engine.lanes._pieces)
    lane = config.songs[SONG].timeline_data.lanes[0]
    lane.light_blocks[1].dimmer_blocks[0].intensity = 10.0
    engine.lane_changed(lane)
    new = [key for key, (_, piece) in engine.lanes._pieces.items()
           if pieces[key][1] is not piece]
    assert len(new) == 1 and len(engine.lanes._pieces) == len(pieces)


def small_show(lanes, bpm=120.0, config=None):
    """One universe; ``lanes``: [(targets, a block with its sublanes)]."""
    config = config or build_large_rig(1)
    config.songs[SONG] = Song(name=SONG, parts=[
        ShowPart("A", "#4477cc", "4/4", bpm, 16, "instant")],
        timeline_data=TimelineData(lanes=[
            LightLane(f"L{n}", targets, light_blocks=[block])
            for n, (targets, block) in enumerate(lanes)]))
    return config


def bright(engine, config, names, at):
    """The sum of all channels of each group."""
    _, viewer = engine.frame(at, 1000.0 + at)
    first = min(viewer)
    return [sum(viewer[first + f.universe - 1][f.address - 1]
                for f in config.groups[name].fixtures) for name in names]


@pytest.mark.parametrize("take_over", ("take_lanes", "lane_changed", "muted"))
def test_new_targets_light_the_new_lamps_and_leave_the_old(qapp, take_over):
    config = small_show([])
    old, new = list(config.groups)[1:3]
    small_show([([old], LightBlock(
        start_time=0, end_time=9, effect_name="",
        dimmer_blocks=[DimmerBlock(0.0, 9.0)],
        colour_blocks=[ColourBlock(0.0, 9.0, red=255.0)],
        movement_blocks=[MovementBlock(0.0, 9.0)]))], config=config)
    engine, today = PreparedEngine(config, SONG), Today(config, SONG)
    before = engine.frame(1.0, 1001.0)
    assert before == today.frame(1.0, 1001.0)
    lane = config.songs[SONG].timeline_data.lanes[0]
    lane.fixture_targets = [new]
    if take_over == "muted":
        lane.muted = True
    if take_over == "take_lanes":
        engine.take_lanes()
    else:
        engine.lane_changed(lane)
    after = engine.frame(1.1, 1001.1)
    assert after != before
    assert after == today.frame(1.1, 1001.1)
    assert after == PreparedEngine(config, SONG).frame(1.1, 1001.1)
    today.close()


@pytest.mark.parametrize("seed", range(4))
def test_new_targets_in_a_made_up_song(qapp, seed):
    config, draw = random_show(seed)
    engine = PreparedEngine(config, SONG)
    lanes = config.songs[SONG].timeline_data.lanes
    for number in range(12):
        at = number * 0.7
        engine.frame(at, 1000.0 + at)
        lane = draw.choice(lanes)
        lane.fixture_targets = draw.sample(list(config.groups), 2)
        engine.lane_changed(lane)
        fresh = PreparedEngine(config, SONG, prepare=False)
        # Colours may follow the frame before, so both play two.
        for later in (0.02, 0.04):
            got = engine.frame(at + later, 1000.0 + at + later)
            expected = fresh.frame(at + later, 1000.0 + at + later)
        assert got == expected


@pytest.mark.parametrize("bpm", (100.0, 128.0, 140.0))
def test_a_jump_to_the_middle_of_a_fade_and_on_from_there(qapp, bpm):
    """Half of a fade can round to just under 0.5. That state must not stay
    for the frames after it (gobo and wheel switch there)."""
    beat = 60 / bpm
    for start in (1, 2, 4):
        for ramp in (1, 2, 4):
            for name in ("ramp_in", "ramp_out"):
                config = small_show([], bpm)
                first = ColourBlock(0.0, 40 * beat, color_mode="Wheel",
                                    color_wheel_position=200)
                second = ColourBlock(
                    start * beat, (start + 9) * beat, color_mode="Wheel",
                    color_wheel_position=90, **{name: ramp * beat})
                small_show([([group], LightBlock(
                    start_time=0, end_time=60, effect_name="",
                    dimmer_blocks=[DimmerBlock(0.0, 40 * beat)],
                    colour_blocks=[first, second])) for group in
                    config.groups], bpm, config)
                middle = (start + ramp / 2 if name == "ramp_in"
                          else start + 9 - ramp / 2) * beat
                case = Case(None, [0.3 * beat] + [
                    middle + n / 44 for n in range(8)])
                assert difference(config, case) is None, (start, ramp, name)


@pytest.mark.parametrize("effect", sorted(DIMMER_REGISTRY))
@pytest.mark.parametrize("beside", ("static", None))
def test_lamps_without_a_definition_stay_dark_and_the_rest_plays(
        qapp, effect, beside):
    """``beside``: what the other groups run, None for the same effect."""
    config = build_large_rig(1)
    *_, unknown = config.groups
    for fixture in config.groups[unknown].fixtures:
        fixture.model = "Not in the library"
    small_show([([name], LightBlock(
        start_time=0, end_time=9, effect_name="", dimmer_blocks=[DimmerBlock(
            0.0, 9.0, effect_type=effect if name == unknown
            else beside or effect)],
        colour_blocks=[ColourBlock(0.0, 9.0, red=255.0)],
        movement_blocks=[MovementBlock(0.0, 9.0, effect_type="circle")],
        special_blocks=[SpecialBlock(0.0, 9.0, gobo_index=3)]))
        for name in config.groups], config=config)
    everywhere = dict.fromkeys(config.groups, "circle")
    case = Case(None, [1.0, 1.1, 1.7, 2.3], live={
        2: lambda _config: {"shapes": everywhere, "looks": dict.fromkeys(
            config.groups, "wave")}})
    assert difference(config, case) is None


def test_two_heads_on_one_address_are_aimed_like_one(qapp):
    """Today's output runs the yoke conversion once for each of them, so
    the aim is wrong there. Before the conversion both are the same."""
    config = build_large_rig(1, "heads")
    name, group = next(iter(config.groups.items()))
    small_show([([name], LightBlock(
        start_time=0, end_time=9, effect_name="",
        movement_blocks=[MovementBlock(0.0, 9.0, effect_type="static",
                                       pan=127.5, tilt=100.0)]))],
               config=config)
    first, second = group.fixtures[:2]
    alone = PreparedEngine(config, SONG).frame(1.0, 1001.0)[0]
    second.universe, second.address = first.universe, first.address
    second.x, second.y, second.z = first.x, first.y, first.z
    engine, today = PreparedEngine(config, SONG), Today(config, SONG)
    node, viewer = engine.frame(1.0, 1001.0)
    assert viewer == today.frame(1.0, 1001.0)[1]
    today.close()
    lamp = engine.rig.lamps[engine.rig.lamp_of(first)]
    for offset in (*lamp.pan_channels, *lamp.tilt_channels):
        channel = lamp.base_address + offset
        assert node[min(node)][channel] == alone[min(alone)][channel]
