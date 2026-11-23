# tests/unit/test_yoke_parity_census.py
"""scripts/yoke_parity_census.py (docs/yoke-export-parity-plan.md,
Stage 0): the export vs native-wire pan/tilt census keeps running, and
since Stage 1 it finds the export exact on the wire (coarse and fine)
at every sample instant.

The fixture is tests/fixtures/ramps_crossfade.lms: one Hero Spot 60
lane with a movement crossfade (the lane-sampled export path). The
oracle check runs the census on a mover the arbiter only INVERTS (no
yoke chain): there the export and the wire agree on the coarse byte at
every sample instant, so any miss is the census sampling native at the
wrong time, with the wrong song's tempo, or reading the wrong bytes.
"""

import copy
import importlib.util
import os

import pytest

from config.models import Configuration

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
FIXTURE = os.path.join(ROOT, "tests", "fixtures", "ramps_crossfade.lms")
MOVER = ("Varytec", "Hero Spot 60")


def _load_census():
    spec = importlib.util.spec_from_file_location(
        "yoke_parity_census",
        os.path.join(ROOT, "scripts", "yoke_parity_census.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def census():
    return _load_census()


def _movers(config):
    return [f for f in config.fixtures
            if (f.manufacturer, f.model.strip()) == MOVER]


def test_counts_the_converted_mover_on_both_export_paths(census):
    report = census.census_file(FIXTURE)
    assert set(report) == {MOVER}
    mover = report[MOVER]
    for stats in (mover.pan, mover.tilt):
        assert stats.n > 0 and stats.has_fine
        assert stats.exact + stats.off_by_one + stats.more == stats.n
        assert stats.exact16 <= stats.exact
        assert 0.0 <= stats.deg_mean <= stats.deg_max
    assert mover.pan.n == mover.tilt.n
    assert 0 < mover.flips.pairs < mover.pan.n
    text = census.format_report("ramps", report)
    assert "Varytec Hero Spot 60" in text and "full-turn" in text


def test_records_the_lane_path_with_its_song(census):
    config = Configuration.load(FIXTURE)
    records = census._record_exports(config)
    movement = [r for r in records
                if any(env.movement_blocks for env in r.envelopes)]
    assert movement
    assert {r.path for r in records} <= {"envelope", "lane"}
    assert any(r.path == "lane" for r in movement)  # the crossfade
    structures = {id(r.structure) for r in records}
    assert len(structures) == len(config.songs) == 1


def _two_tempo_config():
    """The fixture with the mover's movement turned into circles, plus
    a copy of the song at another tempo: a census that rendered native
    with the first song's structure would miss on the second song."""
    config = Configuration.load(FIXTURE)
    (name, song), = config.songs.items()
    fast = copy.deepcopy(song)
    fast.name = name + " fast"
    for part in fast.parts:
        part.bpm = part.bpm * 1.5
    config.songs[fast.name] = fast
    for each in config.songs.values():
        for lane in each.timeline_data.lanes:
            for env in lane.light_blocks:
                for block in env.movement_blocks:
                    block.effect_type = "circle"
    return config


def test_matches_native_where_the_arbiter_only_inverts(census,
                                                       monkeypatch):
    import utils.yoke as yoke
    config = _two_tempo_config()
    for fixture in _movers(config):
        fixture.invert_pan = True
        fixture.invert_tilt = True
        monkeypatch.setitem(
            yoke._YOKE_CACHE,
            (fixture.manufacturer, fixture.model, fixture.current_mode),
            (False, False))
    report = census.census_config(config)
    mover = report[MOVER]
    for stats in (mover.pan, mover.tilt):
        assert stats.n > 0
        assert stats.exact == stats.n, (stats.off_by_one, stats.more)
        assert stats.exact16 == stats.n


def test_the_converted_mover_is_exact_on_the_wire(census):
    """Stage 1: the export converts with the arbiter's own function
    (utils/yoke.wire_pan_tilt), so the yoke-converted Hero Spot 60 of
    the fixture matches the wire coarse AND fine at every instant, and
    swings a full turn on exactly the steps native does."""
    mover = census.census_file(FIXTURE)[MOVER]
    for stats in (mover.pan, mover.tilt):
        assert stats.n > 0 and stats.has_fine
        assert stats.exact16 == stats.n, (stats.off_by_one, stats.more)
        assert stats.deg_max == 0.0
    flips = mover.flips
    assert flips.native["full"] > 0
    assert flips.native == flips.export == flips.both


def test_full_turns_are_split_by_where_they_happen(census):
    """Stage 3: a movement block keeps its pan alias, so no full turn
    falls inside one block; the fixture's two (one per mover) happen in
    its crossfade between two fixed aims whose own aliases are a turn
    apart along the blend, the case the plan names unavoidable."""
    flips = census.census_file(FIXTURE)[MOVER].flips
    by_context = flips.full_by_context
    assert set(by_context) == set(census.CONTEXTS)
    assert by_context["block"] == {"native": 0, "export": 0}
    assert by_context["crossfade"] == {"native": 2, "export": 2}
    assert sum(c["native"] for c in by_context.values()) == \
        flips.native["full"]
    assert "full turns by context" in census.format_report(
        "ramps", {MOVER: census.MoverReport(flips=flips)})


def test_half_turns_are_split_by_where_they_happen(census):
    """The tilt-flip alias (2026-11-23) removes in-block half turns, so
    the census splits them by context like the full turns."""
    flips = census.FlipStats()
    flips.add(180.0, 180.0, "block")
    flips.add(10.0, 170.0, "boundary")
    flips.add(360.0, 360.0, "crossfade")
    assert flips.half_by_context == {
        "block": {"native": 1, "export": 1},
        "crossfade": {"native": 0, "export": 0},
        "boundary": {"native": 0, "export": 1}}
    assert flips.full_by_context["crossfade"] == {"native": 1, "export": 1}
    assert "half turns by context" in census.format_report(
        "x", {MOVER: census.MoverReport(flips=flips)})


def test_tilt_swings_without_a_pan_swing_are_counted(census):
    """The tilt-flip alias can mirror the tilt across the pan axis at a
    block's edge while the pan moves less than a half turn; the pan
    counts cannot see that swing, so the census counts it apart (a tilt
    swing that comes with a pan swing is already counted there)."""
    flips = census.FlipStats()
    flips.add(20.0, 20.0, "boundary", 120.0, 120.0)
    flips.add(180.0, 20.0, "boundary", 120.0, 30.0)
    flips.add(10.0, 10.0, "block", 30.0, 95.0)
    assert flips.tilt_by_context == {
        "block": {"native": 0, "export": 1},
        "crossfade": {"native": 0, "export": 0},
        "boundary": {"native": 1, "export": 1}}
    assert flips.half_by_context["boundary"] == {"native": 1, "export": 0}
    assert "tilt swings by context" in census.format_report(
        "x", {MOVER: census.MoverReport(flips=flips)})


def test_tilt_swings_come_from_the_wire_run(census):
    """The census run feeds each step pair's tilt jump on both sides:
    the fixture's tilt swings land on the same steps natively and in
    the export, and the report carries them."""
    flips = census.census_file(FIXTURE)[MOVER].flips
    assert set(flips.tilt_by_context) == set(census.CONTEXTS)
    for counts in flips.tilt_by_context.values():
        assert counts["native"] == counts["export"]
