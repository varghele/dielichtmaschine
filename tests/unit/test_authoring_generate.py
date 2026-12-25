"""The first draft by autogen: where it lands, what it says, and that it is
the same each time. The audio is measured for real, in the child."""

import copy
import os
import shutil
import wave

import numpy as np
import pytest

import autogen.spatial as spatial
from analysis.sampler import Sampler
from authoring.errors import AuthoringError
from authoring.generate import add_draft, check_request, make_draft
from authoring.project_store import ProjectStore
from authoring.song_time import SongClock
from config.models import (Configuration, DimmerBlock, LightBlock, LightLane,
                           ShowPart, Song, Spot, TimelineData)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
RIGS = os.path.join(ROOT, "demos", "rigs")
SONG = "S"


@pytest.fixture(scope="session")
def _made(tmp_path_factory):
    """A project with a song of 24 s, quiet, loud, quiet, and its draft."""
    pytest.importorskip("librosa")
    folder = tmp_path_factory.mktemp("draft")
    path = str(folder / "p.lms")
    config = Configuration.load(os.path.join(RIGS, "club_band.lms"))
    config.songs[SONG] = Song(SONG, [
        ShowPart(name, "#123456", "4/4", 120.0, 4, "instant")
        for name in ("Verse", "Chorus", "Verse")],
        timeline_data=TimelineData(audio_file_path="a.wav"))
    config.save(path)
    (folder / "audiofiles").mkdir()
    rate = 22050
    t = np.arange(24 * rate) / rate
    level = np.where((t >= 8) & (t < 16), 0.8, 0.1)
    sound = level * np.sign(np.sin(2 * np.pi * 220 * t)) * np.exp(
        -(t % 0.5) * 6)
    with wave.open(str(folder / "audiofiles" / "a.wav"), "wb") as file:
        file.setparams((1, 2, rate, 0, "NONE", ""))
        file.writeframes((sound * 30000).astype("<i2").tobytes())
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv("PYTHONHASHSEED", "0")
        draft = make_draft(path, ProjectStore().revision(path), SONG)
    return folder, draft


class Project:
    def __init__(self, made, folder):
        source, self.draft = made
        shutil.copytree(source, folder / "x")
        self.path = str(folder / "x" / "p.lms")
        self.store = ProjectStore(str(folder / "h"), str(folder / "m"))

    @property
    def revision(self):
        return self.store.revision(self.path)

    @property
    def config(self):
        return self.store.load(self.path).config

    def change(self, function):
        def change(config):
            function(config)
            return True
        self.store.edit(self.path, self.revision, "", change)

    def add(self, **more):
        return add_draft(self.store, self.path, self.revision, SONG,
                         self.draft, **more)

    def refused(self, **more):
        before = open(self.path, "rb").read()
        with pytest.raises(AuthoringError) as error:
            self.add(**more)
        assert open(self.path, "rb").read() == before
        return error.value


@pytest.fixture
def project(_made, tmp_path):
    return Project(_made, tmp_path)


def _spans(config, group):
    return [(round(b.start_time, 2), round(b.end_time, 2))
            for lane in config.songs[SONG].timeline_data.lanes
            if lane.fixture_targets == [group] for b in lane.light_blocks]


class TestDraft:
    def test_the_whole_song(self, project):
        done = project.add()
        config = project.config
        assert done.written and done.new_problems == []
        assert {lane.name for lane in config.songs[SONG].timeline_data.lanes
                } <= {f"Auto - {name}" for name in config.groups}
        assert [reason.split(":")[0] for reason in done.reasons] \
            == ["Verse#1", "Chorus", "Verse#2"]
        energy = [float(reason.split("energy ")[1].split(",")[0])
                  for reason in done.reasons]
        assert energy[1] == max(energy)
        # What it says a group does is what is in the file.
        for lane in config.songs[SONG].timeline_data.lanes:
            effect = lane.light_blocks[0].dimmer_blocks[0].effect_type
            assert any(f"{lane.fixture_targets[0]} {effect}" in reason
                       for reason in done.reasons)

    def test_marks_are_told_and_only_come_with_movement(self, project):
        done = project.add(groups=["Front PARs"])
        assert done.marks == [] and project.config.spots == {}
        dry = project.add(groups=["Movers"], dry_run=True)
        assert project.config.spots == {}
        done = project.add(groups=["Movers"])
        assert dry.marks == done.marks == ["Crowd at 0, -3, 0 m",
                                           "Stage at 0, 0, 0 m"]
        assert set(project.config.spots) == {"Crowd", "Stage"}
        assert done.new_problems == []

    def test_marks_of_the_user_stay_alone(self, project):
        project.change(lambda config: config.spots.update(
            Singer=Spot("Singer", 1, 1, 0)))
        project.draft = make_draft(project.path, project.revision, SONG)
        done = project.add()
        assert done.marks == [] and list(project.config.spots) == ["Singer"]
        assert any("no aim" in note for note in done.notes)

    def test_parts_and_groups_are_cut_out_of_the_whole(self, project):
        project.add(parts=["Chorus"], groups=["Movers"])
        chorus = _spans(project.config, "Movers")
        assert chorus and all(8 <= start and end <= 16
                              for start, end in chorus)
        assert _spans(project.config, "Front PARs") == []
        # The rest later gives the same as all at once, in the same lane.
        project.add(parts=["Verse#1", "Verse#2"], groups=["Movers"])
        in_steps = sorted(_spans(project.config, "Movers"))
        lanes = project.config.songs[SONG].timeline_data.lanes
        assert len(lanes) == 1
        project.add(replace=True)
        assert sorted(_spans(project.config, "Movers")) == in_steps

    def test_what_is_there_is_only_replaced_when_told(self, project):
        def light(config):
            config.songs[SONG].timeline_data.lanes = [
                LightLane(name, targets, light_blocks=[LightBlock(
                    4, 20, "", dimmer_blocks=[DimmerBlock(4, 20)])])
                for name, targets in (
                    ("mine", ["Movers:0"]), ("both", ["Movers", "Front PARs"]),
                    ("other", ["Front PARs"]))]
        project.change(light)
        error = project.refused(parts=["Chorus"], groups=["Movers"])
        assert error.code == "would_replace"
        assert "L1.B1, L2.B1." in str(error)
        done = project.add(parts=["Chorus"], groups=["Movers"], replace=True)
        mine, both, other, new = project.config.songs[
            SONG].timeline_data.lanes
        assert [(b.start_time, b.end_time) for b in mine.light_blocks] \
            == [(4, 8), (16, 20)]
        for lane in (both, other):      # lights others as well
            assert [(b.start_time, b.end_time) for b in lane.light_blocks] \
                == [(4, 20)]
        assert new.name == "Auto - Movers"
        assert any("L2 'both' also lights other groups" in note
                   for note in done.notes)
        # Where nothing is lit nothing has to be allowed.
        project.add(groups=["Back Wash"])

    def test_the_same_project_gives_the_same_file(self, project, tmp_path,
                                                  _made, monkeypatch):
        monkeypatch.setenv("PYTHONHASHSEED", "0")
        project.draft = make_draft(project.path, project.revision, SONG)
        (tmp_path / "2").mkdir()
        other = Project(_made, tmp_path / "2")
        assert project.draft == other.draft
        project.add()
        other.add()
        assert project.revision == other.revision

    def test_colours(self, project):
        project.draft = make_draft(project.path, project.revision, SONG,
                                   ["#ff0000", "#0000ff"])
        project.add()
        seen = {(c.red, c.green, c.blue)
                for lane in project.config.songs[SONG].timeline_data.lanes
                for b in lane.light_blocks for c in b.colour_blocks}
        assert seen <= {(255, 0, 0), (0, 0, 255)} and seen

    def test_audio_that_is_too_short_is_told(self, project):
        def longer(config):
            config.songs[SONG].parts.append(
                ShowPart("End", "#123456", "4/4", 120.0, 4, "instant"))
        project.change(longer)
        project.draft = make_draft(project.path, project.revision, SONG)
        assert any("ends at 24.00 s, before the end of End" in note
                   for note in project.add().notes)

    def test_a_project_that_was_written_meanwhile(self, project):
        with pytest.raises(AuthoringError) as error:
            make_draft(project.path, "0" * 64, SONG)
        assert error.value.code == "old_revision"
        old = project.revision
        project.change(lambda config: setattr(config, "stage_width", 11.0))
        with pytest.raises(AuthoringError) as error:
            add_draft(project.store, project.path, old, SONG, project.draft)
        assert error.value.code == "old_revision"

    @pytest.mark.parametrize("wrong, code", [
        ({"parts": ["Verse"]}, "ambiguous_part"),
        ({"groups": ["Mover"]}, "unknown_group"),
        ({"colours": ["red"]}, "bad_value"),
        ({"colours": ["#ff0000"] * 4}, "bad_value")])
    def test_wrong_questions(self, project, wrong, code):
        with pytest.raises(AuthoringError) as error:
            check_request(project.config, SONG, **{
                "parts": None, "groups": None, "colours": None, **wrong})
        assert error.value.code == code

    def test_a_song_that_is_not_ready(self, project):
        config = project.config
        config.songs[SONG].timeline_data.audio_file_path = None
        for change, code in (
                (lambda song: None, "no_audio"),
                (lambda song: song.parts.clear(), "no_parts"),
                (lambda song: setattr(song, "locked", True), "song_locked")):
            change(config.songs[SONG])
            with pytest.raises(AuthoringError) as error:
                check_request(config, SONG, None, None, None)
            assert error.value.code == code


class TestHeads:
    def _light(self, project, monkeypatch, calm):
        """(lanes as autogen made them or after, the config)."""
        from authoring import generate
        if not calm:
            monkeypatch.setattr(generate, "_calm_heads", lambda *_: None)
        project.draft = generate._draft({
            "project": project.path, "revision": project.revision,
            "song": SONG, "colours": []})
        project.add(replace=True)
        return project.config

    def test_they_can_follow(self, project, monkeypatch):
        from analysis.measures import analyze
        codes = []
        for calm in (True, False):
            with monkeypatch.context() as patch:
                config = self._light(project, patch, calm)
            report = analyze(config, SONG)
            codes.append("late_heads" in {
                one["code"] for one in report["findings"]})
            if calm:
                assert 0 < report["heads"]["Movers"]["max_deg_per_s"] <= 300
        assert codes == [False, True]

    def test_nothing_but_the_movement_is_another(self, project, monkeypatch):
        light = []
        for calm in (True, False):
            with monkeypatch.context() as patch:
                config = self._light(project, patch, calm)
            for lane in config.songs[SONG].timeline_data.lanes:
                for block in lane.light_blocks:
                    block.movement_blocks = []
            light.append(Sampler(config, SONG).sample().frames)
        for universe, frames in light[0].items():
            assert (frames == light[1][universe]).all()

    def test_heads_wait_in_the_dark_for_their_part(self):
        """A group that rests first is on its aim when it comes."""
        from authoring.generate import _calm_heads
        from config.models import MovementBlock
        config = Configuration.load(os.path.join(RIGS, "club_band.lms"))
        config.spots = {"Stage": Spot("Stage", 0, 0, 0)}
        config.songs[SONG] = Song(SONG, [
            ShowPart(name, "#123456", "4/4", 120.0, 4, "instant")
            for name in "ABC"])
        lane = LightLane("Auto - Movers", ["Movers"], light_blocks=[
            LightBlock(8 + at, 10 + at, "", dimmer_blocks=[
                DimmerBlock(8 + at, 10 + at)], movement_blocks=[
                MovementBlock(8 + at, 10 + at, effect_type="circle",
                              target_spot_name="Stage")]) for at in (0, 4)])
        _calm_heads(config, SONG, [lane])
        waits, plays = lane.light_blocks
        assert (waits.start_time, waits.end_time) == (0, 8)
        assert waits.movement_blocks and not waits.dimmer_blocks
        assert len(plays.dimmer_blocks) == 2
        assert [m.effect_type for m in plays.movement_blocks] \
            == ["static", "circle", "static"]

    def test_a_group_that_only_waits_gets_no_lane(self, project):
        project.draft = copy.deepcopy(project.draft)
        for lane in project.draft["lanes"]:
            for block in lane["blocks"]:
                block["dimmer_blocks"] = []
        done = project.add()
        assert not done.written and done.lanes == [] and done.marks == []


class TestMovementOfLampsThatCannotMove:
    """The type WASH stands for moving washes and for LED pars. Autogen
    took both for heads."""

    def test_only_heads_get_movement(self):
        config = Configuration.load(os.path.join(RIGS, "club_band.lms"))
        found = spatial.classify_fixture_groups(config)
        assert [name for name, one in found.items()
                if one.has_moving_heads] == ["Movers"]

    def test_an_unknown_definition_is_still_taken_by_its_type(self):
        config = Configuration.load(os.path.join(RIGS, "club_band.lms"))
        for fixture in config.groups["Back Wash"].fixtures:
            fixture.model = "No Such Lamp"
        found = spatial.classify_fixture_groups(config)
        assert found["Back Wash"].has_moving_heads

    @pytest.mark.parametrize("rig", ["club_band", "band_midsize",
                                     "theatre_static"])
    def test_the_light_is_the_same_as_before(self, rig, monkeypatch, _made):
        from autogen.generator import generate_show
        folder, _draft = _made

        def frames(can_tell):
            if not can_tell:
                monkeypatch.setattr(spatial, "_cannot_move",
                                    lambda fixtures: False)
            config = Configuration.load(os.path.join(RIGS, f"{rig}.lms"))
            song = Song(SONG, [ShowPart(name, "#123456", "4/4", 120.0, 4,
                                        "instant")
                               for name in ("Verse", "Chorus", "End")])
            config.songs[SONG] = song
            lanes, _report = generate_show(
                str(folder / "audiofiles" / "a.wav"),
                SongClock(song).structure, config)
            song.timeline_data = TimelineData(lanes)
            count = sum(len(b.movement_blocks) for lane in lanes
                        for b in lane.light_blocks)
            return count, Sampler(config, SONG).sample().frames
        now, light = frames(True)
        before, old = frames(False)
        assert now < before
        for universe in old:
            assert (light[universe] == old[universe]).all()
