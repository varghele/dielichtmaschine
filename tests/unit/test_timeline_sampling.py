"""The one timeline sampler (utils/timeline_sampling.py, v1.7 ramps
plan D2-D5): ramp weights, the bottom-up stack of active blocks, the
crossfade predecessor, the per-channel-class blend and overlap
detection. Pure functions, no Qt, no DMX: stages 2 and 3 run native
playback and the export through exactly this code.
"""

import pytest

from config.models import (
    ColourBlock, Configuration, DimmerBlock, LightBlock, LightLane,
    MovementBlock, Song, SpecialBlock, TimelineData,
)
from utils import timeline_sampling as ts
from utils.timeline_sampling import (
    CONTAINED, CROSSFADE, HARD_CUT, LERP, SCALE, SNAP, LaneSublanePlan,
    blend_channels, clamp_ramps, find_overlaps, fold_contributions,
    legacy_overlaps, ramp_weight, resolve_lane_sublane, round_half_up,
)


def D(start, end, ramp_in=0.0, ramp_out=0.0, crossfade=False, **kw):
    return DimmerBlock(start_time=start, end_time=end, ramp_in=ramp_in,
                       ramp_out=ramp_out, crossfade=crossfade, **kw)


def _index(blocks, block):
    return next(i for i, b in enumerate(blocks) if b is block)


def _weights(blocks, t):
    return [(_index(blocks, b), pytest.approx(w))
            for b, w in resolve_lane_sublane(blocks, t)]


class TestRounding:
    @pytest.mark.parametrize("value, expected", [
        (0.5, 1), (1.5, 2), (2.5, 3), (2.4999, 2), (0.0, 0), (254.5, 255),
        (127.49, 127)])
    def test_half_up(self, value, expected):
        assert round_half_up(value) == expected

    def test_int_unchanged(self):
        assert round_half_up(200) == 200
        assert isinstance(round_half_up(200), int)


class TestRampWeight:
    def test_no_ramp_is_one_inside_zero_outside(self):
        block = D(2.0, 6.0)
        assert ramp_weight(block, 2.0) == 1.0
        assert ramp_weight(block, 5.999) == 1.0
        assert ramp_weight(block, 6.0) == 0.0     # end is exclusive
        assert ramp_weight(block, 1.999) == 0.0

    def test_edges_and_mid_ramp(self):
        block = D(0.0, 10.0, ramp_in=2.0, ramp_out=4.0)
        assert ramp_weight(block, 0.0) == 0.0
        assert ramp_weight(block, 1.0) == pytest.approx(0.5)
        assert ramp_weight(block, 2.0) == 1.0
        assert ramp_weight(block, 6.0) == 1.0
        assert ramp_weight(block, 8.0) == pytest.approx(0.5)
        assert ramp_weight(block, 9.0) == pytest.approx(0.25)

    def test_ramps_meeting_in_the_middle(self):
        block = D(0.0, 4.0, ramp_in=2.0, ramp_out=2.0)
        assert ramp_weight(block, 2.0) == pytest.approx(1.0)
        assert ramp_weight(block, 1.0) == pytest.approx(0.5)
        assert ramp_weight(block, 3.0) == pytest.approx(0.5)

    def test_clamped_ramps_scale_proportionally(self):
        """ramp in 3 + ramp out 1 on a 2 s block: scaled to 1.5 + 0.5."""
        assert clamp_ramps(3.0, 1.0, 2.0) == pytest.approx((1.5, 0.5))
        block = D(0.0, 2.0, ramp_in=3.0, ramp_out=1.0)
        assert ramp_weight(block, 0.75) == pytest.approx(0.5)
        assert ramp_weight(block, 1.5) == pytest.approx(1.0)
        assert ramp_weight(block, 1.75) == pytest.approx(0.5)

    def test_clamp_floors_negatives_and_zero_duration(self):
        assert clamp_ramps(-1.0, 0.5, 4.0) == (0.0, 0.5)
        assert clamp_ramps(1.0, 1.0, 0.0) == (0.0, 0.0)

    def test_blocks_without_ramp_fields(self):
        move = MovementBlock(start_time=0.0, end_time=4.0)
        special = SpecialBlock(start_time=0.0, end_time=4.0)
        assert ramp_weight(move, 0.0) == 1.0
        assert ramp_weight(special, 3.9) == 1.0


class TestLegacyRule:
    """No ramps, no flags: latest start wins while active (D5)."""

    def test_segue_latest_start_wins(self):
        blocks = [D(0.0, 6.0), D(4.0, 10.0)]
        assert _weights(blocks, 3.0) == [(0, 1.0)]
        assert _weights(blocks, 5.0) == [(0, 1.0), (1, 1.0)]   # 1 on top
        assert _weights(blocks, 7.0) == [(1, 1.0)]

    def test_holdover_case_inner_block_ends_at_its_own_end(self):
        """The native holdover bug (A [0,10) contains B [4,8): B played
        on until 10). The sampler puts B on top only inside [4,8) and A
        resumes after."""
        blocks = [D(0.0, 10.0, intensity=100), D(4.0, 8.0, intensity=200)]
        assert _weights(blocks, 5.0) == [(0, 1.0), (1, 1.0)]
        assert _weights(blocks, 8.0) == [(0, 1.0)]
        assert _weights(blocks, 9.5) == [(0, 1.0)]

    def test_list_order_does_not_matter_start_time_does(self):
        late_first = [D(4.0, 8.0), D(0.0, 10.0)]
        assert _weights(late_first, 5.0) == [(1, 1.0), (0, 1.0)]

    def test_tie_later_in_lane_order_is_on_top(self):
        blocks = [D(2.0, 6.0), D(2.0, 6.0)]
        assert [_index(blocks, b) for b, _ in
                resolve_lane_sublane(blocks, 3.0)] == [0, 1]

    def test_touching_blocks_never_coexist(self):
        blocks = [D(0.0, 4.0), D(4.0, 8.0)]
        assert _weights(blocks, 4.0) == [(1, 1.0)]
        assert _weights(blocks, 3.9999) == [(0, 1.0)]

    def test_seek_is_stateless(self):
        """Same answer whatever the call history: a seek into the
        overlap equals play-through."""
        blocks = [D(0.0, 10.0), D(4.0, 8.0)]
        forward = [resolve_lane_sublane(blocks, t / 4) for t in range(41)]
        assert resolve_lane_sublane(blocks, 6.0) == forward[24]

    def test_nothing_active(self):
        assert resolve_lane_sublane([D(1.0, 2.0)], 5.0) == []
        assert resolve_lane_sublane([], 0.0) == []


class TestCrossfade:
    def test_segue_weights(self):
        """A [0,6), B [4,10) flagged: B fades in over the 2 s overlap."""
        blocks = [D(0.0, 6.0), D(4.0, 10.0, crossfade=True)]
        assert _weights(blocks, 4.0) == [(0, 1.0), (1, 0.0)]
        assert _weights(blocks, 5.0) == [(0, 1.0), (1, 0.5)]
        assert _weights(blocks, 5.5) == [(0, 1.0), (1, 0.75)]
        assert _weights(blocks, 6.0) == [(1, 1.0)]

    def test_segue_values_go_linearly_from_a_to_b(self):
        a, b = D(0.0, 6.0), D(4.0, 10.0, crossfade=True)
        values = {id(a): {"dim": 100}, id(b): {"dim": 200}}
        classes = {"dim": SCALE}

        def at(t):
            return fold_contributions(
                [(values[id(x)], w) for x, w in resolve_lane_sublane([a, b], t)],
                classes)["dim"]
        assert [at(t) for t in (3.0, 4.0, 4.5, 5.0, 5.5, 6.0)] == \
            [100, 100, 125, 150, 175, 200]

    def test_own_ramp_in_is_ignored_while_crossfading(self):
        blocks = [D(0.0, 6.0), D(4.0, 10.0, ramp_in=4.0, crossfade=True)]
        assert _weights(blocks, 5.0)[1] == (1, pytest.approx(0.5))
        assert _weights(blocks, 7.0) == [(1, 1.0)]

    def test_predecessor_ramp_out_is_ignored(self):
        """No double dip: A's own fade out does not also run."""
        blocks = [D(0.0, 6.0, ramp_out=3.0), D(4.0, 10.0, crossfade=True)]
        assert _weights(blocks, 3.5) == [(0, 1.0)]
        assert _weights(blocks, 5.0) == [(0, 1.0), (1, 0.5)]

    def test_predecessor_ramp_out_applies_without_the_flag(self):
        blocks = [D(0.0, 6.0, ramp_out=3.0), D(8.0, 10.0)]
        assert _weights(blocks, 4.5) == [(0, 0.5)]

    def test_own_ramp_out_is_kept_and_fits_after_the_overlap(self):
        blocks = [D(0.0, 6.0), D(4.0, 10.0, ramp_out=10.0, crossfade=True)]
        # the crossfade keeps its 2 s; the ramp out gets the 4 s left
        plan = LaneSublanePlan(blocks)
        entry = plan.entries[1]
        assert (entry.ramp_in, entry.ramp_out) == (pytest.approx(2.0),
                                                   pytest.approx(4.0))
        assert _weights(blocks, 8.0) == [(1, 0.5)]

    def test_inert_flag_uses_own_ramps(self):
        blocks = [D(0.0, 4.0), D(6.0, 10.0, ramp_in=2.0, crossfade=True)]
        assert _weights(blocks, 7.0) == [(1, 0.5)]
        assert ts.crossfade_predecessor(blocks, blocks[1]) is None

    def test_containment_is_never_a_crossfade(self):
        """B inside A, flagged or not: B's own ramps fade it over A."""
        blocks = [D(0.0, 10.0), D(4.0, 8.0, ramp_in=1.0, ramp_out=2.0,
                                  crossfade=True)]
        assert ts.crossfade_predecessor(blocks, blocks[1]) is None
        assert _weights(blocks, 4.5) == [(0, 1.0), (1, 0.5)]
        assert _weights(blocks, 7.0) == [(0, 1.0), (1, 0.5)]
        assert _weights(blocks, 9.0) == [(0, 1.0)]

    def test_shared_start_is_no_crossfade(self):
        blocks = [D(4.0, 6.0), D(4.0, 10.0, crossfade=True)]
        assert ts.crossfade_predecessor(blocks, blocks[1]) is None
        assert _weights(blocks, 5.0) == [(0, 1.0), (1, 1.0)]

    def test_three_way(self):
        """A [0,6), B [4,10) xf, C [8,12) xf: B fades over A, C over B;
        A is hidden under B by then."""
        a, b, c = D(0.0, 6.0), D(4.0, 10.0, crossfade=True), \
            D(8.0, 12.0, crossfade=True)
        blocks = [a, b, c]
        assert ts.crossfade_predecessor(blocks, b) is a
        assert ts.crossfade_predecessor(blocks, c) is b
        assert _weights(blocks, 5.0) == [(0, 1.0), (1, 0.5)]
        assert _weights(blocks, 9.0) == [(1, 1.0), (2, 0.5)]
        assert _weights(blocks, 11.0) == [(2, 1.0)]

    def test_three_way_values(self):
        a, b, c = (D(0.0, 6.0), D(2.0, 8.0, crossfade=True),
                   D(4.0, 10.0, crossfade=True))
        vals = {id(a): {"d": 0}, id(b): {"d": 100}, id(c): {"d": 200}}
        # t = 5: b at (5-2)/(6-2) = 0.75 over a; c crossfades over b
        # (its predecessor, overlap [4,8)) at (5-4)/4 = 0.25
        result = fold_contributions(
            [(vals[id(x)], w) for x, w in
             resolve_lane_sublane([a, b, c], 5.0)], {"d": SCALE})
        assert result["d"] == round_half_up((0 * 0.25 + 100 * 0.75) * 0.75
                                            + 200 * 0.25)       # 106

    def test_plan_reuse_matches_fresh_resolve(self):
        blocks = [D(0.0, 6.0), D(4.0, 10.0, crossfade=True)]
        plan = LaneSublanePlan(blocks)
        for t in (0.0, 4.5, 5.9, 6.0, 9.9, 10.0):
            assert resolve_lane_sublane(blocks, t, plan) == \
                resolve_lane_sublane(blocks, t)

    def test_movement_crossfades_without_ramp_fields(self):
        a = MovementBlock(start_time=0.0, end_time=6.0)
        b = MovementBlock(start_time=4.0, end_time=10.0, crossfade=True)
        assert _weights([a, b], 5.0) == [(0, 1.0), (1, 0.5)]


class TestActiveLayers:
    """active_layers / visible_layers: what a renderer applies (stage
    2). Same answer as resolve_lane_sublane, minus the layers a
    full-weight layer hides (D10)."""

    def test_lone_unramped_block_fast_path(self):
        blocks = [D(0, 4), D(4, 8)]
        assert ts.active_layers(blocks, 5.0) == [(blocks[1], 1.0)]
        assert ts.active_layers(blocks, 8.0) == []

    def test_full_weight_layer_hides_what_is_beneath(self):
        blocks = [D(0, 10), D(4, 8)]
        assert ts.active_layers(blocks, 5.0) == [(blocks[1], 1.0)]

    def test_partial_layer_keeps_the_stack(self):
        blocks = [D(0, 10), D(4, 8, ramp_in=2.0)]
        layers = ts.active_layers(blocks, 5.0)
        assert [b for b, _ in layers] == blocks
        assert layers[1][1] == pytest.approx(0.5)

    def test_trim_stops_at_the_topmost_full_layer(self):
        bottom, middle, top = D(0, 10), D(2, 9), D(3, 6, ramp_in=2.0)
        layers = ts.active_layers([bottom, middle, top], 4.0)
        assert [b for b, _ in layers] == [middle, top]

    def test_lone_ramped_or_flagged_block_resolves(self):
        ramped = D(0, 4, ramp_out=2.0)
        assert ts.active_layers([ramped], 3.0) == \
            [(ramped, pytest.approx(0.5))]
        # A flagged block whose predecessor already ended: its own ramp
        # out is clamped to what the crossfade leaves (D9).
        pred = D(0, 4)
        flagged = D(2, 6, ramp_out=10.0, crossfade=True)
        expected = ts.resolve_lane_sublane([pred, flagged], 5.0)
        assert ts.active_layers([pred, flagged], 5.0) == expected

    def test_matches_resolve_whenever_nothing_is_hidden(self):
        blocks = [D(0, 6, ramp_out=1.0), D(4, 10, crossfade=True),
                  D(7, 9, ramp_in=0.5, ramp_out=0.5)]
        for i in range(100):
            t = i * 0.1
            full = ts.resolve_lane_sublane(blocks, t)
            assert ts.active_layers(blocks, t) == ts.visible_layers(full)


class TestBlend:
    def test_single_block_at_full_weight_returns_ints_unchanged(self):
        own = {"dim": 200, "red": 17, "pan": 32768 + 77, "wheel": 33}
        classes = {"dim": SCALE, "red": SCALE, "pan": LERP, "wheel": SNAP}
        result = fold_contributions([(own, 1.0)], classes)
        assert result == own
        assert all(type(v) is int for v in result.values())

    def test_scale_from_empty_fades_from_zero(self):
        assert fold_contributions([({"dim": 200}, 0.25)],
                                  {"dim": SCALE}) == {"dim": 50}

    def test_lerp_from_empty_is_own(self):
        assert fold_contributions([({"pan": 200}, 0.25)],
                                  {"pan": LERP}) == {"pan": 200}

    def test_snap_from_empty_is_own(self):
        assert fold_contributions([({"wheel": 9}, 0.1)],
                                  {"wheel": SNAP}) == {"wheel": 9}

    @pytest.mark.parametrize("w, expected", [(0.0, 100), (0.25, 125),
                                             (0.5, 150), (1.0, 200)])
    def test_scale_and_lerp_over_under(self, w, expected):
        for cls in (SCALE, LERP):
            assert fold_contributions([({"c": 100}, 1.0), ({"c": 200}, w)],
                                      {"c": cls}) == {"c": expected}

    @pytest.mark.parametrize("w, expected", [(0.49, 10), (0.5, 20), (0.9, 20)])
    def test_snap_switches_at_half(self, w, expected):
        assert fold_contributions([({"g": 10}, 1.0), ({"g": 20}, w)],
                                  {"g": SNAP}) == {"g": expected}

    def test_channel_only_under_has(self):
        under = {"dim": 100, "wheel": 5, "pan": 40}
        classes = {"dim": SCALE, "wheel": SNAP, "pan": LERP}
        low = blend_channels(under, {}, 0.25, classes)
        assert low == {"dim": 75.0, "wheel": 5, "pan": 40}
        high = blend_channels(under, {}, 0.75, classes)
        assert high == {"dim": 25.0}

    def test_rounds_once_at_the_end(self):
        """Two steps of x.5 each would round twice up if rounded per
        step; the fold rounds once."""
        result = fold_contributions(
            [({"d": 1}, 1.0), ({"d": 2}, 0.5), ({"d": 2}, 0.0)],
            {"d": SCALE})
        assert result == {"d": 2}       # 1.5 once -> 2

    def test_unknown_channels_default_to_snap(self):
        assert fold_contributions([({"x": 10}, 1.0), ({"x": 20}, 0.4)]) == \
            {"x": 10}

    def test_class_table(self):
        assert ts.class_table({1: "dimmer", 2: "cyan", 3: "gobo",
                               4: "mystery"}) == \
            {1: SCALE, 2: LERP, 3: SNAP, 4: SNAP}

    def test_channel_class_table(self):
        for kind in ("dimmer", "segment_dimmer", "master", "segment_factor",
                     "red", "green", "blue", "white", "amber", "uv", "lime"):
            assert ts.CHANNEL_CLASSES[kind] == SCALE
        for kind in ("pan", "tilt", "focus", "zoom", "cyan", "magenta",
                     "yellow"):
            assert ts.CHANNEL_CLASSES[kind] == LERP
        for kind in ("colour_wheel", "gobo", "prism", "shutter", "strobe",
                     "pan_tilt_speed"):
            assert ts.CHANNEL_CLASSES[kind] == SNAP


class TestOverlaps:
    def test_kinds(self):
        a, b = D(0.0, 6.0), D(4.0, 10.0)
        assert [o.kind for o in find_overlaps([a, b])] == [HARD_CUT]
        b.crossfade = True
        overlap, = find_overlaps([a, b])
        assert (overlap.kind, overlap.start, overlap.end) == (CROSSFADE, 4.0, 6.0)
        assert (overlap.lower, overlap.upper) == (a, b)
        inner = D(1.0, 3.0, crossfade=True)
        kinds = sorted(o.kind for o in find_overlaps([a, inner]))
        assert kinds == [CONTAINED]

    def test_touching_is_no_overlap(self):
        assert find_overlaps([D(0.0, 4.0), D(4.0, 8.0)]) == []

    def test_legacy_overlaps_exclude_crossfades(self):
        blocks = [D(0.0, 6.0), D(4.0, 10.0, crossfade=True), D(9.0, 12.0)]
        assert [o.kind for o in legacy_overlaps(blocks)] == [HARD_CUT]

    def test_a_faded_insert_needs_no_attention(self):
        """D4's hit over a wash: CONTAINED, but faded, so neither the
        load warning nor the hatch flags it (one shared rule)."""
        wash = D(0.0, 12.0)
        for ramps in ((1.5, 0.0), (0.0, 1.5)):
            hit = D(4.0, 7.0, *ramps)
            (overlap,) = find_overlaps([wash, hit])
            assert overlap.kind == CONTAINED
            assert ts.is_faded_insert(overlap)
            assert not ts.needs_attention(overlap)
            assert legacy_overlaps([wash, hit]) == []
        (overlap,) = find_overlaps([wash, D(4.0, 7.0)])
        assert ts.needs_attention(overlap)
        # a fade on the LOWER block does not make the insert authored
        (overlap,) = find_overlaps([D(0.0, 12.0, 2.0, 2.0), D(4.0, 7.0)])
        assert ts.needs_attention(overlap)

    def test_song_census_counts_lane_sublanes_across_envelopes(self):
        env_a = LightBlock(start_time=0.0, end_time=6.0, effect_name="a",
                           dimmer_blocks=[D(0.0, 6.0)],
                           colour_blocks=[ColourBlock(start_time=0.0,
                                                      end_time=4.0)])
        env_b = LightBlock(start_time=4.0, end_time=10.0, effect_name="b",
                           dimmer_blocks=[D(4.0, 10.0, crossfade=True)],
                           colour_blocks=[ColourBlock(start_time=4.0,
                                                      end_time=10.0)])
        env_c = LightBlock(start_time=10.0, end_time=12.0, effect_name="c",
                           dimmer_blocks=[D(10.0, 12.0)])
        lane = LightLane(name="L", fixture_targets=[],
                         light_blocks=[env_a, env_b, env_c])
        song = Song(name="s", timeline_data=TimelineData(lanes=[lane]))
        counts = ts.song_overlap_census(song)
        assert counts[CROSSFADE] == 1
        assert counts[HARD_CUT] == 0
        assert counts["envelopes"] == 1
        assert counts["touching"] == 2      # colour 4|4 and dimmer 10|10
        assert counts["blocks"] == 5
        assert ts.legacy_overlap_count(song) == 0
        env_b.dimmer_blocks[0].crossfade = False
        assert ts.legacy_overlap_count(song) == 1


class TestLoadWarning:
    def _config_with_overlap(self, tmp_path, crossfade):
        import glob
        import os
        root = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))))
        path = sorted(glob.glob(os.path.join(root, "demos", "shows",
                                             "*.lms")))[0]
        config = Configuration.load(path)
        song = next(s for s in config.songs.values() if s.timeline_data
                    and s.timeline_data.lanes)
        lane = song.timeline_data.lanes[0]
        # far past the demo's content, so only this pair can overlap
        lane.light_blocks.append(LightBlock(
            start_time=9000.0, end_time=9003.0, effect_name="x",
            dimmer_blocks=[D(9000.0, 9003.0)]))
        lane.light_blocks.append(LightBlock(
            start_time=9002.0, end_time=9005.0, effect_name="y",
            dimmer_blocks=[D(9002.0, 9005.0, crossfade=crossfade)]))
        out = tmp_path / "overlap.yaml"
        config.save(str(out))
        return str(out), song.name

    def _load_messages(self, path):
        from utils import user_warnings
        user_warnings.get_log().clear()
        Configuration.load(path)
        messages = [e.message for e in user_warnings.get_log().entries()
                    if "crossfade" in e.message]
        user_warnings.get_log().clear()
        return messages

    def test_unflagged_overlap_is_listed_once_per_song(self, tmp_path):
        path, song_name = self._config_with_overlap(tmp_path, False)
        messages = self._load_messages(path)
        assert len(messages) == 1 and f"'{song_name}'" in messages[0]

    def test_flagged_overlap_is_not_listed(self, tmp_path):
        path, _ = self._config_with_overlap(tmp_path, True)
        assert self._load_messages(path) == []

    def test_the_v17_ramp_fixture_loads_without_an_overlap_warning(self):
        """tests/fixtures/ramps_crossfade.lms has a faded insert (the
        Hit lane): v1.7 authoring, so no legacy-overlap entry (review
        fix: every contained overlap used to count)."""
        import os
        root = os.path.dirname(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))))
        path = os.path.join(root, "tests", "fixtures", "ramps_crossfade.lms")
        config = Configuration.load(path)
        census = ts.song_overlap_census(config.songs["Ramps"])
        assert census[CONTAINED] == 1 and census[ts.LEGACY] == 0
        assert self._load_messages(path) == []


def test_census_script_on_the_repo(capsys):
    """scripts/overlap_census.py: the repo has no overlaps (the plan's
    census: 1772 sublane blocks, 1355 touching pairs, 0 overlaps)."""
    import importlib.util
    import os
    root = os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
    spec = importlib.util.spec_from_file_location(
        "overlap_census", os.path.join(root, "scripts", "overlap_census.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.main(["--repo"]) == 0
    total = capsys.readouterr().out.strip().splitlines()[-1]
    assert total.startswith("TOTAL")
    assert "hard_cut=0" in total and "contained=0" in total
    assert "blocks=1772" in total
