"""v1.7 edge ramps and the crossfade flag in the model and the save
format (docs/timeline-ramps-plan.md D1, D8, stage 1).

Ramps are seconds on Dimmer/Colour blocks, beats on riff blocks; the
crossfade flag also exists on movement blocks. Every new key is written
only when set, so an existing file re-saves byte-identical and the
compact serializer's template keys do not move.
"""

import glob
import os
import types

import pytest

from config import models
from config.compact_serializer import compact_serialize, expand_compact
from config.models import (
    ColourBlock, Configuration, DimmerBlock, LightBlock, MovementBlock,
    Riff, RiffColourBlock, RiffDimmerBlock, RiffMovementBlock,
    RiffSpecialBlock, SpecialBlock,
)

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROJECT_FILES = sorted(
    glob.glob(os.path.join(ROOT, "demos", "shows", "*.lms"))
    + glob.glob(os.path.join(ROOT, "demos", "reference", "*.yaml"))
    + glob.glob(os.path.join(ROOT, "tests", "fixtures", "*.yaml")))
NEW_KEYS = ("ramp_in", "ramp_out", "crossfade", "ramp_in_beats",
            "ramp_out_beats")


class TestBlockKeys:
    @pytest.mark.parametrize("cls", [DimmerBlock, ColourBlock])
    def test_defaults_write_no_new_keys(self, cls):
        d = cls(start_time=0.0, end_time=4.0).to_dict()
        assert not set(NEW_KEYS) & set(d)

    @pytest.mark.parametrize("cls", [MovementBlock, SpecialBlock])
    def test_movement_and_special_write_no_new_keys(self, cls):
        d = cls(start_time=0.0, end_time=4.0).to_dict()
        assert not set(NEW_KEYS) & set(d)

    def test_zero_ramps_and_false_flag_stay_absent(self):
        d = DimmerBlock(start_time=0.0, end_time=4.0, ramp_in=0.0,
                        ramp_out=0.0, crossfade=False).to_dict()
        assert not set(NEW_KEYS) & set(d)

    @pytest.mark.parametrize("cls", [DimmerBlock, ColourBlock])
    def test_round_trip(self, cls):
        block = cls(start_time=1.0, end_time=5.0, ramp_in=0.5,
                    ramp_out=1.25, crossfade=True)
        d = block.to_dict()
        assert (d["ramp_in"], d["ramp_out"], d["crossfade"]) == (0.5, 1.25, True)
        back = cls.from_dict(d)
        assert (back.ramp_in, back.ramp_out, back.crossfade) == (0.5, 1.25, True)
        assert back == block

    def test_only_the_set_ramp_is_written(self):
        d = DimmerBlock(start_time=0.0, end_time=4.0, ramp_out=2.0).to_dict()
        assert "ramp_in" not in d and d["ramp_out"] == 2.0

    def test_movement_has_the_flag_but_no_ramps(self):
        block = MovementBlock(start_time=0.0, end_time=4.0, crossfade=True)
        assert not hasattr(block, "ramp_in")
        d = block.to_dict()
        assert d["crossfade"] is True and "ramp_in" not in d
        assert MovementBlock.from_dict(d).crossfade is True

    def test_missing_keys_load_as_no_ramp(self):
        block = DimmerBlock.from_dict({"start_time": 0.0, "end_time": 2.0})
        assert (block.ramp_in, block.ramp_out, block.crossfade) == (0.0, 0.0, False)

    def test_negative_ramps_are_not_written(self):
        d = ColourBlock(start_time=0.0, end_time=4.0, ramp_in=-1.0).to_dict()
        assert "ramp_in" not in d


class TestRiffKeys:
    @pytest.mark.parametrize("cls", [RiffDimmerBlock, RiffColourBlock,
                                     RiffMovementBlock, RiffSpecialBlock])
    def test_defaults_write_no_new_keys(self, cls):
        assert not set(NEW_KEYS) & set(cls(start_beat=0, end_beat=4).to_dict())

    @pytest.mark.parametrize("cls", [RiffDimmerBlock, RiffColourBlock])
    def test_beat_round_trip(self, cls):
        block = cls(start_beat=0.0, end_beat=4.0, ramp_in_beats=1.0,
                    ramp_out_beats=0.5, crossfade=True)
        d = block.to_dict()
        assert (d["ramp_in_beats"], d["ramp_out_beats"]) == (1.0, 0.5)
        assert "ramp_in" not in d
        assert cls.from_dict(d) == block

    def test_movement_riff_flag(self):
        block = RiffMovementBlock(start_beat=0, end_beat=4, crossfade=True)
        assert RiffMovementBlock.from_dict(block.to_dict()).crossfade


class _TempoChange:
    """120 BPM before 2 s, 60 BPM from there."""

    def get_bpm_at_time(self, time):
        return 120.0 if time < 2.0 else 60.0


class _Constant:
    def __init__(self, bpm):
        self.bpm = bpm

    def get_bpm_at_time(self, time):
        return self.bpm


class TestRiffConversion:
    def _riff(self):
        return Riff(
            name="r", length_beats=8.0,
            dimmer_blocks=[RiffDimmerBlock(start_beat=0.0, end_beat=8.0,
                                           ramp_in_beats=2.0,
                                           ramp_out_beats=2.0)],
            colour_blocks=[RiffColourBlock(start_beat=2.0, end_beat=6.0,
                                           ramp_in_beats=1.0, crossfade=True)],
            movement_blocks=[RiffMovementBlock(start_beat=0.0, end_beat=4.0,
                                               crossfade=True)])

    def test_constant_tempo(self):
        lb = self._riff().to_light_block(0.0, _Constant(120.0))
        dimmer = lb.dimmer_blocks[0]
        assert dimmer.ramp_in == pytest.approx(1.0)
        assert dimmer.ramp_out == pytest.approx(1.0)
        assert lb.colour_blocks[0].ramp_in == pytest.approx(0.5)
        assert lb.colour_blocks[0].ramp_out == 0.0
        assert lb.colour_blocks[0].crossfade is True
        assert lb.movement_blocks[0].crossfade is True

    def test_across_a_tempo_change(self):
        """Ramps convert through the tempo map like the edges: the ramp
        in (beats 0-2) sits at 120 BPM, the ramp out (beats 6-8) at 60."""
        lb = self._riff().to_light_block(0.0, _TempoChange())
        dimmer = lb.dimmer_blocks[0]
        # beats 0-4 at 120 BPM end at 2 s; beats 4-8 at 60 BPM end at 6 s
        assert dimmer.end_time == pytest.approx(6.0)
        assert dimmer.ramp_in == pytest.approx(1.0)
        assert dimmer.ramp_out == pytest.approx(2.0)
        # colour beat 2 = 1.0 s, its 1-beat ramp ends at beat 3 = 1.5 s
        assert lb.colour_blocks[0].start_time == pytest.approx(1.0)
        assert lb.colour_blocks[0].ramp_in == pytest.approx(0.5)

    def test_no_ramps_stay_exactly_zero(self):
        riff = Riff(name="r", length_beats=4.0, dimmer_blocks=[
            RiffDimmerBlock(start_beat=0.0, end_beat=4.0)])
        dimmer = riff.to_light_block(3.0, _TempoChange()).dimmer_blocks[0]
        assert (dimmer.ramp_in, dimmer.ramp_out, dimmer.crossfade) == (0.0, 0.0, False)
        assert not set(NEW_KEYS) & set(dimmer.to_dict())

    def test_save_as_riff_converts_back_to_beats(self):
        from timeline_ui.save_riff_dialog import SaveRiffDialog
        block = LightBlock(
            start_time=10.0, end_time=14.0, effect_name="x",
            dimmer_blocks=[DimmerBlock(start_time=10.0, end_time=14.0,
                                       ramp_in=0.5, ramp_out=1.0)],
            colour_blocks=[ColourBlock(start_time=10.0, end_time=12.0,
                                       crossfade=True)],
            movement_blocks=[MovementBlock(start_time=10.0, end_time=14.0,
                                           crossfade=True)])
        fake = types.SimpleNamespace(block=block, bpm=120.0)
        riff = SaveRiffDialog._convert_block_to_riff(fake, "n", "c", "", [])
        assert riff.dimmer_blocks[0].ramp_in_beats == pytest.approx(1.0)
        assert riff.dimmer_blocks[0].ramp_out_beats == pytest.approx(2.0)
        assert riff.colour_blocks[0].crossfade is True
        assert riff.colour_blocks[0].ramp_in_beats == 0.0
        assert riff.movement_blocks[0].crossfade is True
        # and back again at the same tempo
        lb = riff.to_light_block(10.0, _Constant(120.0))
        assert lb.dimmer_blocks[0].ramp_in == pytest.approx(0.5)
        assert lb.dimmer_blocks[0].ramp_out == pytest.approx(1.0)


def _song_dict(dimmers):
    """A minimal raw song dict with one lane, one envelope per dimmer."""
    envelopes = []
    for d in dimmers:
        envelopes.append({
            "start_time": d.start_time, "end_time": d.end_time,
            "effect_name": "e", "dimmer_blocks": [d.to_dict()],
            "colour_blocks": [], "movement_blocks": [],
            "special_blocks": []})
    return {"songs": {"s": {"timeline_data": {"lanes": [
        {"name": "L", "light_blocks": envelopes}]}}}}


class TestCompactSerializer:
    def test_ramps_survive_compact_round_trip(self):
        blocks = [DimmerBlock(start_time=0.0, end_time=4.0, ramp_in=0.5,
                              ramp_out=0.25, crossfade=True),
                  DimmerBlock(start_time=8.0, end_time=12.0)]
        expanded = expand_compact(compact_serialize(_song_dict(blocks)))
        lane = expanded["songs"]["s"]["timeline_data"]["lanes"][0]
        loaded = [DimmerBlock.from_dict(e["dimmer_blocks"][0])
                  for e in lane["light_blocks"]]
        assert loaded == blocks

    def test_dedupe_without_ramps_shares_one_template(self):
        blocks = [DimmerBlock(start_time=0.0, end_time=4.0),
                  DimmerBlock(start_time=8.0, end_time=12.0)]
        compact = compact_serialize(_song_dict(blocks))
        assert len(compact["block_defs"]["dimmer"]) == 1
        template = next(iter(compact["block_defs"]["dimmer"].values()))
        assert not set(NEW_KEYS) & set(template)

    def test_different_ramps_are_different_templates(self):
        blocks = [DimmerBlock(start_time=0.0, end_time=4.0),
                  DimmerBlock(start_time=8.0, end_time=12.0, ramp_in=1.0),
                  DimmerBlock(start_time=16.0, end_time=20.0, ramp_in=1.0)]
        compact = compact_serialize(_song_dict(blocks))
        assert len(compact["block_defs"]["dimmer"]) == 2

    def test_ramp_seconds_are_absolute_not_fractional(self):
        """The template stores ramp seconds verbatim: an envelope of a
        different length reusing it keeps the same fade length."""
        blocks = [DimmerBlock(start_time=0.0, end_time=4.0, ramp_in=1.0),
                  DimmerBlock(start_time=10.0, end_time=18.0, ramp_in=1.0)]
        expanded = expand_compact(compact_serialize(_song_dict(blocks)))
        lane = expanded["songs"]["s"]["timeline_data"]["lanes"][0]
        assert [e["dimmer_blocks"][0]["ramp_in"]
                for e in lane["light_blocks"]] == [1.0, 1.0]


@pytest.mark.parametrize("path", PROJECT_FILES,
                         ids=[os.path.basename(p) for p in PROJECT_FILES])
def test_project_files_resave_byte_identical(path, tmp_path, monkeypatch):
    """Every demo and fixture file re-saves to the same bytes it saved
    to before the ramp fields existed: the save contains none of the new
    keys, and neutralising the key writer changes nothing.

    The first save normalises what a legacy file regenerates on load
    (random lane ids for lanes saved without one), so the comparison
    runs on that saved generation."""
    first = tmp_path / "first.yaml"
    Configuration.load(path).save(str(first))
    data = first.read_bytes()
    for key in NEW_KEYS:
        assert f"{key}:".encode() not in data

    again = tmp_path / "again.yaml"
    Configuration.load(str(first)).save(str(again))
    assert again.read_bytes() == data

    monkeypatch.setattr(models, "_write_ramp_keys",
                        lambda block, d, beats=False: d)
    legacy = tmp_path / "legacy.yaml"
    Configuration.load(str(first)).save(str(legacy))
    assert legacy.read_bytes() == data


def test_project_save_with_ramps_round_trips(tmp_path):
    config = Configuration.load(PROJECT_FILES[0])
    song = next(s for s in config.songs.values()
                if s.timeline_data and any(
                    lb.dimmer_blocks for lane in s.timeline_data.lanes
                    for lb in lane.light_blocks))
    target = next(lb.dimmer_blocks[0] for lane in song.timeline_data.lanes
                  for lb in lane.light_blocks if lb.dimmer_blocks)
    target.ramp_in, target.ramp_out = 0.5, 0.75
    out = tmp_path / "ramped.yaml"
    config.save(str(out))
    loaded = Configuration.load(str(out)).songs[song.name]
    ramped = [d for lane in loaded.timeline_data.lanes
              for lb in lane.light_blocks for d in lb.dimmer_blocks
              if d.ramp_in or d.ramp_out]
    assert len(ramped) == 1 and all((d.ramp_in, d.ramp_out) == (0.5, 0.75)
                          for d in ramped)
