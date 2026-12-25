"""Parts, audio and what happens to the blocks that are there."""

import os
import shutil
import wave

import numpy as np
import pytest

from analysis.sampler import Sampler
from authoring.errors import AuthoringError
from authoring.project_store import ProjectStore
from authoring.song_time import SongClock
from authoring.structure import LEAD_IN, song_structure
from config.models import (ColourBlock, Configuration, DimmerBlock,
                           LightBlock, LightLane, ShowPart, Song,
                           TimelineData)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
RIG = os.path.join(ROOT, "demos", "rigs", "club_band.lms")
DEMO = os.path.join(ROOT, "demos", "shows", "club_band.lms")


def _part(name, bars=4, bpm=120.0, signature="4/4", transition="instant"):
    return ShowPart(name, "#123456", signature, bpm, bars, transition)


def _block(start, end, red=255.0, **more):
    return LightBlock(start, end, "", dimmer_blocks=[
        DimmerBlock(start, end, intensity=200.0, **more)],
        colour_blocks=[ColourBlock(start, end, red=red)])


def _wav(path, seconds=10.0):
    with wave.open(str(path), "wb") as file:
        file.setparams((1, 2, 8000, 0, "NONE", ""))
        file.writeframes(bytes(int(2 * 8000 * seconds)))
    return str(path)


class Project:
    """A song A (8 s), B (8 s), A (8 s) with a block for each part and one
    over the last two."""

    def __init__(self, folder):
        self.path = str(folder / "p.lms")
        self.store = ProjectStore(str(folder / "h"), str(folder / "m"))
        config = Configuration.load(RIG)
        config.songs["S"] = Song("S", [_part("A"), _part("B"), _part("A")],
                                 timeline_data=TimelineData([
            LightLane("one", ["Movers"], light_blocks=[
                _block(0, 8, 10.0), _block(8, 16, 20.0),
                _block(16, 24, 30.0)]),
            LightLane("two", ["Front PARs"],
                      light_blocks=[_block(12, 20)])]))
        config.save(self.path)

    @property
    def revision(self):
        return self.store.revision(self.path)

    @property
    def song(self):
        return self.store.load(self.path).config.songs["S"]

    def set(self, parts=None, song="S", **more):
        return song_structure(self.store, self.path, self.revision, song,
                              parts=parts, **more)

    def refused(self, *args, **more):
        before = open(self.path, "rb").read()
        with pytest.raises(AuthoringError) as error:
            self.set(*args, **more)
        assert open(self.path, "rb").read() == before
        return error.value

    def blocks(self, lane=0):
        return [(round(b.start_time, 3), round(b.end_time, 3),
                 b.colour_blocks[0].red)
                for b in self.song.timeline_data.lanes[lane].light_blocks]


@pytest.fixture
def project(tmp_path):
    return Project(tmp_path)


class TestParts:
    def test_what_is_left_out_is_as_before(self, project):
        done = project.set([
            {"name": "A", "bpm": 100}, {"name": "New", "bars": 2},
            {"name": "B"}, {"name": "A"}], blocks="follow")
        assert done.parts == [
            "A#1: 4 bars 4/4, 100 BPM, 0.00 to 9.60 s",
            "New: 2 bars 4/4, 100 BPM, 9.60 to 14.40 s",
            "B: 4 bars 4/4, 120 BPM, 14.40 to 22.40 s",
            "A#2: 4 bars 4/4, 120 BPM, 22.40 to 30.40 s"]
        assert [p.color for p in project.song.parts] == [
            "#123456", "#4CAF50", "#123456", "#123456"]

    @pytest.mark.parametrize("wrong, code", [
        ([], "bad_value"),
        ([{"name": "A", "bar": 4}], "unknown_key_of_a_part"),
        ([{"name": "C"}], "missing_key"),
        ([{"bars": 4}], "missing_key"),
        ([{"name": "A", "bars": 0}], "bad_value"),
        ([{"name": "A", "bars": 2.5}], "bad_value"),
        ([{"name": "A", "bpm": 0}], "bad_value"),
        ([{"name": "A", "bpm": "120"}], "bad_value"),
        ([{"name": "A", "bpm": float("nan")}], "bad_value"),
        ([{"name": "A", "signature": "4"}], "bad_value"),
        ([{"name": "A", "signature": "4/0"}], "bad_value"),
        ([{"name": "A", "transition": "fade"}], "bad_value"),
        ([{"name": "A", "colour": "red"}], "bad_value"),
        ([{"name": "X", "was": "A"}], "unknown_part"),
        ([{"name": "X", "was": "B"}, {"name": "Y", "was": "B"}],
         "bad_value"),
        ([{"name": "A", "bars": 9999, "bpm": 1}], "out_of_range")])
    def test_wrong_ones_are_refused(self, project, wrong, code):
        assert project.refused(wrong, blocks="stay").code == code

    def test_other_refusals(self, project):
        assert project.refused().code == "missing_key"
        assert project.refused([{"name": "A"}], csv_path="x").code \
            == "bad_argument"
        error = project.refused([{"name": "A", "bars": 1, "bpm": 120}],
                                song="T")
        assert error.code == "unknown_song" and "create" in str(error)
        assert project.refused([{"name": "A"}], create=True).code \
            == "song_exists"
        assert project.refused(song="T", create=True,
                               audio=__file__).code == "not_audio"
        assert project.refused([{"name": "A"}], audio_offset_s=1).code \
            == "no_audio"

    def test_a_locked_song(self, project):
        def lock(config):
            config.songs["S"].locked = True
            return True
        project.store.edit(project.path, project.revision, "", lock)
        assert project.refused([{"name": "A"}]).code == "song_locked"

    def test_a_new_song_is_in_the_setlist_and_can_be_undone(self, project):
        before = open(project.path, "rb").read()
        done = project.set([{"name": "Verse", "bars": 8, "bpm": 90}],
                           song="T", create=True)
        config = project.store.load(project.path).config
        assert config.songs["T"].timeline_data.lanes == []
        assert [e.song for e in config.setlist.entries][-1] == "T"
        assert done.new_problems == []      # a new song may be dark
        project.store.restore(project.path, done.revision, done.version)
        assert open(project.path, "rb").read() == before

    def test_the_measures_of_other_parts_go(self, project):
        def measured(config):
            config.songs["S"].analysis_cache = {"sections": [1, 2, 3]}
            return True
        project.store.edit(project.path, project.revision, "", measured)
        project.set([{"name": "C", "was": "A#1"}, {"name": "B"},
                     {"name": "A", "was": "A#2"}])
        assert project.song.analysis_cache
        project.set([{"name": "C"}, {"name": "B"},
                     {"name": "A"}, {"name": "D", "bars": 1}])
        assert not project.song.analysis_cache


class TestBlocks:
    def test_nothing_moves_nothing_is_asked(self, project):
        before = project.blocks()
        done = project.set([
            {"name": "Intro", "was": "A#1"}, {"name": "B"},
            {"name": "A", "was": "A#2"}, {"name": "End", "bars": 2}])
        assert project.blocks() == before
        assert [p.code for p in done.new_problems] == ["dark_part"]

    def test_the_caller_has_to_decide(self, project):
        error = project.refused([{"name": "A", "bars": 2}, {"name": "B"},
                                 {"name": "A"}])
        assert error.code == "blocks_need_a_decision"
        assert error.candidates == ["follow", "stay"]
        assert "4 effect blocks" in str(error)

    def test_stay(self, project):
        before = project.blocks()
        done = project.set([{"name": "B"}], blocks="stay")
        assert project.blocks() == before
        assert "3 reach past the end" in done.notes[0]
        assert "outside_song" in {p.code for p in done.new_problems}

    def test_follow_to_another_tempo_and_order(self, project):
        done = project.set([{"name": "B", "bpm": 60}, {"name": "A"},
                            {"name": "A"}], blocks="follow")
        assert project.blocks() == [
            (16.0, 24.0, 10.0), (0.0, 16.0, 20.0), (24.0, 32.0, 30.0)]
        # Half of it was in B, half in the second A: now apart.
        assert project.blocks(1) == [(8.0, 16.0, 255.0), (24.0, 28.0, 255.0)]
        assert "1 of them were split" in done.notes[0]

    def test_a_block_over_two_parts_stays_whole(self, project):
        project.set([{"name": "X", "bars": 2, "bpm": 120}, {"name": "A"},
                     {"name": "B"}, {"name": "A"}], blocks="follow")
        assert project.blocks(1) == [(16.0, 24.0, 255.0)]

    def test_nothing_is_deleted_quietly(self, project):
        parts = [{"name": "A"}, {"name": "A"}]
        error = project.refused(parts, blocks="follow")
        assert error.code == "would_delete"
        assert "L1.B2 B 1.1-5.1" in str(error)
        done = project.set(parts, blocks="follow", delete_blocks=True)
        assert project.blocks() == [(0.0, 8.0, 10.0), (8.0, 16.0, 30.0)]
        assert project.blocks(1) == [(8.0, 12.0, 255.0)]
        assert "1 were deleted" in done.notes[0]
        assert "1 of them lost" in done.notes[0]

    def test_a_shorter_part_cuts_and_says_so(self, project):
        done = project.set([{"name": "A"}, {"name": "B", "bars": 3},
                            {"name": "A"}], blocks="follow")
        assert project.blocks() == [
            (0.0, 8.0, 10.0), (8.0, 14.0, 20.0), (14.0, 22.0, 30.0)]
        assert "1 of them lost" in done.notes[0]
        assert done.new_problems == []

    def test_a_renamed_part_keeps_its_light(self, project):
        project.set([{"name": "A"}, {"name": "Drop", "was": "B", "bars": 8},
                     {"name": "A"}], blocks="follow")
        assert project.blocks() == [
            (0.0, 8.0, 10.0), (8.0, 16.0, 20.0), (24.0, 32.0, 30.0)]

    def test_what_lies_past_the_end_stays_past_it(self, project):
        def late(config):
            config.songs["S"].timeline_data.lanes[1].light_blocks = [
                _block(22, 26)]
            return True
        project.store.edit(project.path, project.revision, "", late)
        project.set([{"name": "A", "bars": 2}, {"name": "B"}, {"name": "A"}],
                    blocks="follow", delete_blocks=True)
        assert project.blocks(1) == [(18.0, 22.0, 255.0)]

    def test_fades_keep_their_beats(self, project):
        def fades(config):
            config.songs["S"].timeline_data.lanes[1].light_blocks = [
                _block(8, 16, ramp_in=2.0, ramp_out=1.0)]
            return True
        project.store.edit(project.path, project.revision, "", fades)
        project.set([{"name": "A"}, {"name": "B", "bpm": 60}, {"name": "A"}],
                    blocks="follow")
        block, = project.song.timeline_data.lanes[1].light_blocks
        dimmer, = block.dimmer_blocks
        assert (dimmer.ramp_in, dimmer.ramp_out) == pytest.approx((4.0, 2.0))

    def test_random_changes_there_and_back(self, tmp_path):
        """Parts that are moved, stretched and put back leave the same
        light. In a real show, frame by frame."""
        path = str(tmp_path / "d.lms")
        shutil.copy(DEMO, path)
        store = ProjectStore(str(tmp_path / "h"), str(tmp_path / "m"))
        config = store.load(path).config
        clock = SongClock(config.songs["Demo"])
        old = [{"name": part.name, "was": label, "bars": part.num_bars,
                "bpm": part.bpm}
               for label, part in clock.parts.items()]
        light = Sampler(config, "Demo").sample()

        def change(parts):
            song_structure(store, path, store.revision(path), "Demo",
                           parts=parts, blocks="follow",
                           audio_offset_s=0)
        change([{**one, "bpm": one["bpm"] * 1.5} for one in old]
               + [{"name": "More", "bars": 1}])
        change(old)
        again = Sampler(store.load(path).config, "Demo").sample()
        assert again.count == light.count
        for universe, frames in light.frames.items():
            # An edge can fall on the other side of a frame.
            differ = (frames != again.frames[universe]).any(axis=1).mean()
            assert differ < 0.02


class TestAudio:
    def test_it_is_copied_and_the_offset_becomes_a_part(self, project,
                                                        tmp_path):
        (tmp_path / "in").mkdir()
        audio = _wav(tmp_path / "in" / "a.wav", 27.0)
        assert project.refused(audio=audio).code == "missing_key"
        done = project.set(audio=audio, audio_offset_s=3.0, blocks="follow")
        assert os.listdir(tmp_path / "audiofiles") == ["a.wav"]
        song = project.song
        assert song.timeline_data.audio_file_path == "a.wav"
        clock = SongClock(song)
        assert clock.labels == [LEAD_IN, "A#1", "B", "A#2"]
        assert clock.bounds("A#1")[0] == pytest.approx(3.0)
        assert project.blocks()[0] == (3.0, 11.0, 10.0)
        assert "the parts last 27.00 s, the audio file 27.00 s" in done.notes
        # Said again it is no second one, and it can become another.
        assert not project.set(audio=audio, audio_offset_s=3.0).written
        project.set(audio=audio, audio_offset_s=1.0, blocks="follow")
        clock = SongClock(project.song)
        assert clock.labels == [LEAD_IN, "A#1", "B", "A#2"]
        assert clock.bounds("A#1")[0] == pytest.approx(1.0)

    @pytest.mark.parametrize("offset", [0, 3.0])
    def test_new_parts_start_where_the_old_ones_did(self, project, tmp_path,
                                                    offset):
        """Nobody has to be asked again for the audio that is there."""
        (tmp_path / "in").mkdir()
        audio = _wav(tmp_path / "in" / "a.wav", 27.0)
        project.set(audio=audio, audio_offset_s=offset, blocks="follow")
        lead_in = [LEAD_IN] if offset else []
        old = SongClock(project.song)
        for parts in (["A", "B", "A"], [*lead_in, "A", "B", "A"]):
            project.set([{"name": name} for name in parts]
                        + [{"name": "End", "bars": 1}], blocks="follow")
            clock = SongClock(project.song)
            assert clock.labels == [*lead_in, "A#1", "B", "A#2", "End"]
            assert clock.bounds("A#1") == pytest.approx(old.bounds("A#1"))
        # Another file can begin elsewhere.
        assert project.refused([{"name": "A"}], audio=audio).code \
            == "missing_key"

    @pytest.mark.parametrize("offset", [0.03, 0.7, 2.0, 61.5, 600])
    @pytest.mark.parametrize("bpm, signature", [
        (120.0, "4/4"), (400.0, "2/4"), (63.7, "7/8")])
    def test_any_offset(self, project, tmp_path, offset, bpm, signature):
        project.set([{"name": "V", "bars": 4, "bpm": bpm, "signature":
                      signature, "transition": "gradual"}],
                    song="T", create=True, audio=_wav(tmp_path / "x.wav"),
                    audio_offset_s=offset)
        song = project.store.load(project.path).config.songs["T"]
        start, end = SongClock(song).bounds("V")
        assert start == pytest.approx(offset, abs=1e-6)
        assert end - start == pytest.approx(SongClock(Song("", [_part(
            "V", 4, bpm, signature)])).duration)
        assert 1 <= song.parts[0].bpm <= 999

    def test_audio_that_starts_late_is_not_possible(self, project, tmp_path):
        error = project.refused(audio=_wav(tmp_path / "a.wav"),
                                audio_offset_s=-1.0)
        assert error.code == "not_possible"

    def test_no_copy_without_a_write(self, project, tmp_path):
        (tmp_path / "in").mkdir()
        audio = _wav(tmp_path / "in" / "a.wav")
        project.set(audio=audio, audio_offset_s=0, dry_run=True)
        assert not (tmp_path / "audiofiles").exists()
        # Refused at the last moment: another program writes the file.
        real = project.store._publish

        def late(path, *rest):
            with open(path, "ab") as file:
                file.write(b"\n# other\n")
            return real(path, *rest)
        project.store._publish = late
        with pytest.raises(AuthoringError):
            project.set(audio=audio, audio_offset_s=0)
        assert os.listdir(tmp_path / "audiofiles") == []

    def test_another_file_of_that_name_stays(self, project, tmp_path):
        (tmp_path / "audiofiles").mkdir()
        (tmp_path / "in").mkdir()
        _wav(tmp_path / "audiofiles" / "a.wav", 1)
        project.set(audio=_wav(tmp_path / "in" / "a.wav", 2),
                    audio_offset_s=0)
        assert project.song.timeline_data.audio_file_path == "a-2.wav"

    def test_what_is_no_audio(self, project, tmp_path):
        bad = tmp_path / "a.wav"
        bad.write_text("no")
        assert project.refused(audio=str(bad), audio_offset_s=0).code \
            == "audio_unreadable"


class TestCsv:
    def _csv(self, tmp_path, text):
        path = tmp_path / "s.csv"
        path.write_bytes(text)
        return str(path)

    HEAD = b"showpart,signature,bpm,num_bars,transition,color\n"

    def test_import(self, project, tmp_path):
        done = project.set(csv_path=self._csv(
            tmp_path, self.HEAD + b"click,4/4,90,1,instant,#ffffff\n"
            b"Refr\xc3\xa4n,2/4,90,19,gradual,\n"), song="T", create=True)
        assert done.parts[1].startswith("Refr\u00e4n: 19 bars 2/4, 90 BPM")

    def test_the_light_follows_the_new_grid(self, project, tmp_path):
        csv = self._csv(tmp_path, self.HEAD + b"A,4/4,60,4,instant,#ffffff\n"
                        b"B,4/4,120,4,instant,#ffffff\n"
                        b"A,4/4,120,4,instant,#ffffff\n")
        assert project.refused(csv_path=csv).code == "blocks_need_a_decision"
        project.set(csv_path=csv, blocks="follow")
        assert project.blocks()[0] == (0.0, 16.0, 10.0)

    @pytest.mark.parametrize("text, said", [
        (b"part,bars\nA,4\n", "showpart,signature"),
        (b"\xef\xbb\xbf" + HEAD + b"A,4/4,90,1,instant,#ffffff\n",
         "no column"),
        (HEAD, "no parts"), (b"", "no parts"),
        (HEAD + b"A,4/4,0,4,instant,#ffffff\n", "above 0"),
        (HEAD + b"A,4/4,90,x,instant,#ffffff\n", "cannot be read"),
        (HEAD + b"A,4/4,90\n", "cannot be read"),
        (HEAD + b"A,4/4,90,4,jump,#ffffff\n", "Line 2"),
        (HEAD + b"\xff\xfe,4/4,90,4,instant,#ffffff\n", "UTF-8")])
    def test_faults_are_named(self, project, tmp_path, text, said):
        error = project.refused(csv_path=self._csv(tmp_path, text))
        assert error.code in ("bad_csv", "bad_value") and said in str(error)
        assert str(tmp_path) not in str(error)


def test_random_parts_lose_nothing_unsaid(tmp_path):
    """Whatever the new parts are: every block is where its beats are, or
    the answer counts it."""
    rng = np.random.default_rng(1)
    for turn in range(25):
        folder = tmp_path / str(turn)
        folder.mkdir()
        project = Project(folder)
        names = ["A#1", "B", "A#2"]
        order = [names[i] for i in rng.permutation(3)[:rng.integers(1, 4)]]
        parts = [{"name": was[0], "was": was, "bars": int(rng.integers(1, 7)),
                  "bpm": float(rng.integers(60, 200))} for was in order]
        parts.insert(int(rng.integers(0, len(parts) + 1)),
                     {"name": "New", "bars": 1, "bpm": 100})
        old = {(b.start_time, b.colour_blocks[0].red)
               for b in project.song.timeline_data.lanes[0].light_blocks}
        done = project.set(parts, blocks="follow", delete_blocks=True)
        clock = SongClock(project.song)
        where = dict(zip(names, (10.0, 20.0, 30.0)))
        labels = clock.labels
        places = [label for label in labels if label != "New"]
        for was, label in zip(order, places):
            start, end = clock.bounds(label)
            block, = [b for b in project.blocks() if b[2] == where[was]]
            assert block[0] == pytest.approx(start, abs=2e-3)
            assert block[1] == pytest.approx(clock.at_beat(label, min(
                16, clock.beats_in(label))), abs=2e-3)
        gone = len(old) - len(order)
        assert len(project.blocks()) == len(order)
        assert ("deleted" in done.notes[0]) >= bool(gone)
