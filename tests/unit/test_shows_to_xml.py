"""Smoke tests for the song -> QLC+ Show export (v1.5.5 hardening, G10).

``utils/to_xml/shows_to_xml.py`` was only reached through the demo hash
check and two narrow tests. These run ``create_shows`` on the demo
shows and pin the structural contract QLC+ relies on: function IDs are
unique and dense, every Track points at a hidden Scene, every
ShowFunction at a Sequence bound to that Scene and placed at its
block's start time. Edge cases cover lanes the export must leave out.

Bug pinned here: a song without timeline lanes was reported in
Help > Warnings as "left out of the workspace" while its (empty) Show
function was in fact exported, and the VC show buttons point at it.
The warning now says what happens.
"""

from __future__ import annotations

import contextlib
import io
import os
import xml.etree.ElementTree as ET

import pytest

from config.models import (
    Configuration,
    DimmerBlock,
    LightBlock,
    LightLane,
    Song,
    TimelineData,
)
from utils import user_warnings
from utils.create_workspace import create_fixture_elements
from utils.fixture_utils import load_fixture_definitions_from_qlc
from utils.to_xml.shows_to_xml import create_shows

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def _load(rig: str) -> Configuration:
    return Configuration.load(
        os.path.join(REPO_ROOT, "demos", "shows", f"{rig}.lms"))


def _export(config: Configuration):
    """Run create_shows into a bare Engine element (stdout muted)."""
    models = {(f.manufacturer, f.model)
              for g in config.groups.values() for f in g.fixtures}
    definitions = load_fixture_definitions_from_qlc(models)
    engine = ET.Element("Engine")
    with contextlib.redirect_stdout(io.StringIO()):
        fixture_ids = create_fixture_elements(engine, config)
        next_id = create_shows(engine, config, fixture_ids, definitions)
    return engine, next_id


@pytest.fixture
def warnings_log(monkeypatch):
    log = user_warnings.UserWarningsLog()
    monkeypatch.setattr(user_warnings, "_log", log)
    return log


def _functions(engine):
    return {f.get("ID"): f for f in engine.findall("Function")}


@pytest.mark.parametrize("rig", ["club_band", "theatre_static", "dj_edm"])
class TestDemoShowStructure:
    def test_function_ids_are_unique_and_dense(self, rig):
        engine, next_id = _export(_load(rig))
        ids = sorted(int(f.get("ID")) for f in engine.findall("Function"))
        assert ids == list(range(next_id))

    def test_one_show_per_song_with_first_part_bpm(self, rig):
        config = _load(rig)
        engine, _ = _export(config)
        shows = {f.get("Name"): f for f in engine.findall("Function")
                 if f.get("Type") == "Show"}
        assert set(shows) == set(config.songs)
        for name, song in config.songs.items():
            division = shows[name].find("TimeDivision")
            assert division.get("Type") == "Time"
            assert float(division.get("BPM")) == float(song.parts[0].bpm)

    def test_tracks_scenes_and_sequences_link_up(self, rig):
        config = _load(rig)
        engine, _ = _export(config)
        by_id = _functions(engine)
        show_funcs = 0
        for show in (f for f in engine.findall("Function")
                     if f.get("Type") == "Show"):
            tracks = show.findall("Track")
            assert tracks, f"{show.get('Name')} exported no tracks"
            assert [t.get("ID") for t in tracks] == \
                [str(i) for i in range(len(tracks))]
            for track in tracks:
                scene = by_id[track.get("SceneID")]
                assert scene.get("Type") == "Scene"
                assert scene.get("Hidden") == "True"
                assert scene.findall("FixtureVal")
                starts = []
                for sf in track.findall("ShowFunction"):
                    seq = by_id[sf.get("ID")]
                    assert seq.get("Type") == "Sequence"
                    assert seq.get("BoundScene") == track.get("SceneID")
                    steps = seq.findall("Step")
                    assert steps
                    assert [s.get("Number") for s in steps] == \
                        [str(i) for i in range(len(steps))]
                    starts.append(int(sf.get("StartTime")))
                    show_funcs += 1
                assert all(s >= 0 for s in starts)
        assert show_funcs > 0

    def test_show_function_starts_match_block_starts(self, rig):
        config = _load(rig)
        engine, _ = _export(config)
        expected = set()
        for song in config.songs.values():
            for lane in song.timeline_data.lanes:
                for block in lane.light_blocks:
                    subs = (list(block.dimmer_blocks) + list(block.colour_blocks)
                            + list(block.movement_blocks)
                            + list(block.special_blocks))
                    if subs:
                        expected.add(int(min(b.start_time for b in subs) * 1000))
        exported = {int(sf.get("StartTime"))
                    for sf in engine.iter("ShowFunction")}
        assert exported and exported <= expected


class TestLanesTheExportLeavesOut:
    def _song_with(self, config, lanes, parts=True):
        base = next(iter(config.songs.values()))
        song = Song(name="Probe", parts=list(base.parts) if parts else [],
                    timeline_data=TimelineData(lanes=lanes))
        config.songs = {"Probe": song}
        return song

    def _group_name(self, config):
        return next(name for name, g in config.groups.items() if g.fixtures)

    def test_song_without_lanes_exports_an_empty_show_and_says_so(self, warnings_log):
        config = _load("club_band")
        self._song_with(config, [], parts=False)
        engine, next_id = _export(config)
        shows = [f for f in engine.findall("Function") if f.get("Type") == "Show"]
        assert [s.get("Name") for s in shows] == ["Probe"]
        assert shows[0].findall("Track") == []
        assert shows[0].find("TimeDivision").get("BPM") == "120"
        assert next_id == 1
        messages = [e.message for e in warnings_log.entries()]
        assert any("Probe" in m and "empty show" in m for m in messages)
        assert not any("left out" in m for m in messages)

    def test_untargeted_and_unknown_lanes_are_skipped_with_warnings(self, warnings_log):
        config = _load("club_band")
        block = LightBlock(
            start_time=0.0, end_time=2.0, effect_name="probe", dimmer_blocks=[
                DimmerBlock(start_time=0.0, end_time=2.0, intensity=255.0)])
        self._song_with(config, [
            LightLane(name="Nobody", fixture_targets=[], light_blocks=[block]),
            LightLane(name="Ghost", fixture_targets=["No Such Group"],
                      light_blocks=[block]),
        ])
        engine, _ = _export(config)
        show = next(f for f in engine.findall("Function") if f.get("Type") == "Show")
        assert show.findall("Track") == []
        messages = " | ".join(e.message for e in warnings_log.entries())
        assert "Nobody" in messages
        assert "Ghost" in messages

    def test_empty_light_block_gets_no_sequence(self):
        config = _load("club_band")
        group = self._group_name(config)
        full = LightBlock(
            start_time=1.0, end_time=3.0, effect_name="probe", dimmer_blocks=[
                DimmerBlock(start_time=1.0, end_time=3.0, intensity=200.0)])
        empty = LightBlock(start_time=4.0, end_time=6.0, effect_name="probe")
        self._song_with(config, [
            LightLane(name="L", fixture_targets=[group], light_blocks=[full, empty]),
        ])
        engine, _ = _export(config)
        starts = [sf.get("StartTime") for sf in engine.iter("ShowFunction")]
        assert starts == ["1000"]

    def test_muted_lane_exports_a_muted_track(self):
        config = _load("club_band")
        group = self._group_name(config)
        block = LightBlock(
            start_time=0.0, end_time=2.0, effect_name="probe", dimmer_blocks=[
                DimmerBlock(start_time=0.0, end_time=2.0, intensity=255.0)])
        self._song_with(config, [
            LightLane(name="L", fixture_targets=[group], muted=True,
                      light_blocks=[block]),
        ])
        engine, _ = _export(config)
        tracks = list(engine.iter("Track"))
        assert tracks and all(t.get("isMute") == "1" for t in tracks)
        assert tracks[0].get("Name") == group.upper()

    def test_solo_exports_the_other_lanes_muted(self):
        config = _load("club_band")
        first, second = list(config.groups)[:2]
        block = LightBlock(
            start_time=0.0, end_time=2.0, effect_name="probe", dimmer_blocks=[
                DimmerBlock(start_time=0.0, end_time=2.0, intensity=255.0)])
        self._song_with(config, [
            LightLane(name="A", fixture_targets=[first],
                      light_blocks=[block]),
            LightLane(name="B", fixture_targets=[second], solo=True,
                      light_blocks=[block]),
        ])
        engine, _ = _export(config)
        assert {t.get("Name"): t.get("isMute") for t in engine.iter("Track")
                } == {first.upper(): "1", second.upper(): "0"}

# ── v1.7 stage 3: lane segmentation, ramps and crossfades ────────────
#
# docs/timeline-ramps-plan.md D6, D11. A lane without overlapping
# envelopes, ramps or sublane overlaps keeps the envelope path (one
# Sequence per envelope, the uniform grid): every existing project
# file is such a lane, which is why the demo export hashes do not move.
# Anything else is lane-sampled: one Sequence per cluster of
# time-overlapping envelopes.

import glob  # noqa: E402

from config.models import ColourBlock  # noqa: E402
from utils.to_xml import unified_sequence  # noqa: E402
from utils.to_xml.step_fades import playback_values_at  # noqa: E402

RAMPS_FIXTURE = os.path.join(REPO_ROOT, "tests", "fixtures",
                             "ramps_crossfade.lms")

PROJECT_FILES = sorted(
    glob.glob(os.path.join(REPO_ROOT, "demos", "shows", "*.lms"))
    + glob.glob(os.path.join(REPO_ROOT, "demos", "reference", "*.yaml"))
    + glob.glob(os.path.join(REPO_ROOT, "tests", "fixtures", "*.yaml")))


def _env(*blocks):
    env = LightBlock(start_time=min(b.start_time for b in blocks),
                     end_time=max(b.end_time for b in blocks),
                     effect_name="probe")
    for block in blocks:
        if isinstance(block, DimmerBlock):
            env.dimmer_blocks.append(block)
        elif isinstance(block, ColourBlock):
            env.colour_blocks.append(block)
        else:
            env.movement_blocks.append(block)
    return env


def _dim(start, end, level=200.0, **kw):
    return DimmerBlock(start_time=start, end_time=end, intensity=level, **kw)


def _col(start, end, **kw):
    return ColourBlock(start_time=start, end_time=end, red=255.0,
                       green=80.0, blue=0.0, white=0.0, **kw)


def _probe_song(config, envelopes, group="Front PARs"):
    base = next(iter(config.songs.values()))
    lane = LightLane(name="L", fixture_targets=[group],
                     light_blocks=list(envelopes))
    config.songs = {"Probe": Song(name="Probe", parts=list(base.parts),
                                  timeline_data=TimelineData(lanes=[lane]))}
    return lane


def _sequences(engine, track_name=None):
    """[(start ms, Sequence element)] per ShowFunction, in file order."""
    by_id = _functions(engine)
    out = []
    for track in engine.iter("Track"):
        if track_name is not None and track.get("Name") != track_name:
            continue
        for sf in track.findall("ShowFunction"):
            out.append((int(sf.get("StartTime")), by_id[sf.get("ID")]))
    return out


def _duration(sequence):
    return sum(int(s.get("FadeIn")) + int(s.get("Hold"))
               for s in sequence.findall("Step"))


def _shape(sequence):
    return [(int(s.get("FadeIn")), int(s.get("Hold")))
            for s in sequence.findall("Step")]


class TestLaneSegmentation:
    @pytest.mark.parametrize("path", PROJECT_FILES,
                             ids=[os.path.basename(p) for p in PROJECT_FILES])
    def test_existing_projects_never_take_the_lane_path(self, path,
                                                        monkeypatch):
        """No demo, reference or fixture file has a ramp, a sublane
        overlap or overlapping envelopes, so all of them keep the
        envelope path byte for byte (the hash check proves the bytes)."""
        def _refuse(*a, **k):
            raise AssertionError("lane-sampled export used")
        monkeypatch.setattr(unified_sequence, "generate_lane_segment_steps",
                            _refuse)
        config = Configuration.load(path)
        for song in config.songs.values():
            for lane in (song.timeline_data.lanes if song.timeline_data
                         else []):
                segments = unified_sequence.lane_segments(lane.light_blocks)
                assert all(len(s) == 1 for s in segments)
                assert not any(unified_sequence.needs_lane_sampling(s[0])
                               for s in segments)

    def test_touching_envelopes_keep_the_envelope_sequences(self):
        config = _load("club_band")
        envelopes = [_env(_dim(0.0, 4.0), _col(0.0, 4.0)),
                     _env(_dim(4.0, 6.0, 120.0)),
                     _env(_dim(6.0, 9.0, effect_type="pulse"))]
        _probe_song(config, envelopes)
        engine, _ = _export(config)
        got = _sequences(engine)
        assert [start for start, _ in got] == [0, 4000, 6000]
        models = {(f.manufacturer, f.model) for f in config.fixtures}
        definitions = load_fixture_definitions_from_qlc(models)
        group = config.groups["Front PARs"].fixtures
        fixture_ids = create_fixture_elements(ET.Element("Engine"), config)
        lane_fixtures = sorted(group, key=lambda f: f.x)
        for (start, seq), env in zip(got, envelopes):
            expected, _loops = unified_sequence.generate_unified_sequence_steps(
                group, fixture_ids, definitions, env, 192.0, "4/4",
                all_lane_fixtures=lane_fixtures, config=config,
                export_overrides={"group_max_intensity": 255})
            assert [ET.tostring(s) for s in seq.findall("Step")] == \
                [ET.tostring(s) for s in expected]

    def test_overlapping_envelopes_become_one_sequence(self):
        config = _load("club_band")
        a = _env(_dim(0.0, 6.0), _col(0.0, 6.0))
        b = _env(_dim(4.0, 10.0, 100.0, crossfade=True))
        c = _env(_dim(12.0, 14.0))
        _probe_song(config, [a, b, c])
        engine, _ = _export(config)
        got = _sequences(engine)
        assert [start for start, _ in got] == [0, 12000]
        assert _duration(got[0][1]) == 10000
        spans = [(start, start + _duration(seq)) for start, seq in got]
        assert all(end <= nxt for (_, end), (nxt, _) in
                   zip(spans, spans[1:]))
        assert got[0][1].get("Name").endswith("_unified_0")

    def test_cluster_steps_use_the_tempo_at_their_time(self, monkeypatch):
        """A cluster spanning a part boundary gets a tempo lookup that
        returns each part's own BPM, not the earliest block's (review
        fix; the per-step parity is pinned in test_export_live_parity)."""
        config = _load("club_band")
        base = next(iter(config.songs.values()))
        first, second = base.parts[0], base.parts[1]
        first.bpm, second.bpm = 120.0, 170.0
        from timeline.song_structure import SongStructure
        boundary = SongStructure()
        boundary.load_from_show_parts(base.parts)
        cut = boundary.parts[1].start_time
        a = _env(_dim(0.0, cut + 0.5))
        b = _env(_dim(cut, cut + 4.0, 100.0, crossfade=True))
        _probe_song(config, [a, b])
        seen = []
        real = unified_sequence.generate_lane_segment_steps

        def _spy(*args, **kwargs):
            seen.append(kwargs["tempo_at"])
            return real(*args, **kwargs)
        monkeypatch.setattr(unified_sequence, "generate_lane_segment_steps",
                            _spy)
        _export(config)
        assert len(seen) == 1
        assert seen[0](0.5)[0] == pytest.approx(120.0)
        assert seen[0](cut + 1.0)[0] == pytest.approx(170.0)
        assert seen[0](cut + 1.0)[1] == second.signature

    def test_envelope_steps_use_the_tempo_at_their_time(self, monkeypatch):
        """A lone envelope playing past a part boundary keeps the
        envelope path and gets the same per-time tempo lookup (the
        per-step parity is pinned in test_export_live_parity,
        TestEnvelopeTempoParity)."""
        config = _load("club_band")
        base = next(iter(config.songs.values()))
        first, second = base.parts[0], base.parts[1]
        first.bpm, second.bpm = 120.0, 170.0
        from timeline.song_structure import SongStructure
        boundary = SongStructure()
        boundary.load_from_show_parts(base.parts)
        cut = boundary.parts[1].start_time
        env = _env(_dim(0.0, cut + 4.0, effect_type="pulse"))
        _probe_song(config, [env])
        seen = []
        real = unified_sequence.generate_unified_sequence_steps

        def _spy(*args, **kwargs):
            seen.append((kwargs["bpm"], kwargs["tempo_at"]))
            return real(*args, **kwargs)
        monkeypatch.setattr(unified_sequence,
                            "generate_unified_sequence_steps", _spy)
        _export(config)
        assert len(seen) == 1
        bpm, tempo_at = seen[0]
        assert bpm == pytest.approx(120.0)       # the grid's start tempo
        assert tempo_at(0.5)[0] == pytest.approx(120.0)
        assert tempo_at(cut + 1.0)[0] == pytest.approx(170.0)
        assert tempo_at(cut + 1.0)[1] == second.signature

    def test_clusters_follow_the_lane_list_order(self):
        envelopes = [_env(_dim(10.0, 12.0)), _env(_dim(0.0, 6.0)),
                     _env(_dim(5.0, 8.0)), LightBlock(
                         start_time=2.0, end_time=3.0, effect_name="empty")]
        segments = unified_sequence.lane_segments(envelopes)
        assert segments == [[envelopes[0]], [envelopes[1], envelopes[2]]]

    def test_ramp_growth_is_bounded(self):
        """A ramp adds at most 64 samples (never closer than 40 ms)
        and its two edges, over the envelope's own grid."""
        sampler_for = unified_sequence.LaneSampler
        for ramp, expected in ((0.2, 5), (2.0, 50), (10.0, 64)):
            env = _env(_dim(0.0, 20.0, ramp_in=ramp), _col(0.0, 20.0))
            times, *_ = unified_sequence.segment_step_times(
                sampler_for([env]), [env], 120.0)
            assert len(times) == expected + 1, ramp
            assert min(b - a for a, b in zip(times, times[1:])) >= 40

    def test_step_cap_warns(self, warnings_log, monkeypatch):
        monkeypatch.setattr(unified_sequence, "SEGMENT_STEP_CAP", 30)
        config = _load("club_band")
        _probe_song(config, [_env(_dim(0.0, 8.0, ramp_in=4.0,
                                       effect_type="pulse"),
                                  _col(0.0, 8.0))])
        engine, _ = _export(config)
        (_, seq), = _sequences(engine)
        assert len(seq.findall("Step")) <= 30
        assert _duration(seq) == 8000
        assert any("more than" in e.message and "fewer samples" in e.message
                   for e in warnings_log.entries())


class TestRampFixture:
    """tests/fixtures/ramps_crossfade.lms: the club_band rig with one
    song "Ramps" (built through the object model): edge fades on the
    front pars, a colour fade from black, a two-envelope crossfade on
    the back wash, a hit with a fade out over a held blinder level, and
    a position crossfade on the movers."""

    # Track -> [(StartTime, step count, the non-zero FadeIns, duration)]
    PINNED = {
        "FRONT PARS": [(0, 52, [960], 8000), (8000, 38, [], 8000)],
        "BACK WASH": [(0, 2, [2000], 18000)],
        "BLINDER": [(0, 3, [1500], 12000)],
        "MOVERS": [(0, 51, [], 16000)],
    }

    def test_step_structure_is_pinned(self):
        engine, _ = _export(Configuration.load(RAMPS_FIXTURE))
        got = {}
        for track in engine.iter("Track"):
            got[track.get("Name")] = [
                (start, len(seq.findall("Step")),
                 [f for f, _ in _shape(seq) if f], _duration(seq))
                for start, seq in _sequences(engine, track.get("Name"))]
        assert got == self.PINNED

    def test_resave_exports_the_same_bytes(self, tmp_path):
        first, _ = _export(Configuration.load(RAMPS_FIXTURE))
        copy = tmp_path / "copy.lms"
        Configuration.load(RAMPS_FIXTURE).save(str(copy))
        again, _ = _export(Configuration.load(str(copy)))
        assert ET.tostring(first) == ET.tostring(again)

    @pytest.mark.parametrize("track", ["FRONT PARS", "BACK WASH", "BLINDER"])
    def test_what_qlc_plays_matches_native(self, track):
        """At every step start and through every fade, the QLC+ fade
        model of the exported sequence is within 1 DMX value of native
        playback, on every channel the track writes. (Movers are left
        out: the export converts pan/tilt to the real yoke, native
        leaves that to the arbiter; the lane parity tests compare them
        in solver space.)"""
        from utils.artnet.dmx_manager import DMXManager
        from utils.target_resolver import resolve_targets_unique
        config = Configuration.load(RAMPS_FIXTURE)
        engine, _ = _export(config)
        models = {(f.manufacturer, f.model) for f in config.fixtures}
        definitions = load_fixture_definitions_from_qlc(models)
        fixture_ids = create_fixture_elements(ET.Element("Engine"), config)
        manager = DMXManager(config, definitions, emit_safe_idle=False)
        song = config.songs["Ramps"]
        lane = next(l for l in song.timeline_data.lanes
                    if l.fixture_targets[0].upper() == track)
        fixtures = resolve_targets_unique(lane.fixture_targets, config)
        address = {}
        for fixture in fixtures:
            fmap = manager.fixture_maps[fixture.name]
            fid = fixture_ids[(fixture.universe, fixture.address)]
            n_channels = next(m.channels for m in fixture.available_modes
                              if m.name == fixture.current_mode)
            for ch in range(n_channels):
                address[(fid, ch)] = fmap.get_absolute_address(ch)
        bad = []
        for start, seq in _sequences(engine, track):
            steps = seq.findall("Step")
            written = set()
            for step in steps:
                written.update(_keys(step.text))
            instants, at = [], start
            for step in steps:
                fade = int(step.get("FadeIn"))
                instants.append(at)
                instants.extend(range(at + 3, at + fade, 37))
                at += fade + int(step.get("Hold"))
            for t_ms in instants:
                manager.clear_active_blocks()
                manager.schedule_lane("L", fixtures, lane.light_blocks,
                                      t_ms / 1000.0)
                manager.update_dmx(t_ms / 1000.0)
                model = playback_values_at(steps, start, t_ms)
                for key in written:
                    universe, channel = address[key]
                    native = manager.dmx_state[universe][channel]
                    if abs(model.get(key, 0) - native) > 1.0 + 1e-6:
                        bad.append((t_ms, key, model.get(key, 0), native))
        assert not bad, bad[:6]


def _keys(text):
    from utils.to_xml.step_fades import parse_step_values
    return parse_step_values(text).keys()
