"""Trial A (utils/artnet/group_table, docs/trials/a.md): the light of the
table has to be the light of today, also for shows nobody wrote by hand."""

import random

import numpy as np
import pytest

from config.models import (
    ColourBlock, DimmerBlock, LightBlock, LightLane, MovementBlock, ShowPart,
    Song, SpecialBlock, Spot, TimelineData)
from demos.generate_large_rig import SONG, build_large_rig
from effects.dimmer_effects import DIMMER_REGISTRY
from effects.looks import LOOK_REGISTRY
from effects.movement_effects import MOVEMENT_REGISTRY
from effects.spread import SPREADS
from scripts import frame_referee as referee
from utils.artnet.group_table.engine import TableEngine

SPEEDS = ("1/4", "1/2", "1", "2", "4")


def random_block(draw: random.Random, start: float, end: float) -> LightBlock:
    """One envelope with whatever fits into it."""
    envelope = LightBlock(start_time=start, end_time=end, effect_name="")

    def when(fades=True):
        a = draw.uniform(start, (start + end) / 2)
        found = {"start_time": a, "end_time": draw.uniform(a + 0.05, end)}
        if fades and draw.random() < 0.5:
            found.update(ramp_in=draw.uniform(0, 1.5),
                         ramp_out=draw.uniform(0, 1.5),
                         crossfade=draw.random() < 0.5)
        return found
    for _ in range(draw.randint(0, 3)):
        envelope.dimmer_blocks.append(DimmerBlock(
            **when(), intensity=draw.uniform(0, 255),
            effect_type=draw.choice([*DIMMER_REGISTRY, "unknown"]),
            effect_speed=draw.choice(SPEEDS),
            direction=draw.choice(("down", "up", "in", "out")),
            chase_scope=draw.choice(("fixture", "global")),
            phase_offset_per_fixture=draw.random() < 0.5,
            build_fraction=draw.uniform(0.2, 0.9),
            spread=draw.choice(SPREADS), spread_mirror=draw.random() < 0.5,
            spread_blocks=draw.randint(1, 3)))
    for _ in range(draw.randint(0, 3)):
        envelope.colour_blocks.append(ColourBlock(
            **when(), color_mode=draw.choice(("RGB", "RGB", "Wheel")),
            color_wheel_position=draw.randint(0, 255),
            **{name: draw.choice((0.0, draw.uniform(0, 255))) for name in (
                "red", "green", "blue", "white", "amber", "cyan", "magenta",
                "yellow", "uv", "lime")}))
    for _ in range(draw.randint(0, 2)):
        aim = draw.choice((
            {}, {"target_plane_name": draw.choice(("Floor", "Back", "Moon"))},
            {"target_point": [draw.uniform(-9, 9), draw.uniform(-9, 9), 1.0]},
            {"target_spot_name": "Mark"},
            {"target_spot_name": "Gone", "target_point": [1.0, 2.0, 0.0]}))
        envelope.movement_blocks.append(MovementBlock(
            **when(False), pan=draw.uniform(0, 255), tilt=draw.uniform(0, 255),
            effect_type=draw.choice([*MOVEMENT_REGISTRY, "unknown"]),
            effect_speed=draw.choice(SPEEDS),
            pan_amplitude=draw.uniform(0, 127),
            tilt_amplitude=draw.uniform(0, 127),
            pan_min=draw.choice((0.0, 60.0)), tilt_max=draw.choice((255., 180.)),
            lissajous_ratio=draw.choice(("1:2", "3:4", "x")),
            phase_offset_enabled=draw.random() < 0.5,
            phase_offset_degrees=draw.uniform(0, 180), **aim))
    for _ in range(draw.randint(0, 1)):
        envelope.special_blocks.append(SpecialBlock(
            **when(False), gobo_index=draw.randint(0, 12),
            focus=draw.uniform(0, 255), zoom=draw.uniform(0, 255),
            prism_enabled=draw.random() < 0.5))
    return envelope


def random_show(seed: int):
    draw = random.Random(seed)
    config = build_large_rig(3)
    config.spots["Mark"] = Spot("Mark", 1.0, -3.0, 0.5)
    names = list(config.groups)
    for name in draw.sample(names, 2):      # lamps in a second group
        for fixture in config.groups[name].fixtures[::2]:
            other = draw.choice([n for n in names if n not in fixture.groups])
            fixture.groups.append(other)
            config.groups[other].fixtures.append(fixture)
    for fixture in config.fixtures:
        if fixture.type == "MH" and draw.random() < 0.3:
            fixture.invert_pan = True
            fixture.invert_tilt = draw.random() < 0.5
    lanes = []
    for number in range(9):
        targets = draw.sample(names, draw.randint(1, 3))
        if draw.random() < 0.3:
            targets[0] += ":1"
        edges = sorted(draw.uniform(0, 12) for _ in range(6))
        lanes.append(LightLane(
            name=f"L{number}", fixture_targets=targets,
            muted=draw.random() < 0.1,
            light_blocks=[random_block(draw, a, b) for a, b in zip(
                edges, edges[2:]) if b - a > 0.3]))
    config.songs[SONG] = Song(name=SONG, parts=[
        ShowPart("A", "#4477cc", "4/4", 97.0, 2, "instant"),
        ShowPart("B", "#4477cc", "3/4", 140.0, 2, "gradual"),
        ShowPart("C", "#4477cc", "4/4", 120.0, 8, "instant")],
        timeline_data=TimelineData(lanes=lanes))
    return config


def random_touch(draw: random.Random, config) -> dict:
    from riffs.riff_library import RiffLibrary
    riffs = [r for r in RiffLibrary().riffs if r.startswith("intensity/")]

    def some(values):
        return {g: draw.choice(values) for g in config.groups
                if draw.random() < 0.4}
    return {
        "colours": some(("white", "red_cyan", "blue", "mag_amber")),
        "looks": some(list(LOOK_REGISTRY)), "intensities": some(sorted(riffs)),
        "shapes": some([s for s in MOVEMENT_REGISTRY if s != "static"]),
        "colour_fx": some(("rainbow",)) if draw.random() < 0.5 else {},
        "positions": some(("preset:centre", "preset:fanout", "mark:Mark")),
        "flash": set(some((1,))) if draw.random() < 0.5 else set(),
        "blackout": draw.random() < 0.2, "dbo": draw.random() < 0.05,
        "grandmaster": draw.choice((100, 100, 71)),
        "strobe_on": draw.random() < 0.3,
        "strobe_rate": draw.randint(0, 100),
        "shape_stagger": draw.choice((0, 40, 100)),
        "bpm": draw.choice((120.0, 95.0)),
        "submasters": {g: draw.randint(0, 100) for g in config.groups}}


def differences(seed: int, live: bool) -> str:
    """What is wrong first with the light of a random show, "" if nothing."""
    draw = random.Random(1000 + seed)
    config = random_show(seed)
    positions = [None if live and n % 90 > 75 else (n / 9.0) % 13
                 for n in range(120)]
    touches = {n: random_touch(draw, config)
               for n in range(0, 120, 24)} if live else {}
    case = referee.Case(None, positions, live={
        n: lambda _config, t=t: t for n, t in touches.items()})
    today = referee.Today(config, SONG)
    table = TableEngine(config, SONG)
    assert table.fallback_reason is None
    try:
        expected = referee.play(today, case, config)
        found = referee.play(table, case, config)
        expected.update(pairs=np.array(today.fine_pairs()), positions=np.array(
            [np.nan if p is None else p for p in positions]))
        assert table.fine_pairs() == today.fine_pairs()
    finally:
        today.close()
        table.close()
    return referee.compare(expected, found, 1).get("first", "")


@pytest.mark.parametrize("seed", range(3))
def test_a_random_song(seed):
    assert differences(seed, live=False) == ""


@pytest.mark.parametrize("seed", range(3))
def test_a_random_song_with_the_live_tab(seed):
    assert differences(seed, live=True) == ""
