"""analysis/ (docs/mcp-plan.md, stage 3): the sampler against the renderer
of the stills and videos, the measures against faults planted in a demo,
music, comparison of two versions and the cache."""

import copy
import glob
import json
import os
import subprocess
import sys
import wave
from dataclasses import replace

import numpy as np
import pytest

from analysis.cache import Cache, content_key
from analysis.compare import compare_light, light_text
from analysis.lamps import lamp_light
from analysis.measures import (Limits, _flashes, analyze, as_text,
                               colour_name)
from analysis.music import (against_music, against_text, analyze_music,
                            music_text)
from analysis.sampler import HZ, Sampler
from authoring.errors import AuthoringError
from authoring.song_time import SongClock
from config.models import (ColourBlock, Configuration, DimmerBlock,
                           LightBlock, LightLane, MovementBlock, ShowPart,
                           audible_lanes)
from utils.artnet.dmx_manager import channel_map_of
from utils.render.offline_renderer import OfflineRenderer

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
SHOWS = sorted(glob.glob(os.path.join(ROOT, "demos", "shows", "*.lms")))
#: The demos have a second without light of their own.
LIMITS = Limits(dark_gap_s=2.0)
PLANTED = {"dark_gap", "unused_group", "strobe", "repeated_part"}


def _load(name) -> Configuration:
    return Configuration.load(
        os.path.join(ROOT, "demos", "shows", f"{name}.lms"))


@pytest.fixture
def config():
    """PARs only, no strobe, every group lit, two different parts."""
    return _load("theatre_static")


def _lanes(config) -> list:
    return config.songs["Demo"].timeline_data.lanes


def _put(config, targets, start, end, name="Planted", **blocks):
    """A lane below all others, which wins over them."""
    envelope = LightBlock(start_time=start, end_time=end, effect_name="")
    for kind, given in blocks.items():
        setattr(envelope, f"{kind}_blocks", list(given))
    lane = LightLane(name=name, fixture_targets=list(targets),
                     light_blocks=[envelope])
    _lanes(config).append(lane)
    return lane


def _dimmer(start, end, effect="static", intensity=255.0, **more):
    return DimmerBlock(start_time=start, end_time=end, effect_type=effect,
                       intensity=intensity, **more)


def _codes(report) -> set:
    return {finding["code"] for finding in report["findings"]}


def _finding(report, code) -> dict:
    return next(f for f in report["findings"] if f["code"] == code)


# -- the sampler ---------------------------------------------------------

def _renderer(config, sampler) -> OfflineRenderer:
    renderer = OfflineRenderer(config, sampler.song,
                               sampler.manager.fixture_definitions)
    renderer._init_dmx(sampler.clock.structure)
    return renderer


@pytest.mark.parametrize("path", SHOWS, ids=os.path.basename)
def test_every_frame_is_the_one_of_the_offline_renderer(path):
    config = Configuration.load(path)
    # Aimed at a plane: only right with the stage planes set.
    for lane in _lanes(config)[::2]:
        for envelope in lane.light_blocks:
            for block in envelope.movement_blocks:
                block.target_plane_name = "Floor"
    sampler = Sampler(config, "Demo")
    light = sampler.sample()
    renderer = _renderer(config, sampler)
    assert light.first == 0
    assert light.count == int(sampler.clock.duration * HZ)
    assert any(frames.any() for frames in light.frames.values())
    for index in range(light.count):
        renderer._update_dmx_at_time(index / HZ, sampler.clock.structure)
        drawn = renderer._dmx_manager.dmx_state
        assert drawn.keys() == light.frames.keys()
        for universe, values in drawn.items():
            assert bytes(values) == light.frames[universe][index].tobytes(), \
                f"frame {index}, universe {universe}"


def test_a_part_and_a_group_are_a_cut_out_of_the_whole():
    config = _load("band_midsize")
    whole = Sampler(config, "Demo").sample()
    part = Sampler(config, "Demo", ["Spots"]).sample(10.01, 12.0)
    assert part.first == 441 and part.count == 528 - 441
    assert list(part.groups) == ["Spots"]
    for fixture in config.groups["Spots"].fixtures:
        width = max(part.maps[id(fixture)].pan_channels
                    + part.maps[id(fixture)].dimmer_channels) + 1
        cut = slice(fixture.address - 1, fixture.address - 1 + width)
        assert np.array_equal(part.frames[fixture.universe][:, cut],
                              whole.frames[fixture.universe][441:528, cut])


def test_the_sampler_says_what_is_wrong(config):
    with pytest.raises(AuthoringError, match="Did you mean: Front Wash"):
        Sampler(config, "Demo", ["Front Wush"])
    with pytest.raises(AuthoringError) as error:
        Sampler(config, "Demo").sample(12, 12)
    assert error.value.code == "empty_range"
    config.songs["Demo"].parts[0].bpm = 0
    with pytest.raises(AuthoringError) as error:
        Sampler(config, "Demo")
    assert error.value.code == "bad_tempo"
    config.songs["Demo"].parts = []
    with pytest.raises(AuthoringError) as error:
        analyze(config, "Demo")
    assert error.value.code == "no_parts"


def test_progress_can_cancel(config):
    class Stop(Exception):
        pass

    seen = []

    def progress(done, total):
        seen.append((done, total))
        if done >= 3 * HZ:
            raise Stop
    with pytest.raises(Stop):
        Sampler(config, "Demo").sample(progress=progress)
    assert seen[-1] == (3 * HZ, 1045)


def test_an_unknown_target_does_not_stop_it(config):
    _lanes(config)[0].fixture_targets.append("Nobody")
    assert Sampler(config, "Demo").sample(0, 1).count == HZ


# -- what a lamp shows ---------------------------------------------------

def _lamp(config, group, **channels):
    """A lamp of the group with these lists of its channel map set."""
    sampler = Sampler(config, "Demo")
    fixture = config.groups[group].fixtures[0]
    channel_map = channel_map_of(sampler.manager.fixture_maps, fixture)
    sampler.manager.clear_active_blocks()
    sampler.manager.update_dmx(0)
    values = np.frombuffer(bytes(
        sampler.manager.dmx_state[fixture.universe]), np.uint8).copy()
    for name, value in channels.items():
        for offset in getattr(channel_map, name):
            values[channel_map.base_address + offset] = value
    return lamp_light(fixture, channel_map, values[None])


def test_a_lamp_at_rest_is_dark_and_uses_nothing():
    """Its shutter is open and its head in the centre, so many channels
    are not 0."""
    lamp = _lamp(_load("band_midsize"), "Spots")
    assert lamp.rgb.max() == 0
    assert set(lamp.abilities) >= {"movement", "colour", "gobo"}
    assert not any(lamp.abilities.values())
    assert abs(lamp.pan[0]) < 2 and abs(lamp.tilt[0]) < 2


def test_a_bar_without_a_dimmer_is_as_bright_as_its_colours():
    config = _load("dj_edm")
    lamp = _lamp(config, "Pixel Bars", red_channels=128)
    channel_map = Sampler(config, "Demo").manager.fixture_maps[
        config.groups["Pixel Bars"].fixtures[0].name]
    assert not channel_map.dimmer_channels
    assert lamp.rgb.shape == (1, 10, 3)
    assert np.allclose(lamp.rgb, [128 / 255, 0, 0])


def test_a_colour_wheel_has_the_colour_of_the_definition():
    config = _load("club_band")
    assert np.allclose(_lamp(config, "Movers", dimmer_channels=255).rgb, 1)
    colours = {tuple(_lamp(config, "Movers", dimmer_channels=255,
                           color_wheel_channels=value).rgb[0, 0])
               for value in range(0, 140, 10)}
    assert len(colours) > 4


def test_dimmer_and_shutter_count():
    config = _load("club_band")
    assert _lamp(config, "Front PARs", red_channels=255).rgb.max() == 0
    assert _lamp(config, "Front PARs", dimmer_channels=255).rgb.max() == 0
    lit = _lamp(config, "Front PARs", dimmer_channels=51, red_channels=255)
    assert np.allclose(lit.rgb, [[[0.2, 0, 0]]])
    fixture = config.groups["Movers"].fixtures[0]
    shutter = Sampler(config, "Demo").manager.fixture_maps[
        fixture.name].shutter_open
    assert shutter
    closed = 255 if 0 in shutter.values() else 0
    assert _lamp(config, "Movers", dimmer_channels=255,
                 strobe_channels=closed).rgb.max() == 0


def test_flashes_are_counted_per_second_and_in_any_colour():
    frames = np.arange(2 * HZ)
    on = (frames * 10 // HZ % 2).astype(np.float32)     # 5 times a second
    white = np.repeat(on[:, None], 3, axis=1)
    red_blue = np.stack([on, 0 * on, 1 - on], axis=1)
    slow = np.repeat((frames / len(frames))[:, None], 3, axis=1)
    small = 0.5 + 0.1 * white
    flashes = _flashes(np.stack([white, red_blue, slow, small], axis=1))
    counted = flashes.sum(axis=0)
    assert counted[0] == 10 and counted[1] >= 10
    assert counted[2] <= 1 and counted[3] <= 1


@pytest.mark.parametrize("rgb, name", [
    ((1, 0, 0), "red"), ((0, 0, .2), "blue"), ((1, .5, 0), "orange"),
    ((.5, .5, .5), "white"), ((1, 0, 1), "magenta"), ((0, 1, 1), "cyan"),
    ((1, .5, .5), "pale red"), ((0, 0, 0), "red")])
def test_colours_have_names(rgb, name):
    if any(rgb):
        assert colour_name(rgb) == name
    else:
        colour_name(rgb)        # no lamp has it, but it must not fail


# -- faults planted in a demo --------------------------------------------

def test_the_unchanged_demo_has_none_of_the_planted_faults(config):
    report = analyze(config, "Demo", limits=LIMITS)
    assert not _codes(report) & PLANTED
    assert report["unused_groups"] == [] == report["dark_gaps"]
    assert [p["part"] for p in report["parts"]] == ["prechorus1", "chorus1"]
    verse, chorus = report["parts"]
    assert chorus["rig"]["brightness"] > 2 * verse["rig"]["brightness"]
    assert len(chorus["bar_brightness"]) == chorus["bars"] == 11


def test_a_dark_gap_is_found_where_it_is(config):
    clock = SongClock(config.songs["Demo"])
    start, end = (clock.seconds({"part": "chorus1", "bar": bar})
                  for bar in (4, 6))
    _put(config, config.groups, start, end,
         dimmer=[_dimmer(start, end, intensity=0.0)])
    report = analyze(config, "Demo", limits=LIMITS)
    assert _codes(report) & PLANTED == {"dark_gap"}
    gap, = report["dark_gaps"]
    assert gap["start_s"] == pytest.approx(start, abs=2 / HZ)
    assert gap["end_s"] == pytest.approx(end, abs=0.2)
    assert _finding(report, "dark_gap")["at"][0]["start"].startswith(
        "chorus1 4.1")


def test_an_unused_group_is_found(config):
    _lanes(config)[:] = [lane for lane in _lanes(config)
                         if lane.fixture_targets != ["Side Boom L"]]
    report = analyze(config, "Demo", limits=LIMITS)
    assert _codes(report) & PLANTED == {"unused_group"}
    assert report["unused_groups"] == ["Side Boom L"]


@pytest.mark.parametrize("targets, found", [
    (("Front Wash", "Back Cyc Wash"), True), (("Side Boom L",), False)])
def test_a_strobe_is_found_on_much_of_the_rig(config, targets, found):
    _put(config, targets, 14.0, 16.0, dimmer=[
        _dimmer(14.0, 16.0, "strobe", effect_speed="2")],
        colour=[ColourBlock(14.0, 16.0, red=255.0, green=255.0,
                            blue=255.0)])
    report = analyze(config, "Demo", limits=LIMITS)
    assert report["strobe"]["flashes_per_s"] > 3
    assert ("strobe" in _codes(report)) is found
    if found:
        assert set(report["strobe"]["groups"]) >= set(targets)
        place = _finding(report, "strobe")["at"][0]
        assert 12.9 <= place["start_s"] <= 15 and place["end_s"] <= 17.1
        # The limit is a parameter.
        tame = analyze(config, "Demo", limits=replace(
            LIMITS, flashes_per_s=50))
        assert "strobe" not in _codes(tame)


def test_a_small_group_that_flashes_is_named_with_its_rate(config):
    """The blinders of a rig are few lamps, and the ones that matter."""
    _lanes(config)[:] = [lane for lane in _lanes(config)
                         if lane.fixture_targets != ["Side Boom L"]]
    _put(config, ["Side Boom L"], 14.0, 16.0, dimmer=[
        _dimmer(14.0, 16.0, "strobe", effect_speed="2")],
        colour=[ColourBlock(14.0, 16.0, red=255.0)])
    report = analyze(config, "Demo", limits=LIMITS)
    finding = _finding(report, "strobe_small")
    rate = report["strobe"]["groups"]["Side Boom L"]["flashes_per_s"]
    assert rate > 3 and finding["text"].endswith(f": Side Boom L {rate}")
    assert 12.9 <= finding["at"][0]["start_s"] <= 14.6
    chorus = report["parts"][1]["groups"]
    assert chorus["Side Boom L"]["flashes_per_s"] == rate
    assert "flashes_per_s" not in chorus["Front Wash"]
    assert f"up to {rate} flashes a second" in as_text(report)


@pytest.mark.parametrize("show, group", [
    ("dj_edm", "Pixel Bars"), ("festival_mainstage", "Blinders")])
def test_pixels_that_flash_are_found_though_the_lamp_stays_level(
        show, group):
    config = _load(show)
    _lanes(config).clear()
    _put(config, [group], 2.0, 8.0,
         dimmer=[_dimmer(2.0, 8.0, "sparkle", effect_speed="4")],
         colour=[ColourBlock(2.0, 8.0, red=255.0, green=255.0, blue=255.0,
                             white=255.0)])
    report = analyze(config, "Demo", 0.0, 10.0, [group])
    assert report["strobe"]["flashes_per_s"] >= 5
    assert report["strobe"]["share"] >= 0.3
    assert _finding(report, "strobe")["at"][0]["start_s"] < 3


def _repeat_the_chorus(config, colour=None):
    """The last part once more, its blocks moved along."""
    song = config.songs["Demo"]
    start, end = SongClock(song).bounds("chorus1")
    song.parts.append(replace(song.parts[-1], name="chorus2"))
    for lane in _lanes(config):
        for envelope in list(lane.light_blocks):
            if envelope.start_time < start - 1e-3:
                continue
            again = copy.deepcopy(envelope)
            for block in [again, *again.dimmer_blocks, *again.colour_blocks,
                          *again.movement_blocks, *again.special_blocks]:
                block.start_time += end - start
                block.end_time += end - start
            for block in again.colour_blocks if colour else ():
                block.red, block.green, block.blue = colour
            lane.light_blocks.append(again)


def test_a_repeated_part_is_found(config):
    _repeat_the_chorus(config)
    report = analyze(config, "Demo", limits=LIMITS)
    assert _codes(report) & PLANTED == {"repeated_part"}
    assert _finding(report, "repeated_part")["text"] \
        == "chorus2 has the same light as chorus1"
    assert report["similar_parts"][-1]["same_light"] > 0.95


def test_the_same_rhythm_in_another_colour_is_no_repeat(config):
    _repeat_the_chorus(config, colour=(0.0, 0.0, 255.0))
    report = analyze(config, "Demo", limits=LIMITS)
    assert "repeated_part" not in _codes(report)
    last = report["parts"][-1]
    assert last["new_colours"] == ["blue"] and last["gone_colours"]


def test_a_head_that_jumps_while_lit_is_late():
    config = _load("club_band")
    config.songs["Demo"].timeline_data.lanes.clear()

    def report(light_until):
        _lanes(config).clear()
        moves = [MovementBlock(0.0, 5.0, pan=20.0, tilt=100.0),
                 MovementBlock(5.0, 10.0, pan=220.0, tilt=100.0)]
        _put(config, ["Movers"], 0.0, 10.0, movement=moves, dimmer=[
            _dimmer(0.0, light_until), _dimmer(8.0, 10.0)])
        return analyze(config, "Demo", 1.0, 10.0, ["Movers"])
    lit, dark = report(8.0), report(4.5)
    assert _finding(lit, "late_heads")["at"][0]["start_s"] \
        == pytest.approx(5.0, abs=0.05)
    assert lit["heads"]["Movers"]["max_deg_per_s"] > 300
    # The same jump in the dark, with time enough.
    assert "late_heads" not in _codes(dark)
    assert dark["heads"]["Movers"] == {"max_deg_per_s": 0, "late": 0}


def test_the_speed_of_a_head_in_degrees():
    """One raw step of the pan, a known part of its range."""
    config = _load("club_band")
    _lanes(config).clear()
    _put(config, ["Movers"], 0.0, 10.0, dimmer=[_dimmer(0.0, 10.0)],
         movement=[MovementBlock(0.0, 5.0, pan=100.0, tilt=100.0),
                   MovementBlock(5.0, 10.0, pan=151.0, tilt=100.0)])
    fixture = config.groups["Movers"].fixtures[0]
    channel_map = channel_map_of(
        Sampler(config, "Demo").manager.fixture_maps, fixture)
    degrees = 51 / 255 * channel_map.pan_range
    report = analyze(config, "Demo", 4.0, 6.0, ["Movers"])
    # The way is taken over four frames.
    assert report["heads"]["Movers"]["max_deg_per_s"] \
        == pytest.approx(degrees * HZ / 4, rel=0.01)
    late = _finding(report, "late_heads")["text"]
    assert f"{degrees - 300 / HZ:.0f} degrees behind" in late


def test_the_brightness_of_each_bar(config):
    _lanes(config).clear()
    start, end = (SongClock(config.songs["Demo"]).seconds(
        {"part": "chorus1", "bar": bar}) for bar in (3, 4))
    _put(config, config.groups, start, end, dimmer=[_dimmer(start, end)],
         colour=[ColourBlock(start, end, red=255.0)])
    first, chorus = analyze(config, "Demo")["parts"]
    assert set(first["bar_brightness"]) == {0.0}
    assert chorus["bar_brightness"][2] == pytest.approx(1, abs=0.02)
    assert max(chorus["bar_brightness"][:2] + chorus["bar_brightness"][3:]) \
        <= 0.02


@pytest.mark.parametrize("path", SHOWS, ids=os.path.basename)
def test_a_part_alone_has_the_numbers_it_has_in_the_song(path):
    """Above all what happens at its first frame: a jump of the heads."""
    config = Configuration.load(path)
    clock = SongClock(config.songs["Demo"])
    for part in analyze(config, "Demo")["parts"]:
        alone, = analyze(config, "Demo", *clock.bounds(part["part"]))[
            "parts"]
        for key in ("rig", "groups", "bar_brightness"):
            assert alone[key] == part[key]


def test_heads_that_jump_at_the_border_of_a_part_are_found():
    config = _load("club_band")
    _lanes(config).clear()
    low, high = SongClock(config.songs["Demo"]).bounds("chorus1")
    _put(config, ["Movers"], 0.0, high, dimmer=[_dimmer(0.0, high)],
         movement=[MovementBlock(0.0, low, pan=20.0, tilt=100.0),
                   MovementBlock(low, high, pan=220.0, tilt=100.0)])
    report = analyze(config, "Demo", low, high)
    assert _finding(report, "late_heads")["at"][0]["start"] == "chorus1 1.1"


def test_light_at_the_first_frame_is_a_change(config):
    _lanes(config).clear()
    _put(config, ["Front Wash"], 0.0, 2.0, dimmer=[_dimmer(0.0, 2.0)],
         colour=[ColourBlock(0.0, 2.0, red=255.0)])
    part, = analyze(config, "Demo", 0.0, 2.0)["parts"]
    assert part["rig"]["changes_per_bar"] == round(1 / part["bars"], 1) > 0


def test_changes_are_counted_and_placed_on_the_beat(config):
    """192 BPM: a beat is 0.3125 s."""
    beat = 60 / 192

    def numbers(shift):
        _lanes(config).clear()
        _put(config, ["Front Wash"], 0.0, 10.0, dimmer=[
            _dimmer(n * beat + shift, (n + .5) * beat + shift)
            for n in range(1, 31)],
            colour=[ColourBlock(0.0, 10.0, red=255.0)])
        return analyze(config, "Demo", 0.0, 10.0)["parts"][0]["groups"][
            "Front Wash"]
    straight, late = numbers(0.0), numbers(beat / 3)
    assert straight["changes_per_bar"] == pytest.approx(30 / 8, abs=0.1)
    assert straight["on_beat"] == 1 and late["on_beat"] == 0
    assert straight["colours"] == [
        {"colour": "#ff0000", "name": "red", "share": 1.0}]
    assert straight["peak"] == 1 and 0.4 < straight["brightness"] < 0.6


def test_light_that_stands_still(config):
    _lanes(config).clear()
    _put(config, ["Front Wash"], 0.0, 23.75, dimmer=[_dimmer(0.0, 23.75)],
         colour=[ColourBlock(0.0, 23.75, red=255.0)])
    report = analyze(config, "Demo")
    assert {"still", "unused_group"} <= _codes(report)
    assert report["still"][0]["end_s"] > 23


@pytest.mark.parametrize("path", SHOWS, ids=os.path.basename)
def test_a_report_is_plain_and_its_text_short(path):
    report = analyze(Configuration.load(path), "Demo")
    assert json.loads(json.dumps(report)) == report
    assert len(as_text(report)) / 3.5 < 2000
    assert len(as_text(report, groups=False)) < len(as_text(report))


def test_muted_lanes_give_no_light(config):
    for lane in _lanes(config):
        lane.muted = True
    assert not audible_lanes(_lanes(config))
    report = analyze(config, "Demo")
    assert report["parts"][0]["rig"]["peak"] == 0
    assert "dark" in as_text(report)


# -- two versions --------------------------------------------------------

def test_nothing_differs_from_itself(config):
    report = analyze(config, "Demo")
    assert light_text(compare_light(report, report)) \
        == "The light is the same"


def test_the_measures_that_moved(config):
    new = copy.deepcopy(config)
    _lanes(new)[:] = [lane for lane in _lanes(new)
                      if lane.fixture_targets != ["Side Boom L"]]
    difference = compare_light(analyze(config, "Demo", limits=LIMITS),
                               analyze(new, "Demo", limits=LIMITS))
    assert {row["group"] for row in difference["moved"]} \
        <= {"", "Side Boom L"}
    assert {"part": "chorus1", "group": "Side Boom L", "measure": "lit",
            "old": 1.0, "new": 0.0} in difference["moved"]
    assert difference["found"] == ["unused_group: Never lit: Side Boom L"]
    assert "chorus1, Side Boom L: brightness" in light_text(difference)


def test_a_finding_with_other_numbers_is_still_the_same():
    def report(*findings):
        return {"parts": [], "findings": [
            {"code": code, "of": of, "text": text}
            for code, of, text in findings]}
    old = report(("strobe", [], "60%"), ("late_heads", ["A 1"], "80"),
                 ("dark_gap", [], "2 s"))
    new = report(("strobe", [], "50%"), ("late_heads", ["A 2"], "80"),
                 ("dark_gap", [], "2 s"))
    difference = compare_light(old, new)
    assert difference["still"] == ["strobe: 50%"]
    assert difference["found"] == ["late_heads: 80"] == difference["solved"]
    assert "still there, now: strobe: 50%" in light_text(difference)


# -- music ---------------------------------------------------------------

@pytest.fixture
def song_with_music(config, tmp_path):
    """Two parts of 4 s at 120 BPM. The file: 1 s of silence, 4 s of a
    low soft tone, 4 s of a loud high one with a click on each beat."""
    pytest.importorskip("librosa")
    rate = 22050
    t = np.arange(4 * rate) / rate
    soft = 0.05 * np.sin(2 * np.pi * 200 * t)
    loud = 0.5 * np.sin(2 * np.pi * 3000 * t)
    for beat in range(8):
        first = beat * rate // 2
        loud[first:first + 400] = np.random.default_rng(1).uniform(
            -.95, .95, 400)
    sound = np.concatenate([np.zeros(rate), soft, loud])
    folder = tmp_path / "secret folder" / "audiofiles"
    folder.mkdir(parents=True)
    with wave.open(str(folder / "music.wav"), "wb") as file:
        file.setparams((1, 2, rate, 0, "NONE", ""))
        file.writeframes((sound * 32767).astype("<i2").tobytes())
    song = config.songs["Demo"]
    song.parts = [ShowPart(name=name, color="#ffffff", signature="4/4",
                           bpm=120.0, num_bars=2, transition="instant")
                  for name in ("Verse", "Chorus")]
    song.timeline_data.audio_file_path = "music.wav"
    config._loaded_from = str(tmp_path / "secret folder" / "show.lms")
    return config


def test_music_by_part_and_bar(song_with_music):
    music = analyze_music(song_with_music, "Demo", 1.0)
    verse, chorus = music["rows"]
    assert chorus["energy"] > 5 * verse["energy"]
    assert chorus["brightness_hz"] > 3 * verse["brightness_hz"]
    assert chorus["onsets_per_s"] > verse["onsets_per_s"]
    assert "beyond_file" not in chorus
    bars = analyze_music(song_with_music, "Demo", 1.0, "bar")["rows"]
    assert [(r["part"], r["bar"]) for r in bars] == [
        ("Verse", 1), ("Verse", 2), ("Chorus", 1), ("Chorus", 2)]
    # The folder never leaves the computer.
    assert "secret" not in json.dumps(music) + music_text(music)


def test_the_offset_moves_the_file_against_the_song(song_with_music):
    quiet = analyze_music(song_with_music, "Demo", 0.0, "bar")["rows"]
    right = analyze_music(song_with_music, "Demo", 1.0, "bar")["rows"]
    assert quiet[2]["energy"] < right[2]["energy"]
    late = analyze_music(song_with_music, "Demo", 7.0)["rows"]
    assert late[0]["beyond_file"] and "energy" in late[0]
    assert late[1]["beyond_file"] and "energy" not in late[1]
    early = analyze_music(song_with_music, "Demo", -4.0)["rows"]
    assert early[0]["beyond_file"]


def test_missing_and_broken_audio_is_an_error_without_a_folder(
        song_with_music, tmp_path):
    data = song_with_music.songs["Demo"].timeline_data
    file = tmp_path / "secret folder" / "audiofiles" / "music.wav"
    cases = {"audio_unreadable": lambda: file.write_bytes(b"no sound"),
             "audio_missing": file.unlink,
             "no_audio": lambda: setattr(data, "audio_file_path", None)}
    for code, spoil in cases.items():
        spoil()
        with pytest.raises(AuthoringError) as error:
            analyze_music(song_with_music, "Demo", 0.0)
        assert error.value.code == code
        assert "secret" not in str(error.value)
    data.audio_file_path = "/home/secret/gone.wav"
    with pytest.raises(AuthoringError, match="'gone.wav'") as error:
        analyze_music(song_with_music, "Demo", 0.0)
    assert "secret" not in str(error.value)


def test_listening_can_be_cancelled(song_with_music):
    with pytest.raises(AuthoringError) as error:
        analyze_music(song_with_music, "Demo", 0.0, cancelled=lambda: True)
    assert error.value.code == "cancelled"


def test_audio_on_another_computer_is_not_looked_for(config, monkeypatch):
    looked = []
    monkeypatch.setattr(os.path, "isfile",
                        lambda path: looked.append(path) or False)
    for path in (r"\\host\share\a.wav", "//host/share/a.wav"):
        config.songs["Demo"].timeline_data.audio_file_path = path
        with pytest.raises(AuthoringError, match="'a.wav'"):
            analyze_music(config, "Demo", 0.0)
    assert not [path for path in looked if path and "host" in str(path)]


def test_light_against_music():
    def light(*values):
        return {"parts": [{"part": str(n), "rig": {"brightness": v},
                           "bar_brightness": [v]}
                          for n, v in enumerate(values)]}
    music = {"rows": [{"part": str(n), "energy": e}
                      for n, e in enumerate((.1, .4, .2, .9))]}
    with_it = against_music(light(.2, .5, .3, .8), music)
    assert with_it["follows"] == 1 and with_it["against"] == []
    not_with_it = against_music(light(.8, .3, .5, .2), music)
    assert not_with_it["follows"] == -1
    assert against_text(not_with_it).splitlines()[1] \
        == "  0 to 1: music +0.30, light -0.50"
    assert "-1.00" in against_text(not_with_it)
    assert [(s["from"], s["to"]) for s in not_with_it["against"]] \
        == [("0", "1"), ("1", "2"), ("2", "3")]


# -- the cache -----------------------------------------------------------

def test_results_are_kept_by_content(config, monkeypatch):
    cache, sampled = Cache(), []
    sample = Sampler.sample
    monkeypatch.setattr(Sampler, "sample", lambda self, *args: (
        sampled.append(1), sample(self, *args))[1])
    first = analyze(config, "Demo", 0, 2, cache=cache)
    first["parts"].clear()          # a caller may do with it what it likes
    # The same project, loaded again.
    second = analyze(_load("theatre_static"), "Demo", 0, 2, cache=cache)
    assert second["parts"] and len(sampled) == 1
    analyze(config, "Demo", 0, 2, limits=LIMITS, cache=cache)
    _lanes(config)[0].light_blocks[0].dimmer_blocks[0].intensity -= 1
    analyze(config, "Demo", 0, 2, cache=cache)
    assert len(sampled) == 3


def test_rig_stage_and_places_belong_to_the_content(config):
    keys = {content_key(config, "Demo")}
    config.fixtures[0].x += 0.5
    keys.add(content_key(config, "Demo"))
    config.stage_width += 1
    keys.add(content_key(config, "Demo"))
    config.songs["Demo"].timeline_data.lanes[0].solo = True
    keys.add(content_key(config, "Demo"))
    assert len(keys) == 4


def test_the_cache_is_bounded():
    cache = Cache(max_bytes=250)
    for number in range(10):
        cache.get(str(number), lambda: "x" * 98)
        cache.get("0", lambda: "x" * 98)        # used again: stays
        assert cache.size <= 250
    assert "0" in cache and "9" in cache and "5" not in cache
    cache.get("big", lambda: "x" * 1000)        # never larger than allowed
    assert cache.size <= 250 and "big" not in cache


# -- without Qt, SDK and network -----------------------------------------

def test_it_needs_neither_qt_nor_the_sdk_nor_a_network():
    code = """
import sys, socket
class Block:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in ("PyQt6", "mcp", "pygame"):
            raise ImportError(name)
sys.meta_path.insert(0, Block())
def no(*a, **k): raise AssertionError("network")
socket.socket = socket.create_connection = no
from config.models import Configuration
from analysis import cache, child, compare, lamps, measures, music, sampler, stills
config = Configuration.load(sys.argv[1])
report = measures.analyze(config, "Demo", 10, 11, cache=cache.Cache())
assert report["lamps"] and "moderngl" not in sys.modules
"""
    done = subprocess.run([sys.executable, "-c", code, SHOWS[0]], cwd=ROOT,
                          capture_output=True, text=True, timeout=100)
    assert done.returncode == 0, done.stderr
    assert done.stdout == ""        # stdout belongs to the protocol
