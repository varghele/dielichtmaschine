"""Edits of a song in batches (docs/mcp-plan.md, stage 4): what the
operations do, what they refuse, and that a batch happens as a whole."""

import copy
import os
import pickle
import random
import re
import shutil
import subprocess
import sys

import pytest

from authoring.check import check_song
from authoring.difference import compare_projects, compare_songs, same
from authoring.edits import OPERATIONS, apply_operations, song_edit
from authoring.errors import AuthoringError
from authoring.handles import SUBLANES, resolve
from authoring.project_store import ProjectStore
from authoring.song_time import SongClock
from config.models import (ColourBlock, Configuration, DimmerBlock,
                           LightBlock, LightLane, ShowEffect, ShowPart, Song,
                           TimelineData)
from effects.dimmer_effects import DIMMER_REGISTRY
from riffs.riff_library import RiffLibrary

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(__file__)))
DEMO = os.path.join(ROOT, "demos", "shows", "club_band.lms")


def _part(name, bars=4, bpm=120.0, signature="4/4", transition="instant"):
    return ShowPart(name=name, color="#ffffff", signature=signature,
                    bpm=bpm, num_bars=bars, transition=transition)


def _block(start, end, **kinds):
    envelope = LightBlock(start, end, "")
    for kind, blocks in kinds.items():
        setattr(envelope, f"{kind}_blocks", list(blocks))
    return envelope


def _lane(*envelopes, name="Movers lane", targets=("Movers",)):
    return LightLane(name=name, fixture_targets=list(targets),
                     light_blocks=list(envelopes))


@pytest.fixture
def config():
    """Parts of 8, 8, 4 and 8 s; one lane with a wash and a hit."""
    config = Configuration.load(DEMO)
    config.songs = {"Song": Song(
        name="Song", parts=[_part("Verse"), _part("Chorus"),
                            _part("Break", 2), _part("Fast", 4, 240)],
        palette={"primary": [10, 20, 30], "accent": [200, 0, 0]},
        timeline_data=TimelineData(lanes=[_lane(
            _block(0, 8, dimmer=[DimmerBlock(0, 8, intensity=100)],
                   colour=[ColourBlock(0, 4, red=255),
                           ColourBlock(4, 8, blue=255)]),
            _block(10, 12, dimmer=[DimmerBlock(10, 12)]))]))}
    return config


def _lanes(config):
    return config.songs["Song"].timeline_data.lanes


def _find(config, handle):
    found = resolve(config.songs["Song"], handle)
    return found.block or found.envelope or found.lane


def _run(config, *operations):
    return apply_operations(config, "Song", list(operations))


def _times(config, lane=0):
    return [(round(b.start_time, 3), round(b.end_time, 3))
            for b in _lanes(config)[lane].light_blocks]


def _refused(config, *operations):
    before = pickle.dumps(config)
    with pytest.raises(AuthoringError) as error:
        _run(config, *operations)
    assert pickle.dumps(config) == before
    assert "Nothing was changed. Operation " in str(error.value)
    return error.value


class TestLanes:
    def test_a_new_lane_and_its_ref(self, config):
        applied = _run(
            config, {"op": "add_lane", "targets": ["Blinder", "Movers:1"],
                     "ref": "hits", "name": "Hits"},
            {"op": "add_block", "lane": "hits", "start": 0, "end": 2,
             "dimmer": {}},
            {"op": "add_lane", "targets": ["Blinder"], "before": "L1",
             "ref": "top"})
        assert applied.lanes == {"top": "L1", "hits": "L3"}
        assert [lane.name for lane in _lanes(config)] == [
            "Lane 3", "Movers lane", "Hits"]
        assert _lanes(config)[2].fixture_targets == ["Blinder", "Movers:1"]
        assert applied.old_of["L2.B1.C2"] == "L1.B1.C2"
        assert "L1" not in applied.old_of

    def test_change_and_remove(self, config):
        _run(config, {"op": "update_lane", "lane": "L1", "name": "A",
                      "targets": ["Blinder"], "muted": True, "solo": True})
        lane, = _lanes(config)
        assert (lane.name, lane.fixture_targets, lane.muted, lane.solo) \
            == ("A", ["Blinder"], True, True)
        _run(config, {"op": "remove_lane", "lane": "L1"})
        assert _lanes(config) == []

    @pytest.mark.parametrize("operation, code", [
        ({"op": "add_lane", "targets": ["Mover"]}, "unknown_group"),
        ({"op": "add_lane", "targets": ["Movers:99"]}, "unknown_target"),
        ({"op": "add_lane", "targets": []}, "bad_value"),
        ({"op": "add_lane", "targets": "Movers"}, "bad_value"),
        ({"op": "add_lane"}, "missing_key"),
        ({"op": "add_lane", "targets": ["Movers"], "ref": "L7"}, "bad_ref"),
        ({"op": "add_lane", "targets": ["Movers"], "colour": 1},
         "unknown_key"),
        ({"op": "update_lane", "lane": "L1"}, "missing_key"),
        ({"op": "update_lane", "lane": "L1", "muted": "yes"}, "bad_value"),
        ({"op": "update_lane", "lane": "L1", "name": " "}, "bad_value"),
        ({"op": "remove_lane", "lane": "L2"}, "unknown_handle"),
        ({"op": "remove_lane", "lane": "L1.B1"}, "not_a_lane"),
        ({"op": "remove_lane", "lane": None}, "bad_handle"),
    ])
    def test_refused(self, config, operation, code):
        assert _refused(config, operation).code == code


class TestBlocks:
    def test_a_block_with_places_and_defaults(self, config):
        _run(config, {
            "op": "add_block", "lane": "L1", "name": "Big",
            "start": {"part": "Chorus", "bar": 3}, "end": {"part": "Break"},
            "dimmer": [{"effect_type": "pulse",
                        "end": {"part": "Chorus", "bar": 4}},
                       {"start": {"part": "Chorus", "bar": 4},
                        "ramp_out": 0.5}],
            "colour": {"red": 200, "white": 10}, "movement": {}})
        block = _find(config, "L1.B3")
        assert (block.start_time, block.end_time, block.name) \
            == (12, 16, "Big")
        first, second = block.dimmer_blocks
        assert (first.effect_type, first.intensity, first.end_time) \
            == ("pulse", 255, 14)
        assert (second.start_time, second.ramp_out) == (14, 0.5)
        colour, = block.colour_blocks
        assert (colour.red, colour.green, colour.white) == (200, 0, 10)
        _run(config, {"op": "add_block", "lane": "L1", "start": 17,
                      "end": 18, "colour": {}})
        assert _find(config, "L1.B4.C1").green == 255   # white, as the app

    def test_into_a_block_that_is_there(self, config):
        _run(config, {"op": "add_block", "block": "L1.B2",
                      "movement": {"target_spot_name": "Stage"},
                      "special": {"start": 12, "end": 14, "gobo_index": 2}})
        block = _find(config, "L1.B2")
        assert (block.start_time, block.end_time) == (10, 14)
        assert (block.movement_blocks[0].start_time,
                block.movement_blocks[0].end_time) == (10, 12)
        assert block.modified

    def test_move_trim_and_stretch(self, config):
        _run(config, {"op": "update_block", "block": "L1.B1", "start": 20,
                      "name": "Late"},
             {"op": "update_block", "block": "L1.B2", "how": "stretch",
              "end": 14})
        assert _times(config) == [(20, 28), (10, 14)]
        assert [b.start_time for b in _find(config, "L1.B1").colour_blocks] \
            == [20, 24]
        assert _find(config, "L1.B1").name == "Late"
        _run(config, {"op": "update_block", "block": "L1.B1", "how": "trim",
                      "start": 21, "end": 23.5})
        block = _find(config, "L1.B1")
        assert (block.start_time, block.end_time) == (21, 23.5)
        assert len(block.colour_blocks) == 1        # the other was outside

    @pytest.mark.parametrize("start, end", [(12, 24), (0.5, 1), (1, 9)])
    def test_stretch_to_anywhere(self, config, start, end):
        _run(config, {"op": "update_block", "block": "L1.B2",
                      "how": "stretch", "start": start, "end": end})
        block = _find(config, "L1.B2.D1")
        assert (block.start_time, block.end_time) == (start, end)

    def test_fields_and_edges_of_one_block(self, config):
        _run(config,
             {"op": "update_block", "block": "L1.B1.D1", "start": 1,
              "end": 6, "set": {"intensity": 30, "effect_speed": 2,
                                "effect_type": "chase", "ramp_in": 2}},
             {"op": "update_block", "block": "L1.B1.C2", "start": 5})
        block = _find(config, "L1.B1")
        dimmer = block.dimmer_blocks[0]
        assert (dimmer.start_time, dimmer.end_time, dimmer.intensity,
                dimmer.effect_speed, dimmer.ramp_in) == (1, 6, 30, "2", 2)
        assert (block.colour_blocks[1].start_time, block.end_time) == (5, 9)
        assert block.start_time == 0

    def test_remove(self, config):
        applied = _run(config, {"op": "remove_block", "block": "L1.B1.C2"},
                       {"op": "remove_block", "block": "L1.B1.D1"},
                       {"op": "remove_block", "block": "L1.B2.D1"})
        assert _times(config) == [(0, 4)]
        assert "gone too" in applied.notes[0]
        _run(config, {"op": "remove_block", "block": "L1.B1"})
        assert _lanes(config)[0].light_blocks == []

    def test_handles_mean_the_song_before_the_batch(self, config):
        _run(config, {"op": "remove_block", "block": "L1.B1"},
             {"op": "update_block", "block": "L1.B2.D1",
              "set": {"intensity": 7}})
        assert _find(config, "L1.B1.D1").intensity == 7
        error = _refused(config, {"op": "remove_block", "block": "L1.B1"},
                         {"op": "update_block", "block": "L1.B1.D1",
                          "set": {"intensity": 8}})
        assert error.code == "removed_before"
        assert "Operation 2 (update_block)" in str(error)

    @pytest.mark.parametrize("change, code", [
        ({"set": {"intensty": 1}}, "unknown_dimmer_field"),
        ({"set": {"iris": 1}}, "not_offered"),
        ({"set": {"intensity": 256}}, "out_of_range"),
        ({"set": {"intensity": float("nan")}}, "bad_value"),
        ({"set": {"intensity": True}}, "bad_value"),
        ({"set": {"intensity": "9"}}, "bad_value"),
        ({"set": {"spread_blocks": 1.5}}, "bad_value"),
        ({"set": {"effect_type": "pulze"}}, "unknown_effect"),
        ({"set": {"effect_speed": 3}}, "bad_choice"),
        ({"set": {"ramp_in": 5, "ramp_out": 4}}, "out_of_range"),
        ({"set": {"crossfade": True}}, "no_effect"),
        ({"set": 3}, "bad_value"), ({"intensity": 3}, "unknown_key"),
        ({}, "missing_key"), ({"how": "trim", "start": 1}, "unknown_key"),
        ({"start": 5, "end": 5}, "bad_time"),
        ({"start": 5, "end": 4}, "bad_time"),
        ({"start": 99}, "outside_song"),
        ({"start": {"part": "Vers"}}, "unknown_part"),
    ])
    def test_refused_changes(self, config, change, code):
        assert _refused(config, {"op": "update_block", "block": "L1.B1.D1",
                                 **change}).code == code

    @pytest.mark.parametrize("operation, code", [
        ({"op": "update_block", "block": "L1.B1", "set": {"red": 1}},
         "not_a_block"),
        ({"op": "update_block", "block": "L1", "start": 1}, "not_a_block"),
        ({"op": "update_block", "block": "L1.B1", "end": 4}, "missing_key"),
        ({"op": "update_block", "block": "L1.B1", "end": 9, "how": "trim"},
         "bad_time"),
        ({"op": "update_block", "block": "L1.B1", "start": 1,
          "how": "cut"}, "bad_choice"),
        ({"op": "add_block", "lane": "L1", "start": 0, "end": 1},
         "missing_key"),
        ({"op": "add_block", "lane": "L1", "start": 0, "dimmer": {}},
         "missing_key"),
        ({"op": "add_block", "start": 0, "end": 1, "dimmer": {}},
         "missing_key"),
        ({"op": "add_block", "lane": "L1", "start": 0, "end": 0.01,
          "dimmer": {}}, "bad_time"),
        ({"op": "add_block", "lane": "L1", "start": 0, "end": 1,
          "dimmer": []}, "bad_value"),
        ({"op": "add_block", "lane": "L1", "start": 0, "end": 1,
          "special": [{}, {}]}, "special_overlap"),
        ({"op": "remove_block", "block": "L1"}, "not_a_block"),
        ({"op": "remove"}, "unknown_operation"), ("add_lane",
                                                  "bad_operation"),
    ])
    def test_refused_operations(self, config, operation, code):
        assert _refused(config, operation).code == code

    def test_all_faults_are_told_at_once(self, config):
        error = _refused(
            config, {"op": "add_lane", "targets": ["Movers"], "ref": "m"},
            {"op": "add_block", "lane": "m", "start": 0, "end": 1,
             "dimmer": {"effect_type": "pulze"}},
            {"op": "remove_block", "block": "L9"})
        assert "Operation 2 (add_block)" in str(error)
        assert "Operation 3 (remove_block)" in str(error)
        assert "pulse" in error.candidates

    def test_not_a_batch(self, config):
        for operations in ([], None, {}, [{}] * 201):
            with pytest.raises(AuthoringError) as error:
                apply_operations(config, "Song", operations)
            assert error.value.code == "bad_operations"

    def test_songs_that_cannot_be_edited(self, config):
        song = config.songs["Song"]
        remove = [{"op": "remove_lane", "lane": "L1"}]
        song.locked = True
        with pytest.raises(AuthoringError) as error:
            apply_operations(config, "Song", remove)
        assert error.value.code == "song_locked"
        config.songs["Old"] = Song(
            name="Old", parts=song.parts, effects=[
                ShowEffect("Verse", "Movers", "x", "1", "#fff")])
        config.songs["Empty"] = Song(name="Empty")
        for name, code in (("Old", "old_song"), ("Empty", "no_parts"),
                           ("Sonk", "unknown_song")):
            with pytest.raises(AuthoringError) as error:
                apply_operations(config, name, remove)
            assert error.value.code == code
        # One without a timeline gets it with its first lane.
        config.songs["New"] = Song(name="New", parts=song.parts)
        apply_operations(config, "New",
                         [{"op": "add_lane", "targets": ["Movers"]}])
        assert len(config.songs["New"].timeline_data.lanes) == 1


class TestManyBlocks:
    def _levels(self, config):
        return [block.intensity for envelope in _lanes(config)[0].light_blocks
                for block in envelope.dimmer_blocks]

    def test_all_that_begin_there(self, config):
        assert self._levels(config) == [100, 255]
        _run(config, {"op": "update_blocks", "kind": "dimmer",
                      "part": "Chorus", "scale": {"intensity": 0.5}})
        assert self._levels(config)[0] == 100
        assert self._levels(config)[1] == pytest.approx(127.5, abs=1)
        _run(config, {"op": "update_blocks", "kind": "dimmer",
                      "set": {"intensity": 7}})
        assert self._levels(config) == [7, 7]

    def test_the_answer_says_what_it_left(self, config):
        applied = _run(config, {
            "op": "update_blocks", "kind": "dimmer", "start": 4, "end": 12,
            "scale": {"intensity": 9}})
        assert self._levels(config) == [100, 255]
        text = " ".join(applied.notes)
        assert "1 dimmer blocks" in text
        assert "1 values would leave their range" in text
        assert "1 blocks reach in from before" in text

    def test_only_some_lanes_by_name(self, config):
        _run(config, {"op": "add_lane", "targets": ["Blinder"], "ref": "b",
                      "name": "Hits"},
             {"op": "add_block", "lane": "b", "start": 0, "end": 1,
              "dimmer": {"intensity": 50}})
        _run(config, {"op": "update_blocks", "kind": "dimmer",
                      "lanes": ["Hits"], "set": {"intensity": 60}})
        assert self._levels(config) == [100, 255]
        assert _find(config, "L2.B1.D1").intensity == 60

    def test_two_lanes_of_one_name(self, config):
        _run(config, {"op": "add_lane", "targets": ["Blinder"],
                      "name": "Movers lane"})
        error = _refused(config, {"op": "remove_lane",
                                  "lane": "Movers lane"})
        assert (error.code, error.candidates) == ("bad_handle", ["L1", "L2"])

    @pytest.mark.parametrize("change, code", [
        ({"kind": "dimmer"}, "missing_key"),
        ({"kind": "dimmer", "scale": {"effect_type": 2}}, "bad_value"),
        ({"kind": "dimmer", "scale": {"intensity": -1}}, "out_of_range"),
        ({"kind": "dimmer", "scale": {"intensity": 2},
          "set": {"intensity": 2}}, "bad_value"),
        ({"kind": "movement", "set": {"pan": 3}}, "nothing_to_change"),
        ({"kind": "dimmer", "start": 3, "set": {"intensity": 2}},
         "missing_key")])
    def test_refused(self, config, change, code):
        assert _refused(config, {"op": "update_blocks", **change}).code == code


class TestWords:
    """Of the differences."""
    def _many(self, config):
        _run(config, *[{"op": "add_block", "lane": "L1", "start": at,
                        "end": at + 0.5, "dimmer": {"intensity": 100}}
                       for at in (13, 14, 15, 16, 17)])
        return copy.deepcopy(config.songs["Song"])

    def test_equal_changes_are_one_line(self, config):
        before = self._many(config)
        _run(config, {"op": "update_blocks", "kind": "dimmer", "start": 13,
                      "end": 20, "scale": {"intensity": 0.5}})
        line, = compare_songs(before, config.songs["Song"])
        assert line.startswith("changed 5 blocks alike (L1.B3, L1.B4, ")
        assert line.endswith("D1 intensity 100 -> 50")
        assert len(compare_songs(before, config.songs["Song"],
                                 shown=None)) == 5

    def test_many_removed_are_one_line(self, config):
        before = self._many(config)
        _run(config, {"op": "clear_range", "start": 12.5, "end": 20})
        line, = compare_songs(before, config.songs["Song"])
        assert line.startswith("removed 5 blocks between ")
        assert "L1.B3, L1.B4" in line

    def test_a_new_block_is_added_not_moved(self, config):
        """Even when one that looks like it goes at the same time."""
        before = copy.deepcopy(config.songs["Song"])
        applied = _run(config, {"op": "remove_block", "block": "L1.B2"}, {
            "op": "add_block", "lane": "L1", "start": 20, "end": 22,
            "dimmer": {}})
        lines = compare_songs(before, config.songs["Song"],
                              old_of=applied.old_of)
        assert [line.split()[0] for line in lines] == ["removed", "added"]

    def test_no_change_that_looks_like_none(self, config):
        before = copy.deepcopy(config.songs["Song"])
        block = _find(config, "L1.B1.D1")
        block.ramp_in = block.ramp_in + 1e-6
        block.intensity = 90
        line, = compare_songs(before, config.songs["Song"])
        assert "ramp_in" not in line and "intensity 100 -> 90" in line


class TestBrightness:
    def test_of_the_parts_that_changed(self, config):
        from analysis.glance import brightness_moved
        before = copy.deepcopy(config.songs["Song"])
        assert brightness_moved(config, "Song", before) == []
        _run(config, {"op": "update_blocks", "kind": "dimmer",
                      "part": "Verse", "scale": {"intensity": 0.25}})
        (part, was, now), = brightness_moved(config, "Song", before)
        assert part == "Verse" and 0 < now < was / 2
        # A part without light, and the light on its own lamps.
        _run(config, {"op": "clear_range", "part": "Verse"})
        (part, _was, now), = brightness_moved(config, "Song", before)
        assert now == 0

    def test_near_the_numbers_of_the_analysis(self):
        from analysis.glance import brightness_moved
        from analysis.measures import analyze
        config = Configuration.load(DEMO)
        song = next(iter(config.songs))
        empty = copy.deepcopy(config.songs[song])
        for lane in empty.timeline_data.lanes:
            lane.light_blocks = []
        exact = {part["part"]: part["rig"]["brightness"]
                 for part in analyze(config, song)["parts"]}
        moved = brightness_moved(config, song, empty)
        assert len(moved) == len(exact)
        for part, was, now in moved:
            assert was == 0 and now == pytest.approx(exact[part], abs=0.05)


class TestFieldsThatDecideAboutOthers:
    def _set(self, config, handle="L1.B1.C1", **fields):
        _run(config, {"op": "update_block", "block": handle, "set": fields})
        return _find(config, handle)

    def test_a_role_brings_its_colour(self, config):
        block = self._set(config, palette_role="primary", white=5)
        assert (block.red, block.green, block.blue, block.white) \
            == (10, 20, 30, 5)
        error = _refused(config, {"op": "update_block", "block": "L1.B1.C1",
                                  "set": {"red": 1}})
        assert error.code == "no_effect" and "primary" in str(error)
        block = self._set(config, palette_role="", red=1)
        assert (block.red, block.green, block.palette_role) == (1, 20, "")
        assert _refused(config, {
            "op": "update_block", "block": "L1.B1.C1",
            "set": {"palette_role": "third"}}).code == "unknown_palette_role"

    def test_a_look_and_what_belongs_to_it(self, config):
        block = self._set(config, look="wave", second_role="accent",
                          effect_speed="2")
        assert block.second_color == [200, 0, 0]
        block = self._set(config, look="text", look_text="HI")
        assert (block.look_text, block.effect_speed) == ("HI", "2")
        block = self._set(config, look="")
        assert (block.look_text, block.effect_speed, block.second_color,
                block.second_role) == ("", "1", None, "")

    @pytest.mark.parametrize("fields, code", [
        ({"look_text": "HI"}, "no_effect"),
        ({"effect_speed": "2"}, "no_effect"),
        ({"second_color": [1, 2, 3]}, "no_effect"),
        ({"look": "wave", "look_drift": True}, "no_effect"),
        ({"look": "wave", "second_color": [1, 2]}, "bad_value"),
        ({"look": "text"}, "missing_key"), ({"look": "picture"},
                                            "not_offered"),
        ({"look": "wawe"}, "unknown_look"),
        ({"color_wheel_position": 9}, "no_effect"),
    ])
    def test_colour_fields_that_would_do_nothing(self, config, fields, code):
        assert _refused(config, {"op": "update_block", "block": "L1.B1.C1",
                                 "set": fields}).code == code

    def test_wheel(self, config):
        block = self._set(config, color_mode="Wheel", color_wheel_position=9)
        assert (block.color_mode, block.color_wheel_position) == ("Wheel", 9)
        assert self._set(config, red=9).color_mode == "RGB"

    def test_one_aim_replaces_the_other(self, config):
        _run(config, {"op": "add_block", "block": "L1.B1",
                      "movement": {"target_spot_name": "Stage"}})
        block = self._set(config, "L1.B1.M1", target_plane_name="Floor")
        assert (block.target_spot_name, block.target_plane_name) \
            == (None, "Floor")
        block = self._set(config, "L1.B1.M1", target_point=[1, 2, 0])
        assert (block.target_plane_name, block.target_point) \
            == (None, [1, 2, 0])
        for fields, code in (
                ({"pan": 3}, "no_effect"),
                ({"target_plane_name": "Floor",
                  "target_spot_name": "Stage"}, "no_effect"),
                ({"target_spot_name": "Stag"}, "unknown_mark"),
                ({"target_plane_name": "Roof"}, "unknown_plane"),
                ({"target_point": [1, 2]}, "bad_value"),
                ({"pan_min": 200, "pan_max": 100}, "out_of_range")):
            assert _refused(config, {
                "op": "update_block", "block": "L1.B1.M1",
                "set": fields}).code == code, fields
        block = self._set(config, "L1.B1.M1", target_point=None, pan=3)
        assert (block.target_point, block.pan) == (None, 3)


class TestOverlaps:
    ADD = {"op": "add_block", "lane": "L1", "start": 6, "end": 9}

    def test_a_new_overlap_crossfades(self, config):
        _run(config, {**self.ADD, "dimmer": {}})
        assert _find(config, "L1.B3.D1").crossfade
        assert check_song(config, "Song")[0].code != "overlap"

    def test_a_cut_that_is_wanted_and_an_old_one_stay(self, config):
        _run(config, {**self.ADD, "dimmer": {"crossfade": False}})
        assert not _find(config, "L1.B3.D1").crossfade
        _run(config, {"op": "update_block", "block": "L1.B3.D1",
                      "set": {"intensity": 9}})
        assert not _find(config, "L1.B3.D1").crossfade
        _run(config, {"op": "update_block", "block": "L1.B3.D1",
                      "set": {"crossfade": True}})
        assert _find(config, "L1.B3.D1").crossfade

    def test_only_the_end_of_the_batch_counts(self, config):
        """Moved over the wash and on again: no flag is left."""
        _run(config, {"op": "update_block", "block": "L1.B2", "start": 7},
             {"op": "update_block", "block": "L1.B2", "start": 13})
        assert not _find(config, "L1.B2.D1").crossfade

    def test_blocks_that_touch_do_not_overlap(self, config):
        """A file keeps six decimals, so an edge read from it is not quite
        where the bar is."""
        song = config.songs["Song"]
        song.parts[0].bpm = 97.3
        clock = SongClock(song)
        end = clock.seconds({"part": "Verse", "bar": 3})
        block = _find(config, "L1.B1")
        block.colour_blocks = []
        block.end_time = block.dimmer_blocks[0].end_time \
            = round(end, 6) + 1e-6
        _run(config, {"op": "add_block", "lane": "L1",
                      "start": {"part": "Verse", "bar": 3},
                      "end": {"part": "Verse", "bar": 4}, "dimmer": {}})
        new = _find(config, "L1.B3.D1")
        assert not new.crossfade
        assert new.start_time == block.end_time


class TestRiffs:
    RIFF = "loops/pulse_4bar"

    def test_replace_has_to_be_said(self, config):
        insert = {"op": "insert_riff", "lane": "L1", "riff": self.RIFF,
                  "at": {"part": "Chorus"}}
        error = _refused(config, insert)
        assert error.code == "would_replace" and "L1.B2" in str(error)
        assert "L1.B1" not in str(error)            # it only touches
        _run(config, {**insert, "replace": True})
        assert _times(config) == [(0, 8), (8, 16)]
        assert _find(config, "L1.B2").riff_source == self.RIFF

    def test_a_riff_follows_the_tempo(self, config):
        _run(config, {"op": "insert_riff", "lane": "L1", "riff": self.RIFF,
                      "at": {"part": "Fast"}})
        assert _times(config)[-1] == (20, 24)

    def test_refused(self, config):
        insert = {"op": "insert_riff", "lane": "L1", "at": 0}
        assert _refused(config, {**insert, "riff": "loops/pulse_4bars"}
                        ).candidates[0] == self.RIFF
        library = RiffLibrary()
        riff = library.riffs[self.RIFF]
        riff.fixture_types = ["laser"]
        with pytest.raises(AuthoringError) as error:
            apply_operations(config, "Song", [
                {**insert, "riff": self.RIFF, "at": 20}], library)
        assert error.value.code == "riff_does_not_fit"


class TestParts:
    def _copy(self, config, source, target, **more):
        return _run(config, {"op": "copy_part", "from": source, "to": target,
                             **more})

    def test_same_length(self, config):
        _run(config, {"op": "remove_block", "block": "L1.B2"})
        self._copy(config, "Verse", "Chorus")
        assert _times(config) == [(0, 8), (8, 16)]
        assert [(b.start_time, b.end_time) for b
                in _find(config, "L1.B2").colour_blocks] \
            == [(8, 12), (12, 16)]

    def test_twice_the_tempo(self, config):
        _run(config, {"op": "update_block", "block": "L1.B1.D1",
                      "set": {"ramp_in": 2, "ramp_out": 1}})
        self._copy(config, "Verse", "Fast")
        dimmer = _find(config, "L1.B3.D1")
        assert (dimmer.start_time, dimmer.end_time, dimmer.ramp_in,
                dimmer.ramp_out) == pytest.approx((20, 24, 1, 0.5))

    def test_a_shorter_and_a_longer_part(self, config):
        applied = self._copy(config, "Verse", "Break")
        assert _times(config)[-1] == (16, 20)
        assert len(_find(config, "L1.B3").colour_blocks) == 1
        assert "cut off" in applied.notes[0]
        applied = self._copy(config, "Break", "Fast")
        assert _times(config)[-1] == (20, 22)
        assert "nothing was copied to it after Fast 3.1" in applied.notes[0]

    def test_only_what_is_in_the_part(self, config):
        """A block over the border comes along up to the border."""
        _run(config, {"op": "update_block", "block": "L1.B2", "start": 7})
        self._copy(config, "Chorus", "Break")
        assert _times(config)[2:] == [(16, 17)]

    def test_a_gliding_tempo_keeps_the_bars(self, config):
        config.songs["Song"].parts[3] = _part("Fast", 4, 240,
                                              transition="gradual")
        self._copy(config, "Verse", "Fast")
        clock = SongClock(config.songs["Song"])
        second = _find(config, "L1.B3.C2")
        assert second.start_time == pytest.approx(
            clock.seconds({"part": "Fast", "bar": 3}))
        assert second.end_time == pytest.approx(clock.duration)

    def test_what_is_there_has_to_be_replaced(self, config):
        error = _refused(config, {"op": "copy_part", "from": "Verse",
                                  "to": "Chorus"})
        assert error.code == "would_replace" and "L1.B2" in str(error)
        self._copy(config, "Verse", "Chorus", replace=True)
        assert _times(config) == [(0, 8), (8, 16)]

    @pytest.mark.parametrize("change, code", [
        ({"to": "Verse"}, "bad_value"), ({"to": "Solo"}, "unknown_part"),
        ({"from": "Break"}, "nothing_to_copy"),
        ({"lanes": ["L4"]}, "unknown_handle"), ({"lanes": []}, "bad_value"),
        ({"replace": 1}, "bad_value"), ({"from": 3}, "bad_value")])
    def test_refused(self, config, change, code):
        assert _refused(config, {"op": "copy_part", "from": "Verse",
                                 "to": "Fast", **change}).code == code

    def test_clear_cuts_a_hole(self, config):
        applied = _run(config, {"op": "clear_range", "start": 3, "end": 11})
        assert _times(config) == [(0, 3), (11, 12)]
        assert "0 effect blocks removed, 2 cut" in applied.notes[0]
        _run(config, {"op": "clear_range", "start": 1, "end": 2})
        assert _times(config) == [(0, 1), (2, 3), (11, 12)]
        applied = _run(config, {"op": "clear_range", "part": "Fast"})
        assert "nothing to clear" in applied.notes[0]

    def test_clear_some_lanes(self, config):
        _run(config, {"op": "add_lane", "targets": ["Blinder"], "ref": "b"},
             {"op": "add_block", "lane": "b", "start": 0, "end": 4,
              "dimmer": {}},
             {"op": "clear_range", "part": "Verse", "lanes": ["L1"]})
        assert _times(config) == [(10, 12)]
        assert _times(config, 1) == [(0, 4)]
        assert _refused(config, {"op": "clear_range", "part": "Verse",
                                 "start": 1}).code == "unknown_key"
        assert _refused(config, {"op": "clear_range"}).code == "missing_key"


# -- in a file ----------------------------------------------------------------

@pytest.fixture
def path(config, tmp_path):
    config.save(str(tmp_path / "show.lms"))
    return str(tmp_path / "show.lms")


@pytest.fixture
def store(tmp_path):
    return ProjectStore(str(tmp_path / "history"), str(tmp_path / "markers"))


def _bytes(path):
    with open(path, "rb") as file:
        return file.read()


class TestSongEdit:
    def test_the_answer_comes_from_the_file(self, store, path):
        done = song_edit(store, path, store.revision(path), "Song", [
            {"op": "update_block", "block": "L1.B1.D1",
             "set": {"intensity": 120}},
            {"op": "update_block", "block": "L1.B2", "start": 12},
            {"op": "remove_block", "block": "L1.B1.C2"},
            {"op": "add_lane", "targets": ["Blinder"], "ref": "b"},
            {"op": "add_block", "lane": "b", "start": 0, "end": 1,
             "colour": {"red": 9}}])
        assert (done.written, done.version, done.lanes) \
            == (True, 1, {"b": "L2"})
        assert done.revision == store.revision(path)
        text = "\n".join(done.changes)
        assert "changed L1.B1 Verse 1.1-5.1: D1 intensity 100 -> 120; " \
            "removed C2 #0000ff @Verse 3.1-5.1" in text
        assert "changed L1.B2 Chorus 3.1-4.1: moved here from " \
            "Chorus 2.1-3.1" in text
        assert "added lane L2 'Lane 2' -> Blinder" in text
        assert "added L2.B1 Verse 1.1-1.3: C1 #090000" in text
        problem, = [p for p in done.new_problems if p.code == "dark_colour"]
        assert problem.handles == ["L2.B1.C1"]
        assert store.history(path)[0].description == \
            "Song: 2 update_block, remove_block, add_lane, add_block"

    def test_only_new_problems(self, store, path):
        def edit(*operations):
            return song_edit(store, path, store.revision(path), "Song",
                             list(operations)).new_problems
        dark = {"op": "add_block", "lane": "L1", "start": 17, "end": 18,
                "colour": {}}
        assert [str(p) for p in edit(dark)] == [
            "warning dark_colour: colour without a dimmer block at that "
            "time stays dark [L1.B3.C1]"]
        assert edit({"op": "update_lane", "lane": "L1", "name": "X"}) == []
        # The old one has another handle now, and is still the old one.
        assert edit({"op": "remove_block", "block": "L1.B1.D1"},
                    {"op": "remove_block", "block": "L1.B1.C1"},
                    {"op": "remove_block", "block": "L1.B1.C2"},
                    )[0].code == "dark_part"
        assert [p.handles for p in edit(
            {**dark, "start": 20, "end": 21})] == [["L1.B3.C1"]]

    def test_dry_run_says_the_same(self, store, path):
        before = _bytes(path)
        operations = [{"op": "copy_part", "from": "Verse", "to": "Break"}]
        dry = song_edit(store, path, store.revision(path), "Song",
                        operations, dry_run=True)
        assert not dry.written and _bytes(path) == before
        assert store.history(path) == []
        wet = song_edit(store, path, dry.revision, "Song", operations,
                        note="break like the verse")
        assert wet.written and wet.changes == dry.changes != []
        assert wet.notes == dry.notes
        assert store.history(path)[0].description == "break like the verse"

    def test_no_change_is_no_version(self, store, path):
        before = _bytes(path)
        done = song_edit(store, path, store.revision(path), "Song", [
            {"op": "update_block", "block": "L1.B1.D1",
             "set": {"intensity": 100}}])
        assert not done.written and done.changes == []
        assert _bytes(path) == before and store.history(path) == []

    def test_restore_brings_back_the_bytes(self, store, path):
        before = _bytes(path)
        done = song_edit(store, path, store.revision(path), "Song",
                         [{"op": "remove_lane", "lane": "L1"}])
        assert _bytes(path) != before
        store.restore(path, done.revision, done.version)
        assert _bytes(path) == before

    def test_compare_two_versions(self, store, path):
        done = song_edit(store, path, store.revision(path), "Song",
                         [{"op": "remove_lane", "lane": "L1"}])
        old, new = store.load_version(path, done.version), store.load(path)
        assert compare_projects(old, new.config) == [
            "'Song': removed lane L1 'Movers lane' with 2 blocks"]
        assert compare_projects(old, old) == []
        new.config.songs["B"] = new.config.songs.pop("Song")
        new.config.stage_width = 3.0
        assert compare_projects(old, new.config) == [
            "added song 'B'", "removed song 'Song'",
            "outside of the songs: stage width"]

    def test_another_order_of_the_lanes_is_a_difference(self, store, path):
        """The lower one wins."""
        song_edit(store, path, store.revision(path), "Song",
                  [{"op": "add_lane", "targets": ["Movers"]}])
        old, new = store.load(path).config, store.load(path).config
        song = new.songs["Song"]
        song.timeline_data.lanes.reverse()
        assert compare_songs(old.songs["Song"], song) == [
            "the lanes have another order: "
            + ", ".join(lane.name for lane in song.timeline_data.lanes)]

    def test_a_file_in_an_older_format_is_named(self, store, path):
        with open(path, encoding="utf-8") as file:
            text = file.read()
        assert "\nschema_version: " in "\n" + text
        with open(path, "w", encoding="utf-8") as file:
            file.write(re.sub(r"(?m)^schema_version: .*\n", "", text))
        for dry_run in (True, False):
            done = song_edit(store, path, store.revision(path), "Song",
                             [{"op": "remove_lane", "lane": "L1"}], dry_run)
            assert [n for n in done.notes if "format 0" in n] \
                == ([] if dry_run else done.notes[-1:])
        done = song_edit(store, path, done.revision, "Song",
                         [{"op": "add_lane", "targets": ["Movers"]}])
        assert done.written and done.notes == []

    def test_without_qt(self, path, tmp_path):
        code = f"""
import sys
sys.modules["PyQt6"] = None
from authoring.edits import song_edit
from authoring.project_store import ProjectStore
store = ProjectStore({str(tmp_path / "h")!r}, {str(tmp_path / "m")!r})
path = {path!r}
done = song_edit(store, path, store.revision(path), "Song", [
    {{"op": "insert_riff", "lane": "L1", "riff": "loops/pulse_4bar",
     "at": 0, "replace": True}}])
store.restore(path, done.revision, done.version)
store.open_windows(path)
assert not {{"moderngl", "pygame", "sounddevice"}} & set(sys.modules)
"""
        done = subprocess.run([sys.executable, "-c", code], cwd=ROOT,
                              capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        assert done.stdout == ""


# -- by chance ----------------------------------------------------------------

def _random_operation(rng, song, riffs):
    """Often sound, often not."""
    handles = [name for number, lane in enumerate(
        song.timeline_data.lanes, 1) for name in [f"L{number}"] + [
        f"L{number}.B{i}{rest}" for i, block in enumerate(
            lane.light_blocks, 1) for rest in [""] + [
            f".{letter}{n}" for letter, (attr, _k) in SUBLANES.items()
            for n in range(1, len(getattr(block, attr)) + 1)]]]
    lanes = [h for h in handles if "." not in h] + ["new"]
    envelopes = [h for h in handles if h.count(".") == 1] or ["L1.B1"]
    inner = [h for h in handles if h.count(".") == 2] or ["L1.B1.D1"]
    clock = SongClock(song)

    def time():
        if rng.random() < 0.5:
            return rng.uniform(0, clock.duration)
        label = rng.choice(clock.labels)
        return {"part": label, "bar": rng.randint(
            1, clock.part(label).num_bars), "beat": rng.choice([1, 1, 2.5])}

    def fields(kind):
        return rng.choice({
            "dimmer": [{}, {"intensity": rng.randint(0, 260)},
                       {"effect_type": rng.choice(list(DIMMER_REGISTRY))},
                       {"ramp_in": rng.uniform(0, 2)}, {"crossfade": False}],
            "colour": [{}, {"red": 200}, {"look": "wave"},
                       {"palette_role": "primary"}, {"look_text": "x"}],
            "movement": [{}, {"target_spot_name": "Stage"}, {"pan": 20},
                         {"target_plane_name": "Floor"}],
            "special": [{}, {"zoom": 3}]}[kind])
    name = rng.choice(list(OPERATIONS))
    operation = {"op": name}
    if name == "add_lane":
        operation["targets"] = [rng.choice(["Movers", "Blinder", "Movers:0"])]
    elif name == "update_lane":
        operation.update(lane=rng.choice(lanes), muted=rng.random() < 0.5)
    elif name == "remove_lane":
        operation["lane"] = rng.choice(lanes)
    elif name == "add_block":
        start = rng.uniform(0, clock.duration - 1)
        kinds = rng.sample(["dimmer", "colour", "movement", "special"], 2)
        operation.update({kind: fields(kind) for kind in kinds})
        if rng.random() < 0.3:
            operation["block"] = rng.choice(envelopes)
        else:
            operation.update(lane=rng.choice(lanes), start=start,
                             end=rng.uniform(start + 0.2, clock.duration))
    elif name == "update_block":
        if rng.random() < 0.5:
            operation.update(block=rng.choice(envelopes), start=time())
            if rng.random() < 0.6:
                operation.update(how=rng.choice(["trim", "stretch"]))
        else:
            operation["block"] = handle = rng.choice(inner)
            kind = SUBLANES[handle.rsplit(".", 1)[1][0]][1]
            operation["set"] = fields(kind)
            if rng.random() < 0.4:
                operation["end"] = time()
    elif name == "remove_block":
        operation["block"] = rng.choice(envelopes + inner)
    elif name == "update_blocks":
        kind = rng.choice(["dimmer", "colour"])
        operation.update(kind=kind, set=fields(kind))
        if rng.random() < 0.5:
            operation["part"] = rng.choice(clock.labels)
    elif name == "insert_riff":
        operation.update(lane=rng.choice(lanes), at=time(),
                         riff=rng.choice(riffs),
                         replace=rng.random() < 0.8)
    elif name == "copy_part":
        operation.update({"from": rng.choice(clock.labels),
                          "to": rng.choice(clock.labels),
                          "replace": rng.random() < 0.8})
    else:
        operation["part"] = rng.choice(clock.labels)
    return operation


@pytest.mark.parametrize("seed", range(6))
def test_random_batches_happen_as_a_whole(seed, store, path):
    rng = random.Random(seed)
    library = RiffLibrary()
    riffs = sorted(library.riffs)
    written = refused = 0
    for number in range(40):
        opened = store.load(path)
        song = opened.config.songs["Song"]
        if not song.timeline_data.lanes:
            break
        first, last = f"first {number}", f"last {number}"
        operations = [
            {"op": "add_lane", "targets": ["Blinder"], "ref": "new",
             "name": first},
            *(_random_operation(rng, song, riffs)
              for _ in range(rng.randint(1, 4))),
            {"op": "add_lane", "targets": ["Blinder"], "name": last}]
        given = copy.deepcopy(operations)
        before, history = _bytes(path), store.history(path)

        # In memory
        whole = pickle.dumps(opened.config)
        old_song = copy.deepcopy(song)
        try:
            apply_operations(opened.config, "Song", operations, library)
            failed = None
            assert same(song, old_song)     # the old one is not touched
        except AuthoringError as error:
            failed = error
            assert pickle.dumps(opened.config) == whole
        assert operations == given

        # and in the file.
        try:
            done = song_edit(store, path, opened.revision, "Song",
                             operations, riffs=library)
        except AuthoringError as error:
            refused += 1
            assert failed is not None and str(error) == str(failed)
            assert _bytes(path) == before
            assert store.history(path) == history
            continue
        written += 1
        assert failed is None and done.written
        after = store.load(path).config.songs["Song"]
        # Applied twice, so the new lanes have two ids.
        assert compare_songs(opened.config.songs["Song"], after) == []
        names = [lane.name for lane in after.timeline_data.lanes]
        assert last in names
        assert first in names or {"op": "remove_lane", "lane": "new"} \
            in operations
        assert Configuration.load(path)
        for lane in after.timeline_data.lanes:
            for envelope in lane.light_blocks:
                blocks = [b for attr, _k in SUBLANES.values()
                          for b in getattr(envelope, attr)]
                assert blocks
                start = min(b.start_time for b in blocks)
                end = max(b.end_time for b in blocks)
                assert envelope.start_time < start + 1e-3
                assert envelope.end_time > end - 1e-3
                if not envelope.riff_source:    # may end with a pause
                    assert (envelope.start_time, envelope.end_time) \
                        == pytest.approx((start, end), abs=1e-3)
                assert all(b.end_time > b.start_time for b in blocks)
        # No faults the vocabulary could have kept out. A riff may aim at
        # marks of its own.
        assert {p.code for p in done.new_problems if p.level == "error"} \
            <= {"unknown_mark"}
        if len(names) > 8:
            # Keeps the song small.
            song_edit(store, path, done.revision, "Song", [
                {"op": "remove_lane", "lane": f"L{n}"}
                for n in range(3, len(names) + 1)])
    assert written > 5 and refused > 5


def test_every_demo_can_be_edited(tmp_path, store):
    folder = os.path.join(ROOT, "demos", "shows")
    for name in sorted(os.listdir(folder)):
        if not name.endswith(".lms"):
            continue
        path = shutil.copy(os.path.join(folder, name), tmp_path / name)
        config, revision = store.load(path)
        song = next(iter(config.songs))
        labels = SongClock(config.songs[song]).labels
        done = song_edit(store, path, revision, song, [
            {"op": "copy_part", "from": labels[0], "to": labels[-1],
             "replace": True}])
        assert done.written and done.changes
        # Some have movements on PARs, which are copied too.
        assert {p.code for p in done.new_problems} <= {"dark_part",
                                                       "cannot_move"}


def test_songs_without_ids_of_lanes_are_matched_by_name(config):
    song = config.songs["Song"]
    other = copy.deepcopy(song)
    other.timeline_data.lanes[0].lane_id = "another"
    assert compare_songs(song, other) == []
