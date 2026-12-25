"""Faults in a project file are repaired or reported when it is opened
(utils/project_check.py)."""

import glob
import os

import pytest

from config.models import (ColourBlock, Configuration, DimmerBlock,
                           LightBlock, LightLane, MovementBlock, SetlistEntry)
from timeline.song_structure import SongStructure
from utils import show_io
from utils.project_check import check_project, repair_tempo, usable_tempo

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
PROJECTS = sorted(glob.glob(os.path.join(ROOT, "demos", "*", "*.lms"))
                  + glob.glob(os.path.join(ROOT, "tests", "fixtures", "*.lms"))
                  + glob.glob(os.path.join(ROOT, "tests", "fixtures",
                                           "*.yaml")))


@pytest.fixture
def config():
    return Configuration.load(
        os.path.join(ROOT, "demos", "shows", "club_band.lms"))


def _song(config):
    return next(iter(config.songs.values()))


def _with(config, dimmer=(), colour=(), movement=(), targets=None):
    lane = LightLane(
        name="Test lane",
        fixture_targets=targets or [next(iter(config.groups))],
        light_blocks=[LightBlock(
            start_time=0, end_time=4, effect_name="",
            dimmer_blocks=list(dimmer),
            colour_blocks=list(colour), movement_blocks=list(movement))])
    _song(config).timeline_data.lanes.append(lane)
    return check_project(config)


@pytest.mark.parametrize("path", PROJECTS, ids=os.path.basename)
def test_sound_projects_have_no_faults(path):
    assert check_project(Configuration.load(path)) == []


@pytest.mark.parametrize("blocks, words", [
    ({"dimmer": [DimmerBlock(0, 4, effect_type="nope")]}, "dimmer effect 'nope'"),
    ({"dimmer": [DimmerBlock(0, 4, intensity=9999)]}, "intensity outside"),
    ({"dimmer": [DimmerBlock(4, 4)]}, "never play"),
    ({"colour": [ColourBlock(0, 4, red=300)]}, "colour outside"),
    ({"colour": [ColourBlock(0, 4, look="nope")]}, "look 'nope'"),
    ({"movement": [MovementBlock(0, 4, effect_type="nope")]}, "movement 'nope'"),
    ({"movement": [MovementBlock(0, 4, target_spot_name="Gone")]}, "mark 'Gone'"),
    ({"movement": [MovementBlock(0, 4, target_plane_name="Gone")]}, "plane 'Gone'"),
    ({"targets": ["Gone"]}, "Group 'Gone'"),
    ({"targets": ["GROUP:99"]}, "index 99"),
])
def test_each_fault_is_named_once(config, blocks, words):
    if blocks.get("targets") == ["GROUP:99"]:
        blocks = {"targets": [f"{next(iter(config.groups))}:99"]}
    messages = _with(config, **blocks)
    assert len(messages) == 1 and words in messages[0]
    assert _song(config).name in messages[0]


def test_many_blocks_with_one_fault_are_one_message(config):
    messages = _with(config, dimmer=[
        DimmerBlock(t, t + 1, intensity=-1) for t in range(4)])
    assert len(messages) == 1 and "4 blocks" in messages[0]


def test_a_missing_mark_with_a_point_is_no_fault(config):
    """Morphed shows keep the name and aim at the point."""
    assert _with(config, movement=[MovementBlock(
        0, 4, target_spot_name="Gone", target_point=[0, 0, 0])]) == []


def test_names_of_songs_and_groups_that_are_gone(config):
    config.setlist.entries.append(SetlistEntry(song="Gone song"))
    config.fixtures[0].groups.append("Gone group")
    messages = check_project(config)
    assert len(messages) == 2
    assert any("Gone song" in m for m in messages)
    assert any("Gone group" in m for m in messages)


@pytest.mark.parametrize("bpm", [0, -3, None, "fast", float("nan"),
                                 float("inf")])
def test_a_tempo_nothing_can_use_becomes_the_default(config, bpm):
    song = _song(config)
    song.parts[0].bpm = bpm
    assert not usable_tempo(bpm)
    assert len(repair_tempo(song)) == 1 and song.parts[0].bpm == 120
    assert repair_tempo(song) == []


def test_loading_repairs_and_reports(config, tmp_path, monkeypatch):
    _song(config).parts[0].bpm = 0
    _with(config, dimmer=[DimmerBlock(0, 4, effect_type="nope")])
    path = str(tmp_path / "bad.lms")
    config.save(path)
    told = []
    monkeypatch.setattr("utils.user_warnings.warn",
                        lambda message, **k: told.append(message))
    song = _song(Configuration.load(path))
    assert any("tempo 0" in m for m in told)
    assert any("'nope'" in m for m in told)
    structure = SongStructure()
    structure.load_from_show_parts(song.parts)
    assert structure.get_total_duration() > 0


def test_a_check_that_fails_does_not_stop_the_load(config, tmp_path,
                                                   monkeypatch):
    path = str(tmp_path / "ok.lms")
    config.save(path)

    def broken(_config):
        raise TypeError("odd value")
    monkeypatch.setattr("utils.project_check.check_project", broken)
    assert Configuration.load(path).songs


def test_a_structure_csv_with_tempo_0_is_refused(tmp_path):
    path = tmp_path / "song.csv"
    path.write_text("showpart,signature,bpm,num_bars,transition,color\n"
                    "Intro,4/4,0,4,instant,#ffffff\n")
    with pytest.raises(ValueError, match="Intro"):
        show_io.read_show(str(path))
