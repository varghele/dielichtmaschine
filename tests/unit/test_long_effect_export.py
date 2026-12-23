"""Long blocks in the QLC+ export keep their effect (code review 2026-12,
#31): however long a block is, no step may be longer than the effect
allows, or the steps beat with it and a strobe exports as steady light.

The tests export a song and play the workspace back the way QLC+ does: a
ShowFunction starts its Sequence at StartTime and stops it after its
Duration (without one: after one pass), a Loop starts over after the last
step. What the rig then shows is compared with the effect itself.
"""

import bisect
import os
import xml.etree.ElementTree as ET

import pytest

from config.models import (ColourBlock, Configuration, DimmerBlock,
                           LightBlock, LightLane, MovementBlock, ShowPart,
                           Song, TimelineData)
from utils.create_workspace import create_qlc_workspace
from utils.to_xml.unified_sequence import (sample_dimmer_at_time,
                                           sample_movement_at_time)

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
NS = "{http://www.qlcplus.org/Workspace}"

# Channels of the Hero Spot 60 (14 channel mode) in the club_band rig
PAN, TILT, DIMMER = 0, 2, 5


class Playback:
    """One exported block, as QLC+ plays it."""

    def __init__(self, root):
        clip, = root.iter(NS + "ShowFunction")
        sequence = next(f for f in root.iter(NS + "Function")
                        if f.get("ID") == clip.get("ID"))
        self.start = int(clip.get("StartTime"))
        self.steps = []          # (start in the pass, values)
        at = 0
        for step in sequence.iter(NS + "Step"):
            self.steps.append((at, self._values(step.text)))
            at += int(step.get("Hold"))
        self.pass_ms = at
        self.loops = sequence.find(NS + "RunOrder").text == "Loop"
        self.length = int(clip.get("Duration") or self.pass_ms)
        assert self.loops or self.length == self.pass_ms

    @staticmethod
    def _values(text):
        values, tokens = {}, (text or "").split(":")
        for fixture, pairs in zip(tokens[::2], tokens[1::2]):
            numbers = [int(n) for n in pairs.split(",")]
            for channel, value in zip(numbers[::2], numbers[1::2]):
                values[int(fixture), channel] = value
        return values

    def at(self, ms):
        """(when the step on now began, its values); block time in ms."""
        turn, inside = divmod(ms, self.pass_ms)
        assert ms < self.length and (self.loops or turn == 0)
        index = bisect.bisect_right([s for s, _ in self.steps], inside) - 1
        began, values = self.steps[index]
        return turn * self.pass_ms + began, values


def play(tmp_path, bpm, start, seconds, **sublanes):
    """Export one block on the club_band movers; returns the playback, the
    movers and the QLC+ id of the first one."""
    config = Configuration.load(
        os.path.join(REPO_ROOT, "demos", "rigs", "club_band.lms"))
    block = LightBlock(start_time=start, end_time=start + seconds,
                       effect_name="", **sublanes)
    config.songs = {"S": Song(
        name="S",
        parts=[ShowPart(name="A", color="#fff", signature="4/4", bpm=bpm,
                        num_bars=400, transition="instant")],
        timeline_data=TimelineData(lanes=[LightLane(
            name="L", fixture_targets=["Movers"], light_blocks=[block])]))}
    out = tmp_path / "out.qxw"
    create_qlc_workspace(config, None, output_path=str(out))
    root = ET.parse(out).getroot()
    movers = config.groups["Movers"].fixtures
    fixture_id = next(
        int(f.find(NS + "ID").text) for f in root.iter(NS + "Fixture")
        if (int(f.find(NS + "Universe").text) + 1,
            int(f.find(NS + "Address").text) + 1)
        == (movers[0].universe, movers[0].address))
    return Playback(root), config, movers, fixture_id


def dimmer(effect, speed, start, seconds, **kw):
    return DimmerBlock(start_time=start, end_time=start + seconds,
                       intensity=255.0, effect_type=effect,
                       effect_speed=speed, **kw)


@pytest.mark.parametrize("bpm", [60.0, 90.0, 120.0, 133.3, 192.0])
@pytest.mark.parametrize("speed, seconds", [
    ("1/2", 16), ("1", 300), ("2", 10.1), ("2", 128), ("4", 30), ("4", 64),
    ("4", 300)])
def test_a_strobe_flashes_evenly_to_its_end(tmp_path, bpm, speed, seconds):
    start = 1.25
    block = dimmer("strobe", speed, start, seconds)
    playback, _, _, fixture = play(tmp_path, bpm, start, seconds,
                                   dimmer_blocks=[block])
    # (the last step may come out a little short)
    assert playback.length == pytest.approx(seconds * 1000, abs=1)
    half_ms = 250.0 / (float(speed) if "/" not in speed else 0.5)
    halves = int(seconds * 1000 / half_ms)
    wrong = []
    for i in range(halves):
        # QLC+ time runs in whole milliseconds and the strobe may have
        # stretched by up to one phase by the end of the block.
        stretch = seconds * 1000 / halves / half_ms
        _, values = playback.at(int((i + 0.5) * half_ms * stretch))
        if (values.get((fixture, DIMMER), 0) > 0) != (i % 2 == 0):
            wrong.append(i)
    assert not wrong, f"{len(wrong)} of {halves}: {wrong[:5]}"


@pytest.mark.parametrize("effect, speed, bpm, seconds, step_ms, loops", [
    ("stroke", "4", 120.0, 128, 42, True),
    ("stroke", "4", 133.3, 128, 42, True),
    ("throb", "2", 97.0, 240, 42, True),
    ("pulse", "1", 120.0, 300, 126, True),
    ("ping_pong", "2", 120.0, 128, 42, True),
    ("chase", "2", 120.0, 128, 42, True),
    ("waterfall", "2", 140.0, 128, 43, True),
    ("sparkle", "2", 120.0, 128, 51, False),
    ("random_stroke", "2", 120.0, 128, 42, False),
])
def test_other_effects_keep_their_resolution(tmp_path, effect, speed, bpm,
                                             seconds, step_ms, loops):
    start = 2.0
    block = dimmer(effect, speed, start, seconds)
    playback, _, movers, fixture = play(tmp_path, bpm, start, seconds,
                                        dimmer_blocks=[block])
    assert playback.loops is loops
    if loops:
        assert len(playback.steps) <= 512
    ordered = sorted(movers, key=lambda f: f.x)
    index = ordered.index(movers[0])

    def shown(ms):
        return sample_dimmer_at_time(
            start + ms / 1000.0, [block], index, len(ordered), 0, 1, bpm=bpm,
            fixture_name=movers[0].name)

    for ms in range(0, int(playback.length), 997):
        began, values = playback.at(ms)
        value = values.get((fixture, DIMMER), 0)
        # A step is the effect at the moment it began (steps with equal
        # values are merged, so it may have begun earlier); a loop may
        # drift by 5 ms, plus the rounding to whole milliseconds.
        moments = [shown(began + d / 4) for d in range(-24, 25)
                   if began + d / 4 >= 0]
        assert min(moments) - 2 <= value <= max(moments) + 2, ms
        if ms - began > step_ms:
            assert abs(shown(ms - step_ms) - value) <= 3, ms


def test_a_long_movement_runs_smoothly(tmp_path):
    seconds = 300
    block = MovementBlock(start_time=0.0, end_time=float(seconds),
                          effect_type="lissajous", effect_speed="1",
                          pan_amplitude=40.0, tilt_amplitude=40.0,
                          phase_offset_enabled=True,
                          phase_offset_degrees=45.0)
    playback, config, movers, fixture = play(
        tmp_path, 120.0, 0.0, seconds, movement_blocks=[block],
        dimmer_blocks=[dimmer("pulse", "1", 0.0, seconds)],
        colour_blocks=[ColourBlock(start_time=0.0, end_time=float(seconds),
                                   red=255.0)])
    assert playback.loops and playback.length == seconds * 1000
    assert playback.pass_ms == 8000          # one figure: 4 bars
    ordered = sorted(movers, key=lambda f: f.x)
    for ms in range(0, seconds * 1000, 1009):
        _, values = playback.at(ms)
        want = sample_movement_at_time(
            ms / 1000.0, [block], ordered.index(movers[0]), len(ordered),
            0, 1, bpm=120.0, config=config, fixture=movers[0])
        got = [values.get((fixture, ch), 0) for ch in (PAN, TILT)]
        assert got == pytest.approx(want, abs=3), ms


def test_blocks_that_change_underway_are_written_out(tmp_path):
    """A strobe under two colours does not repeat, and still strobes."""
    block = dimmer("strobe", "4", 0.0, 128)
    colours = [ColourBlock(start_time=0.0, end_time=64.0, red=255.0),
               ColourBlock(start_time=64.0, end_time=128.0, blue=255.0)]
    playback, _, _, fixture = play(tmp_path, 120.0, 0.0, 128,
                                   dimmer_blocks=[block],
                                   colour_blocks=colours)
    assert not playback.loops
    levels = [playback.at(int((i + 0.5) * 62.5))[1].get((fixture, DIMMER), 0)
              for i in range(2048)]
    assert levels == [255, 0] * 1024


@pytest.mark.parametrize("effect, late_ms", [
    ("static", 0), ("pulse", 0), ("stroke", 42), ("strobe", 0)])
@pytest.mark.parametrize("start", [0.0, 1.0 / 3.0])
def test_a_colour_begins_and_ends_on_time(tmp_path, effect, late_ms, start):
    """Under any dimmer, also one that needs few steps or none, and at any
    start: no step may span the change."""
    colours = [ColourBlock(start_time=start, end_time=start + 3.01, red=255.0),
               ColourBlock(start_time=start + 3.01, end_time=start + 7.09,
                           blue=255.0)]
    playback, config, movers, fixture = play(
        tmp_path, 120.0, start, 10.0, colour_blocks=colours,
        dimmer_blocks=[dimmer(effect, "1", start, 10.0)])
    looks = [playback.at(ms)[1].get((fixture, 7), 0)
             for ms in range(0, playback.length)]
    first, second, off = looks[0], looks[5000], looks[8000]
    assert len({first, second, off}) == 3
    for edge, before, after in ((3010, first, second), (7090, second, off)):
        assert looks[edge - 45] == before
        assert looks[edge + late_ms + 1] == after
    assert min(hold for _, hold in holds(playback)) >= 40


def holds(playback):
    ends = [begin for begin, _ in playback.steps[1:]] + [playback.pass_ms]
    return [(begin, end - begin)
            for (begin, _), end in zip(playback.steps, ends)]


def test_a_short_movement_in_a_long_block_runs_smoothly(tmp_path):
    moves = MovementBlock(start_time=0.0, end_time=2.0, effect_type="circle",
                          effect_speed="4", pan_amplitude=40.0,
                          tilt_amplitude=40.0)
    playback, _, _, _ = play(
        tmp_path, 120.0, 0.0, 20.0, movement_blocks=[moves],
        dimmer_blocks=[dimmer("static", "1", 0.0, 20.0)])
    moving = [hold for begin, hold in holds(playback) if begin < 1900]
    assert max(moving) <= 42
    # and nothing is spent on the time after it
    assert len(playback.steps) <= 50


@pytest.mark.parametrize("start", [1.0 / 3.0, 2.0006])
def test_a_block_begins_lit(tmp_path, start):
    """A start between two milliseconds gave one dark step."""
    playback, _, _, fixture = play(
        tmp_path, 90.0, start, 4.0, dimmer_blocks=[
            dimmer("pulse", "1", start, 4.0)])
    assert playback.steps[0][1].get((fixture, DIMMER), 0) > 0


@pytest.mark.parametrize("bpm", [93.0, 120.0])
def test_a_strobe_faster_than_the_steps_still_flickers(tmp_path, bpm):
    """Speed 16 is 32 Hz; QLC+ steps end at 25 per second."""
    playback, _, _, fixture = play(
        tmp_path, bpm, 0.0, 128, dimmer_blocks=[
            dimmer("strobe", "16", 0.0, 128)])
    levels = [playback.at(ms)[1].get((fixture, DIMMER), 0)
              for ms in range(20, 128000 - 40, 40)]
    changes = sum(a != b for a, b in zip(levels, levels[1:]))
    assert changes > len(levels) / 4
