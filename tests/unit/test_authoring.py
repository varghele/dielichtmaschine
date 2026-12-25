"""The read core of the MCP plan (docs/mcp-plan.md, stage 1): places in a
song, handles, outline, vocabulary and the check of a song."""

import glob
import math
import os
import subprocess
import sys
from dataclasses import fields

import pytest

from authoring import vocabulary as words
from authoring.check import ERROR, WARNING, check_project, check_song
from authoring.errors import AuthoringError
from authoring.handles import resolve
from authoring.outline import block_details, song_outline
from authoring.song_time import Place, SongClock
from config.models import (ColourBlock, Configuration, DimmerBlock,
                           LightBlock, LightLane, MovementBlock, Setlist,
                           SetlistEntry, ShowPart, Song, SpecialBlock,
                           TimelineData)
from effects.dimmer_effects import DIMMER_REGISTRY
from effects.movement_effects import MOVEMENT_REGISTRY
from riffs.riff_library import RiffLibrary
from utils.yoke import degrees_out_of_reach

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
SHOWS = sorted(glob.glob(os.path.join(ROOT, "demos", "shows", "*.lms")))
BLOCKS = {"dimmer": DimmerBlock, "colour": ColourBlock,
          "movement": MovementBlock, "special": SpecialBlock}


def _part(name, bars=4, bpm=120.0, signature="4/4", transition="instant"):
    return ShowPart(name=name, color="#ffffff", signature=signature,
                    bpm=bpm, num_bars=bars, transition=transition)


@pytest.fixture
def config():
    """Movers, a PAR group and an empty song of 8 bars in 16 seconds."""
    config = Configuration.load(
        os.path.join(ROOT, "demos", "shows", "club_band.lms"))
    config.songs = {"Song": Song(
        name="Song", parts=[_part("Verse"), _part("Chorus")],
        timeline_data=TimelineData())}
    return config


def _lane(config, targets=("Movers",), start=0.0, end=16.0, name="Lane",
          **blocks):
    envelope = LightBlock(start_time=start, end_time=end, effect_name="")
    for kind, given in blocks.items():
        setattr(envelope, f"{kind}_blocks", list(given))
    lane = LightLane(name=name, fixture_targets=list(targets),
                     light_blocks=[envelope])
    config.songs["Song"].timeline_data.lanes.append(lane)
    return lane


def _codes(config, level=None):
    return [p.code for p in check_song(config, "Song")
            if level in (None, p.level)]


class TestPlaces:
    def _clock(self, *parts):
        return SongClock(Song(name="S", parts=list(parts)))

    def test_bars_and_beats_count_from_one(self):
        clock = self._clock(_part("A"), _part("B"))
        assert clock.seconds({"part": "A"}) == 0
        assert clock.seconds({"part": "B"}) == 8
        assert clock.seconds({"part": "B", "bar": 2, "beat": 3}) == 11
        assert clock.seconds(Place("A", 1, 1.5)) == 0.25
        assert clock.seconds({"part": "end"}) == clock.duration == 16
        assert clock.seconds(3) == 3.0

    def test_a_border_belongs_to_the_later_part(self):
        clock = self._clock(_part("A"), _part("B"))
        assert str(clock.place(8.0)) == "B 1.1"
        assert str(clock.place(8.0 - 1e-6)) == "B 1.1"
        assert clock.seconds({"part": "A", "bar": 5}) == 8.0
        assert str(clock.place(16.0)) == str(clock.place(99)) == "end"

    @pytest.mark.parametrize("parts", [
        [_part("A", bpm=93.7), _part("B", bpm=171.3)],
        [_part("A", signature="6/8"), _part("B", signature="7/8")],
        [_part("A", bpm=90), _part("B", 8, 180, transition="gradual")],
    ], ids=["odd tempo", "odd meter", "gliding tempo"])
    def test_there_and_back(self, parts):
        clock = self._clock(*parts)
        for label, part in clock.parts.items():
            for bar in range(1, part.num_bars + 1):
                for beat in (1, 1.5, 2, 3):
                    place = Place(label, bar, beat)
                    seconds = clock.seconds(place)
                    assert clock.place(seconds) == place, seconds

    def test_repeated_names_get_numbers(self):
        clock = self._clock(_part("C"), _part("V"), _part("C"),
                            _part("C#1"))
        assert clock.labels == ["C#2", "V", "C#3", "C#1"]
        with pytest.raises(AuthoringError) as error:
            clock.seconds({"part": "C"})
        assert error.value.code == "ambiguous_part"

    @pytest.mark.parametrize("bad, code", [
        (-1, "outside_song"), (17, "outside_song"),
        (math.nan, "outside_song"), (True, "bad_time"), (None, "bad_time"),
        ("Verse", "bad_time"), ({"bar": 1}, "bad_time"),
        ({"part": "A", "takt": 2}, "bad_time"),
        ({"part": "A", "bar": 0}, "outside_part"),
        ({"part": "A", "bar": 6}, "outside_part"),
        ({"part": "A", "bar": 5, "beat": 2}, "outside_part"),
        ({"part": "A", "bar": 1.5}, "outside_part"),
        ({"part": "A", "beat": 5}, "outside_bar"),
        ({"part": "A", "beat": 0.5}, "outside_bar"),
        ({"part": "a"}, "unknown_part"),
    ])
    def test_what_is_no_place(self, bad, code):
        with pytest.raises(AuthoringError) as error:
            self._clock(_part("A"), _part("B")).seconds(bad)
        assert error.value.code == code

    def test_the_song_is_not_touched(self):
        song = Song(name="S", parts=[_part("A"), _part("B")])
        SongClock(song)
        assert song.parts[1].start_time == song.parts[1].duration == 0


class TestOutline:
    def test_a_line_says_what_plays_where(self, config):
        _lane(config, start=0, end=8,
              dimmer=[DimmerBlock(0, 8, effect_type="chase", intensity=200,
                                  effect_speed="1/2", ramp_in=1)],
              colour=[ColourBlock(0, 4, red=255),
                      ColourBlock(4, 8, blue=255, white=20)],
              movement=[MovementBlock(0, 8, effect_type="circle",
                                      target_spot_name="Stage")])
        assert "L1.B1 Verse 1.1-5.1: D1 chase 200 x1/2 in 1s; " \
            "C1 #ff0000 @Verse 1.1-3.1; C2 #0000ff+W20 @Verse 3.1-5.1; " \
            "M1 circle at Stage size 50" in song_outline(config, "Song")

    @pytest.mark.parametrize("path", SHOWS, ids=os.path.basename)
    def test_demo_songs_are_short_and_complete(self, path):
        config = Configuration.load(path)
        for name, song in config.songs.items():
            text = song_outline(config, name)
            assert len(text) / 4 < 1500
            assert text.count(".B") >= sum(
                len(lane.light_blocks) for lane in song.timeline_data.lanes)

    def test_narrowed_down_it_counts_what_is_missing(self, config):
        _lane(config, start=0, end=8, dimmer=[DimmerBlock(0, 8)])
        _lane(config, name="Other", dimmer=[DimmerBlock(0, 16)])
        text = song_outline(config, "Song", parts=["Chorus"], lanes=["L1"])
        assert "L1.B1" not in text and "(1 more in other parts)" in text
        assert "L2" not in text and "(1 more lanes)" in text
        assert "L2.B1" in song_outline(config, "Song", lanes=["Other"])

    def test_no_folders_of_the_user(self, config):
        config.songs["Song"].timeline_data.audio_file_path = \
            "/home/somebody/secret/song.wav"
        text = song_outline(config, "Song")
        assert "song.wav" in text and "somebody" not in text

    def test_details_have_every_field(self, config):
        _lane(config, dimmer=[DimmerBlock(0, 8)],
              colour=[ColourBlock(0, 8, look="picture",
                                  look_picture="x" * 5000)])
        whole, = block_details(config, "Song", ["L1.B1"])
        assert [b["handle"] for b in whole["blocks"]] == \
            ["L1.B1.D1", "L1.B1.C1"]
        assert whole["blocks"][0]["end"] == "Chorus 1.1"
        assert set(whole["blocks"][0]) >= {
            f.name for f in fields(DimmerBlock)} - {"start_time", "end_time"}
        assert len(str(whole)) < 2000           # not the picture itself
        one, = block_details(config, "Song", ["L1.B1.C1"])
        assert [b["kind"] for b in one["blocks"]] == ["colour"]

    @pytest.mark.parametrize("handle, code", [
        ("L9", "unknown_handle"), ("L1.B9", "unknown_handle"),
        ("L1.B1.D9", "unknown_handle"), ("L0", "unknown_handle"),
        ("B1", "bad_handle"), ("L1.B1.X1", "bad_handle"), (3, "bad_handle")])
    def test_handles_that_lead_nowhere(self, config, handle, code):
        _lane(config, dimmer=[DimmerBlock(0, 8)])
        with pytest.raises(AuthoringError) as error:
            resolve(config.songs["Song"], handle)
        assert error.value.code == code

    def test_an_unknown_song_names_the_close_ones(self, config):
        with pytest.raises(AuthoringError) as error:
            song_outline(config, "song")
        assert error.value.candidates == ["Song"]


class TestVocabulary:
    @pytest.mark.parametrize("kind", BLOCKS)
    def test_every_field_is_described_or_has_a_reason(self, kind):
        """Fails when a block gets a new field: describe it for authors or
        say why it is not for them."""
        described = {f.name for f in words.FIELDS[kind]}
        hidden = set(words.NOT_OFFERED[kind])
        assert not described & hidden
        assert described | hidden == \
            {f.name for f in fields(BLOCKS[kind])} - {"start_time",
                                                      "end_time"}

    @pytest.mark.parametrize("kind", BLOCKS)
    def test_a_new_block_is_within_its_own_ranges(self, kind):
        block = BLOCKS[kind](0, 1)
        for field in words.FIELDS[kind]:
            value = getattr(block, field.name)
            if field.range:
                assert field.range[0] <= value <= field.range[1], field.name
            if field.choices and value:
                assert value in field.choices, field.name

    def test_all_effects_looks_and_riffs_are_in_it(self):
        def names(kind):
            return {line.split(":")[0]
                    for line in words.vocabulary(kind).splitlines()}
        assert names("effects") == set(DIMMER_REGISTRY)
        assert names("shapes") == set(MOVEMENT_REGISTRY)
        look = next(f for f in words.FIELDS["colour"] if f.name == "look")
        assert names("looks") == set(look.choices)
        assert names("riffs") == set(RiffLibrary().riffs)

    def test_planes_are_those_of_the_stage(self):
        from autogen.spatial import compute_stage_planes
        assert set(words.PLANES) == {
            p.name for p in compute_stage_planes(Configuration())}

    def test_speeds_and_ratios_are_those_of_the_dialogs(self):
        """Read from the source: the dialogs need a window."""
        folder = os.path.join(ROOT, "timeline_ui")
        for name, offered in (("dimmer", words.SPEEDS),
                              ("movement", words.SPEEDS),
                              ("movement", words.RATIOS)):
            with open(os.path.join(folder, f"{name}_block_dialog.py"),
                      encoding="utf-8") as source:
                wanted = ", ".join(f'"{item}"' for item in offered)
                assert f"addItems([{wanted}])" in source.read()

    def test_search_and_unknown_kinds(self):
        assert words.vocabulary("effects", "STROBE").startswith("strobe:")
        assert "Nothing" in words.vocabulary("looks", "zzz")
        assert "effects" in words.vocabulary()

    def test_the_style_guide_can_be_edited(self, tmp_path, monkeypatch):
        assert "palette" in words.vocabulary("style")
        mine = tmp_path / "mine.txt"
        monkeypatch.setattr(words, "STYLE_GUIDE", str(mine))
        assert "cannot be read" in words.vocabulary("style")
        mine.write_text("Only blue.\n", encoding="utf-8")
        assert words.vocabulary("style") == "Only blue."

    def test_unknown_kind(self):
        with pytest.raises(AuthoringError):
            words.vocabulary("effect")


class TestCheck:
    def test_a_sound_song(self, config):
        _lane(config, dimmer=[DimmerBlock(0, 16)],
              colour=[ColourBlock(0, 16, red=255)],
              movement=[MovementBlock(0, 16, target_spot_name="Stage")])
        assert check_song(config, "Song") == []

    @pytest.mark.parametrize("blocks, code", [
        ({"dimmer": [DimmerBlock(0, 16, effect_type="nope")]},
         "unknown_effect"),
        ({"dimmer": [DimmerBlock(0, 16, intensity=9999)]}, "out_of_range"),
        ({"dimmer": [DimmerBlock(0, 16, spread_blocks=99)]}, "out_of_range"),
        ({"dimmer": [DimmerBlock(0, 16, direction="left")]}, "bad_choice"),
        ({"dimmer": [DimmerBlock(0, 16), DimmerBlock(5, 4)]}, "never_plays"),
        ({"colour": [ColourBlock(0, 16, look="nope")]}, "unknown_look"),
        ({"movement": [MovementBlock(0, 16, effect_type="nope")]},
         "unknown_effect"),
        ({"movement": [MovementBlock(0, 16, target_spot_name="Gone")]},
         "unknown_mark"),
        ({"movement": [MovementBlock(0, 16, target_plane_name="Gone")]},
         "unknown_plane"),
        ({"special": [SpecialBlock(0, 16, zoom=300)]}, "out_of_range"),
    ])
    def test_errors_name_their_block(self, config, blocks, code):
        blocks.setdefault("dimmer", [DimmerBlock(0, 16)])
        _lane(config, **blocks)
        problem, = [p for p in check_song(config, "Song")
                    if p.level == ERROR]
        assert problem.code == code
        assert problem.handles[0].startswith("L1.B1.")

    @pytest.mark.parametrize("target", ["Gone", "Movers:99"])
    def test_unknown_targets_are_reported_and_not_warned_about(
            self, config, target, monkeypatch):
        monkeypatch.setattr("utils.user_warnings.warn", lambda *a, **k:
                            pytest.fail("told the user of the app"))
        _lane(config, targets=["Movers", target],
              dimmer=[DimmerBlock(0, 16)])
        assert _codes(config) == ["unknown_target"]

    def test_faults_outside_the_songs(self, config):
        config.setlist = Setlist(entries=[SetlistEntry(song="Song")])
        assert check_project(config) == []
        config.fixtures[0].groups.append("Gone")
        config.setlist.entries.append(SetlistEntry(song="Lost"))
        config.songs["Song"].name = "Other"
        assert [p.code for p in check_project(config)] == [
            "unknown_group", "unknown_song", "song_name"]

    def test_tempo_and_parts(self, config):
        _lane(config, dimmer=[DimmerBlock(0, 16)])
        config.songs["Song"].parts[0].bpm = 0
        assert "bad_tempo" in _codes(config, ERROR)
        config.songs["Song"].parts = []
        assert _codes(config, ERROR) == ["no_parts"]

    def test_movement_on_lamps_that_stand_still(self, config):
        _lane(config, targets=["Front PARs"], dimmer=[DimmerBlock(0, 16)],
              colour=[ColourBlock(0, 16, red=255)],
              movement=[MovementBlock(0, 16)])
        assert _codes(config) == ["cannot_move"]

    @pytest.mark.parametrize("show, group, plane, short", [
        # The heads named in the check of the 3D view of 2026-12-25, with
        # the tilt a Hero Spot 60 needs there; it has 95 degrees.
        ("band_midsize", "Spots", "Ceiling", 112.2 - 95),
        ("festival_mainstage", "Side Tower L", "Left", 180 - 95),
        ("festival_mainstage", "Side Tower R", "Right", 180 - 95),
        ("band_midsize", "Spots", "Front", None),
        ("festival_mainstage", "Side Tower L", "Right", None),
        ("festival_mainstage", "Floor Beams", "Ceiling", None),
    ])
    def test_aims_a_real_head_cannot_reach(self, show, group, plane, short):
        config = Configuration.load(
            os.path.join(ROOT, "demos", "shows", f"{show}.lms"))
        config.songs = {"Song": Song(name="Song", parts=[_part("A", 8)],
                                     timeline_data=TimelineData())}
        _lane(config, targets=[group], dimmer=[DimmerBlock(0, 16)],
              colour=[ColourBlock(0, 16, red=255)],
              movement=[MovementBlock(0, 16, target_plane_name=plane)])
        problems = check_song(config, "Song")
        if short is None:
            assert problems == []
            return
        problem, = problems
        assert (problem.level, problem.code) == (WARNING, "out_of_reach")
        assert problem.handles == ["L1.B1.M1"]
        assert f"the plane {plane} is" in problem.text
        assert f"up to {short:.0f} degrees" in problem.text

    def test_a_short_pan_is_out_of_reach_too(self, config, monkeypatch):
        head = config.groups["Movers"].fixtures[0]
        behind = [(x, y, 0.0) for x in (-3, 3) for y in (-3, 3)]
        assert not any(degrees_out_of_reach(head, config, p) for p in behind)
        monkeypatch.setattr("utils.yoke._physical_ranges",
                            lambda *_: (90.0, 270.0))
        assert any(degrees_out_of_reach(head, config, p) for p in behind)

    def test_colour_needs_a_dimmer(self, config):
        _lane(config, dimmer=[DimmerBlock(0, 8)],
              colour=[ColourBlock(0, 8, red=255),
                      ColourBlock(8, 16, red=255)])
        problem, = check_song(config, "Song")
        assert (problem.code, problem.handles) == ("dark_colour",
                                                   ["L1.B1.C2"])
        # A dimmer in another lane counts, unless that lane is muted.
        other = _lane(config, name="Dimmer", dimmer=[DimmerBlock(8, 16)])
        assert _codes(config) == []
        other.muted = True
        assert _codes(config) == ["dark_colour"]

    def test_lamps_that_mix_their_colours_need_one(self, config):
        """Heads with a wheel are white without, PARs are dark."""
        _lane(config, targets=["Front PARs"], dimmer=[
            DimmerBlock(0, 8), DimmerBlock(8, 15),
            DimmerBlock(15, 16, intensity=0)],
            colour=[ColourBlock(0, 8, red=255)])
        problem, = check_song(config, "Song")
        assert (problem.code, problem.handles) == ("dark_dimmer",
                                                   ["L1.B1.D2"])
        colours = _lane(config, targets=["Front PARs"], name="Colour",
                        colour=[ColourBlock(8, 16, red=255)])
        assert _codes(config) == []
        colours.muted = True
        assert _codes(config) == ["dark_dimmer"]

    def test_two_lanes_on_the_same_lamps(self, config):
        _lane(config, dimmer=[DimmerBlock(0, 16)])
        _lane(config, targets=["Movers:0"], dimmer=[DimmerBlock(4, 6)])
        problem, = check_song(config, "Song")
        assert problem.code == "lanes_compete"
        assert problem.handles == ["L1", "L2"]
        assert "2.0 s, L2 wins" in problem.text

    def test_overlap_needs_a_crossfade(self, config):
        lane = _lane(config, dimmer=[DimmerBlock(0, 9), DimmerBlock(8, 16)])
        problem, = check_song(config, "Song")
        assert (problem.code, problem.handles) == (
            "overlap", ["L1.B1.D1", "L1.B1.D2"])
        lane.light_blocks[0].dimmer_blocks[1].crossfade = True
        assert _codes(config) == []

    def test_dark_parts_and_blocks_past_the_end(self, config):
        _lane(config, start=9, end=20, dimmer=[DimmerBlock(9, 20)])
        problems = check_song(config, "Song")
        assert {p.code for p in problems} == {"outside_song", "dark_part"}
        assert all(p.level == WARNING for p in problems)
        assert "'Verse'" in " ".join(p.text for p in problems)

    def test_many_blocks_are_one_problem(self, config):
        _lane(config, dimmer=[DimmerBlock(t, t + 1, intensity=300)
                              for t in range(16)])
        problem, = check_song(config, "Song")
        assert len(problem.handles) == 16
        assert str(problem).endswith("L1.B1.D6 and 10 more]")

    @pytest.mark.parametrize("path", SHOWS, ids=os.path.basename)
    def test_demo_shows_have_no_errors(self, path):
        config = Configuration.load(path)
        for name in config.songs:
            assert [str(p) for p in check_song(config, name)
                    if p.level == ERROR] == []


def test_reading_changes_nothing_and_needs_no_qt():
    code = f"""
import sys
sys.modules["PyQt6"] = None
sys.setrecursionlimit(10000)
import pickle
from config.models import Configuration
from authoring.check import check_song
from authoring.outline import block_details, song_outline
from authoring.vocabulary import KINDS, vocabulary
config = Configuration.load({SHOWS[0]!r})
before = pickle.dumps(config)
for name in config.songs:
    song_outline(config, name); check_song(config, name)
    block_details(config, name, ["L1.B1"])
[vocabulary(kind) for kind in KINDS]
assert pickle.dumps(config) == before
assert not {{"moderngl", "pygame", "sounddevice"}} & set(sys.modules)
"""
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                          capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    assert done.stdout == ""        # belongs to the protocol of the server
