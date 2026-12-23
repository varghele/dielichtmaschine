# tests/unit/test_native_ramps.py
"""Native playback through the shared timeline sampler (v1.7 stage 2,
docs/timeline-ramps-plan.md D2-D5, D10).

Frames come from a REAL ShowsArtNetController rendering real lanes
(stub sender, no socket): ShowsArtNetController.render ->
_process_lane_blocks (stateless per frame) -> DMXManager.schedule_lane
-> utils/timeline_sampling.active_layers -> update_dmx. A single block
at full weight takes the unchanged single-block path; ramps, crossfades
and overlaps go through the capture-and-fold path.

Fixture layout (shared mock def, address 1 -> base 0): dimmer 0,
RGBW 1-4, pan 5, tilt 6, fines 7-8, gobo 9. The mock lists the dimmer
twice (preset + group) and RGBW under the colour wheel too; both are
mock artefacts the blend table must cope with.
"""

import copy

import pytest

from utils.artnet.dmx_manager import MAX_AIM_STEP_S

from config.models import (
    ColourBlock, Configuration, DimmerBlock, Fixture, FixtureGroup,
    FixtureMode, LightBlock, LightLane, MovementBlock, Universe,
)
from utils.artnet.arbiter import OutputArbiter
from utils.artnet.shows_artnet_controller import ShowsArtNetController

DIMMER, RED, GREEN, BLUE, WHITE, PAN, TILT = 0, 1, 2, 3, 4, 5, 6


class _StubSender:
    target_ip = "127.0.0.1"

    def send_dmx(self, *a, **k):
        return True

    def close(self):
        pass


def _fixture(name="MH1", address=1, model="TestModel", ftype="MH",
             channels=10, x=0.0):
    return Fixture(
        universe=1, address=address, manufacturer="TestMfr", model=model,
        name=name, group="G", current_mode="Standard",
        available_modes=[FixtureMode(name="Standard", channels=channels)],
        type=ftype, x=x, y=0.0, z=4.0,
    )


def _config(fixtures):
    return Configuration(
        fixtures=list(fixtures),
        groups={"G": FixtureGroup(name="G", fixtures=list(fixtures))},
        universes={1: Universe(id=1, name="U1", output={})},
    )


def _controller(fixtures, defs):
    config = _config(fixtures)
    arbiter = OutputArbiter(config=config, sender=_StubSender())
    controller = ShowsArtNetController(config, defs, arbiter=arbiter)
    controller.output_enabled = True
    assert controller.start_playback()
    return controller


def _envelope(dimmer=(), colour=(), movement=()):
    blocks = list(dimmer) + list(colour) + list(movement)
    env = LightBlock(start_time=min(b.start_time for b in blocks),
                     end_time=max(b.end_time for b in blocks),
                     effect_name="")
    env.dimmer_blocks.extend(dimmer)
    env.colour_blocks.extend(colour)
    env.movement_blocks.extend(movement)
    return env


def _lane(*envelopes):
    return LightLane(name="L", fixture_targets=["G"],
                     light_blocks=list(envelopes))


def _frame(controller, t):
    controller.current_time = t
    return controller.render(0.0)[1]


def _value(controller, t, channel=DIMMER):
    return _frame(controller, t)[0][channel]


def _claims(frame):
    return {ch for ch, bit in enumerate(frame[1]) if bit}


@pytest.fixture
def defs(mock_fixture_def):
    return {"TestMfr_TestModel": mock_fixture_def}


@pytest.fixture
def play(defs):
    """play(*envelopes) -> a playing controller over one lane."""
    made = []

    def _make(*envelopes, fixtures=None, definitions=None):
        controller = _controller(fixtures or [_fixture()],
                                 definitions or defs)
        controller.set_light_lanes([_lane(*envelopes)])
        made.append(controller)
        return controller
    yield _make
    for controller in made:
        controller.cleanup()


def D(start, end, intensity=200.0, **kw):
    return DimmerBlock(start_time=start, end_time=end,
                       intensity=intensity, **kw)


def C(start, end, red=255, **kw):
    return ColourBlock(start_time=start, end_time=end, red=red, green=0,
                       blue=0, white=0, **kw)


class TestDimmerRamps:
    def test_ramp_in_and_out(self, play):
        c = play(_envelope([D(0.0, 4.0, ramp_in=2.0, ramp_out=1.0)]))
        assert _value(c, 0.0) == 0
        assert _value(c, 0.5) == 50
        assert _value(c, 1.0) == 100
        assert _value(c, 2.5) == 200
        assert _value(c, 3.5) == 100
        assert _value(c, 4.0) == 0

    def test_half_up_rounding(self, play):
        # 255 * 0.5 = 127.5 -> 128 (one rounding, half up)
        c = play(_envelope([D(0.0, 4.0, intensity=255.0, ramp_in=2.0)]))
        assert _value(c, 1.0) == 128

    def test_shutter_and_effect_run_under_the_fade(self, play):
        # A pulse with a fade in pulses while it fades: the ramped
        # value is the pulse value times the weight.
        c_ramp = play(_envelope([D(0.0, 8.0, effect_type="pulse",
                                   ramp_in=4.0)]))
        c_flat = play(_envelope([D(0.0, 8.0, effect_type="pulse")]))
        for t in (0.37, 1.27, 2.04, 3.33):
            flat = _value(c_flat, t)
            assert _value(c_ramp, t) == int(flat * (t / 4.0) + 0.5)

    def test_no_ramp_single_block_never_enters_the_blend(self, play,
                                                         monkeypatch):
        c = play(_envelope([D(0.0, 4.0), D(4.0, 8.0, intensity=90.0)]))
        manager = c.dmx_manager

        def boom(*a, **k):
            raise AssertionError("blend path used without ramps")
        monkeypatch.setattr(manager, "_apply_dimmer_layers", boom)
        monkeypatch.setattr(manager, "_apply_layers", boom)
        assert _value(c, 1.0) == 200
        assert _value(c, 4.0) == 90      # touching: no overlap


class TestColourRamps:
    def test_lone_colour_fades_in_from_black(self, play):
        c = play(_envelope([D(0.0, 4.0)], [C(0.0, 4.0, ramp_in=2.0)]))
        assert _value(c, 1.0, DIMMER) == 200     # dimmer not ramped
        assert _value(c, 1.0, RED) == 128
        assert _value(c, 3.0, RED) == 255

    def test_colour_crossfade_lerps_emitters(self, play):
        a = C(0.0, 6.0, red=255)
        b = ColourBlock(start_time=4.0, end_time=10.0, red=0, green=0,
                        blue=255, white=0, crossfade=True)
        c = play(_envelope([D(0.0, 10.0)], [a, b]))
        frame = _frame(c, 5.0)[0]
        assert (frame[RED], frame[BLUE]) == (128, 128)
        frame = _frame(c, 7.0)[0]
        assert (frame[RED], frame[BLUE]) == (0, 255)


class TestOverlaps:
    def test_crossfade_segue_across_envelopes(self, play):
        a = D(0.0, 6.0, intensity=100.0)
        b = D(4.0, 10.0, intensity=200.0, crossfade=True)
        c = play(_envelope([a]), _envelope([b]))
        assert _value(c, 3.0) == 100
        assert _value(c, 4.0) == 100     # weight 0 at the overlap start
        assert _value(c, 5.0) == 150
        assert _value(c, 5.5) == 175
        assert _value(c, 6.0) == 200
        assert _value(c, 9.0) == 200

    def test_containment_fades_over_and_back(self, play):
        a = D(0.0, 10.0, intensity=100.0)
        b = D(4.0, 8.0, intensity=200.0, ramp_in=1.0, ramp_out=1.0)
        c = play(_envelope([a, b]))
        assert _value(c, 3.0) == 100
        assert _value(c, 4.5) == 150
        assert _value(c, 6.0) == 200
        assert _value(c, 7.5) == 150
        assert _value(c, 9.0) == 100

    def test_holdover_regression_inner_block_stops_at_its_end(self, play):
        # Pre-v1.7 native: B kept playing until A ended (block_ended
        # skipped while A was active, A never re-started).
        a = D(0.0, 10.0, intensity=100.0)
        b = D(4.0, 8.0, intensity=200.0)
        c = play(_envelope([a, b]))
        seen = {}
        t = 0.0
        while t < 10.0:
            seen[t] = _value(c, t)
            t = round(t + 0.25, 2)
        assert seen[3.75] == 100
        assert seen[4.0] == 200 and seen[7.75] == 200
        assert seen[8.0] == 100 and seen[9.75] == 100

    def test_legacy_overlap_latest_start_wins(self, play):
        a = D(0.0, 6.0, intensity=100.0)
        b = D(4.0, 10.0, intensity=200.0)
        c = play(_envelope([a]), _envelope([b]))
        assert [_value(c, t) for t in (3.0, 4.0, 5.9, 6.0)] == \
            [100, 200, 200, 200]

    def test_three_way_overlap(self, play):
        a = D(0.0, 10.0, intensity=100.0)
        b = D(2.0, 8.0, intensity=200.0, ramp_in=2.0)
        top = D(3.0, 5.0, intensity=50.0)
        c = play(_envelope([a, b, top]))
        assert _value(c, 2.5) == 125         # b at 0.25 over a
        assert _value(c, 4.0) == 50          # top at full weight
        assert _value(c, 6.0) == 200         # b resumes, flat
        assert _value(c, 9.0) == 100

    @pytest.mark.parametrize("xfade", [False, True])
    def test_seek_equals_play_through(self, play, xfade):
        def envelopes():
            return (_envelope([D(0.0, 6.0, intensity=100.0),
                               D(1.0, 3.0, intensity=250.0, ramp_in=0.5,
                                 ramp_out=0.5)],
                              [C(0.0, 6.0, ramp_out=2.0)]),
                    _envelope([D(4.0, 10.0, intensity=200.0,
                                 crossfade=xfade)],
                              [C(5.0, 9.0, red=40, ramp_in=1.0)]))
        player = play(*envelopes())
        times = [round(i * 0.1, 2) for i in range(100)]
        through = [bytes(_frame(player, t)[0]) for t in times]
        # Every instant, backwards, each from a fresh controller: a
        # seek has no history (pre-v1.7 play-through held the 1-3 s
        # block until 4 s, a seek to 3.5 s did not).
        for i in reversed(range(len(times))):
            seeker = play(*envelopes())
            assert bytes(_frame(seeker, times[i])[0]) == through[i], times[i]

    def test_muted_lane_goes_dark_mid_song(self, play):
        c = play(_envelope([D(0.0, 10.0)]))
        assert _value(c, 1.0) == 200
        c.light_lanes[0].muted = True
        frame = _frame(c, 2.0)
        assert frame[0][DIMMER] == 0 and frame[1][DIMMER] == 0


class TestClaimMasks:
    def test_fade_claims_exactly_what_the_block_drives(self, play):
        flat = play(_envelope([D(0.0, 4.0)], [C(0.0, 4.0)]))
        ramped = play(_envelope([D(0.0, 4.0, ramp_in=2.0)],
                                [C(0.0, 4.0, ramp_in=2.0)]))
        for t in (0.0, 0.5, 1.0, 3.0):
            assert _claims(_frame(ramped, t)) == _claims(_frame(flat, t))

    def test_weight_zero_is_a_claim_to_zero(self, play):
        c = play(_envelope([D(0.0, 4.0, ramp_in=2.0)]))
        frame = _frame(c, 0.0)
        assert frame[0][DIMMER] == 0 and frame[1][DIMMER] == 1

    def test_overlap_frame_equals_top_block_alone(self, play):
        # The occlusion trim (D10): a full-weight layer hides what is
        # beneath it, claims included.
        alone = play(_envelope([D(4.0, 8.0, intensity=200.0)],
                               [C(4.0, 8.0)]))
        stacked = play(_envelope([D(0.0, 10.0, intensity=100.0),
                                  D(4.0, 8.0, intensity=200.0)],
                                 [C(0.0, 10.0, red=10), C(4.0, 8.0)]))
        assert _frame(stacked, 5.0) == _frame(alone, 5.0)


# -- segmented fixtures --------------------------------------------------

BAR_SEGMENTS = 4
STRIP_SEGMENTS = 6


def _bar_def(with_master=True):
    channels, mode = [], []
    if with_master:
        channels.append({"name": "Dimmer", "preset": "IntensityMasterDimmer",
                         "group": "Intensity", "capabilities": []})
        mode.append({"number": 0, "name": "Dimmer"})
    for seg in range(BAR_SEGMENTS):
        for colour in ("Red", "Green", "Blue"):
            name = f"{colour} {seg + 1}"
            channels.append({"name": name, "preset": f"Intensity{colour}",
                             "group": "", "capabilities": []})
            mode.append({"number": len(mode), "name": name})
    return {"manufacturer": "TestMfr", "model": "RampBar",
            "channels": channels,
            "modes": [{"name": "Standard", "channels": mode}]}


def _strip_def():
    channels = [{"name": f"Dimmer {seg + 1}", "preset": "IntensityDimmer",
                 "group": "", "capabilities": []}
                for seg in range(STRIP_SEGMENTS)]
    mode = [{"number": i, "name": c["name"]} for i, c in enumerate(channels)]
    return {"manufacturer": "TestMfr", "model": "RampStrip",
            "channels": channels,
            "modes": [{"name": "Standard", "channels": mode}]}


class TestSegmentedFixtures:
    def test_pixel_bar_with_master_fades_the_master_only(self, play):
        bar = _fixture(model="RampBar", ftype="PIXELBAR",
                       channels=1 + 3 * BAR_SEGMENTS)
        c = play(_envelope([D(0.0, 4.0, ramp_in=2.0)], [C(0.0, 4.0)]),
                 fixtures=[bar],
                 definitions={"TestMfr_RampBar": _bar_def()})
        frame = _frame(c, 1.0)[0]
        assert frame[0] == 100                   # master at weight 0.5
        reds = [frame[1 + 3 * seg] for seg in range(BAR_SEGMENTS)]
        assert reds == [255] * BAR_SEGMENTS      # factors not squared

    def test_pixel_bar_without_master_fades_the_segment_factors(self, play):
        bar = _fixture(model="RampBar", ftype="PIXELBAR",
                       channels=3 * BAR_SEGMENTS)
        c = play(_envelope([D(0.0, 4.0, ramp_in=2.0)], [C(0.0, 4.0)]),
                 fixtures=[bar],
                 definitions={"TestMfr_RampBar": _bar_def(False)})
        frame = _frame(c, 1.0)[0]
        reds = [frame[3 * seg] for seg in range(BAR_SEGMENTS)]
        assert reds == [127] * BAR_SEGMENTS      # int(255 * 0.5)
        assert _frame(c, 3.0)[0][0] == 255

    def test_pixel_bar_crossfade_blends_chase_factors(self, play):
        bar = _fixture(model="RampBar", ftype="PIXELBAR",
                       channels=3 * BAR_SEGMENTS)
        defs = {"TestMfr_RampBar": _bar_def(False)}
        a = D(0.0, 6.0, intensity=255.0)
        b = D(4.0, 10.0, intensity=255.0, effect_type="chase",
              crossfade=True)
        xfade = play(_envelope([a, b], [C(0.0, 10.0)]), fixtures=[bar],
                     definitions=defs)
        only_b = play(_envelope([D(4.0, 10.0, intensity=255.0,
                                   effect_type="chase")], [C(0.0, 10.0)]),
                      fixtures=[bar], definitions=defs)
        frame = _frame(xfade, 5.0)[0]
        target = _frame(only_b, 5.0)[0]
        for seg in range(BAR_SEGMENTS):
            # factor = 1 * 0.5 + f_b * 0.5, colour = int(255 * factor)
            factor_b = target[3 * seg] / 255.0
            expected = int(255 * (0.5 + 0.5 * factor_b))
            assert abs(frame[3 * seg] - expected) <= 1

    def test_sunstrip_cells_fade(self, play):
        strip = _fixture(model="RampStrip", ftype="SUNSTRIP",
                         channels=STRIP_SEGMENTS)
        c = play(_envelope([D(0.0, 4.0, intensity=200.0, ramp_out=2.0)]),
                 fixtures=[strip],
                 definitions={"TestMfr_RampStrip": _strip_def()})
        flat = _frame(c, 1.0)[0][:STRIP_SEGMENTS]
        faded = _frame(c, 3.0)[0][:STRIP_SEGMENTS]
        assert all(cell == 200 for cell in flat)
        assert all(cell == 100 for cell in faded)


class TestMovementCrossfade:
    def test_pan_tilt_lerp_in_solver_convention(self, play):
        a = MovementBlock(start_time=0.0, end_time=6.0, pan=50.0,
                          tilt=200.0)
        b = MovementBlock(start_time=4.0, end_time=10.0, pan=150.0,
                          tilt=100.0, crossfade=True)
        c = play(_envelope(movement=[a, b]))
        frame = _frame(c, 5.0)[0]
        assert (frame[PAN], frame[TILT]) == (100, 150)
        frame = _frame(c, 4.5)[0]
        assert (frame[PAN], frame[TILT]) == (75, 175)
        frame = _frame(c, 7.0)[0]
        assert (frame[PAN], frame[TILT]) == (150, 100)

    def test_unflagged_movement_overlap_cuts(self, play):
        a = MovementBlock(start_time=0.0, end_time=6.0, pan=50.0)
        b = MovementBlock(start_time=4.0, end_time=10.0, pan=150.0)
        c = play(_envelope(movement=[a, b]))
        assert _value(c, 5.0, PAN) == 150

    def test_speed_limiter_runs_after_the_blend(self, play):
        a = MovementBlock(start_time=0.0, end_time=6.0, pan=50.0)
        b = MovementBlock(start_time=4.0, end_time=10.0, pan=150.0,
                          crossfade=True)
        c = play(_envelope(movement=[a, b]))
        # The limit is in seconds; a late frame counts as MAX_AIM_STEP_S.
        pan_range = next(iter(c.dmx_manager.fixture_maps.values())).pan_range
        c.dmx_manager.set_max_pan_tilt_speed(
            1.01 * pan_range / 255.0 / MAX_AIM_STEP_S)      # 1 DMX a frame
        assert _value(c, 3.0, PAN) == 50
        assert _value(c, 5.0, PAN) == 51      # one DMX step toward 100


def test_defs_fixture_not_mutated(mock_fixture_def):
    # The blend table is cached on the channel map, never on the
    # shared definition dict.
    before = copy.deepcopy(mock_fixture_def)
    controller = _controller([_fixture()],
                             {"TestMfr_TestModel": mock_fixture_def})
    controller.set_light_lanes([_lane(_envelope([D(0.0, 4.0,
                                                   ramp_in=2.0)]))])
    _frame(controller, 1.0)
    controller.cleanup()
    assert mock_fixture_def == before


def test_offline_renderer_uses_the_same_resolve(mock_fixture_def):
    """The video renderer (utils/render/offline_renderer.py) schedules
    through the same stateless resolve: a ramp renders as it plays and
    the contained block stops at its own end."""
    from config.models import Song, TimelineData
    from utils.render.offline_renderer import OfflineRenderer
    fixtures = [_fixture()]
    config = _config(fixtures)
    lane = _lane(_envelope([D(0.0, 10.0, intensity=100.0),
                            D(4.0, 8.0, intensity=200.0, ramp_in=2.0)]))
    song = Song(name="S", timeline_data=TimelineData(lanes=[lane]))
    renderer = OfflineRenderer(config, song,
                               {"TestMfr_TestModel": mock_fixture_def})
    renderer._init_dmx(None)
    seen = {}
    for t in (3.0, 5.0, 7.0, 9.0):
        renderer._update_dmx_at_time(t, None)
        seen[t] = renderer._dmx_manager.dmx_state[1][DIMMER]
    assert seen == {3.0: 100, 5.0: 150, 7.0: 200, 9.0: 100}


class TestSpeedLimitOutsideACrossfade:
    """The limit holds for every movement, not only for blended ones."""

    def _limited(self, play, *blocks):
        c = play(_envelope(movement=list(blocks)))
        pan_range = next(iter(c.dmx_manager.fixture_maps.values())).pan_range
        c.dmx_manager.set_max_pan_tilt_speed(
            1.01 * pan_range / 255.0 / MAX_AIM_STEP_S)      # 1 DMX a frame
        return c

    def test_a_hard_cut_is_limited(self, play):
        c = self._limited(
            play, MovementBlock(start_time=0.0, end_time=4.0, pan=50.0),
            MovementBlock(start_time=4.0, end_time=8.0, pan=150.0))
        assert _value(c, 3.0, PAN) == 50
        assert _value(c, 5.0, PAN) == 51
        assert _value(c, 6.0, PAN) == 52


def test_fixtures_sharing_a_name_both_play(play, defs):
    """Channel maps are looked up by fixture, not by name."""
    twins = [_fixture(address=1), _fixture(address=21)]
    c = play(_envelope([D(0.0, 4.0)]), fixtures=twins)
    values = _frame(c, 1.0)[0]
    assert (values[DIMMER], values[20 + DIMMER]) == (200, 200)
