# tests/unit/test_export_live_parity.py
"""Export / live effect parity (v1.5.5 hardening, group G4).

The .qxw exporter (utils/to_xml/unified_sequence.py) used to carry its
own copy of every dimmer and movement effect next to the effects/
registries the native renderer puts on the wire, and the copies had
drifted: fade, cascade, fill and throb exported as a static look, linear_sweep
and fan exported as a parked head, pulse ignored its per-fixture phase
spread, the polygon shapes and bounce ignored the movement phase
offset, sparkle and the pixel-bar waterfall seeded their randomness
from list positions instead of the fixture name (so the exported
twinkle differed from what the rig showed, and two groups' bars could
twinkle in lockstep), and a dangling spot name skipped the target point
the native renderer falls through to.

The oracle is the native path itself: DMXManager._apply_dimmer_block /
_apply_colour_block / _apply_movement_block, sampled at the same
instant as the exporter. Values must match exactly.

Quantisation (v1.7, docs/timeline-ramps-plan.md D15): a block's level
and colour are floats (every autogen demo level is fractional, e.g.
208.675). Both sides truncate ONCE, the product of the stored level and
the effect factor (``int(block.intensity * factor)``, the colour value
times the segment factor); blended layers then fold with one half-up
rounding (D9). The export used to truncate the level before applying
the factor, so a fractional level exported one value below native
wherever the factor was below 1. The cases below run at a whole and at
a fractional level; TestFractionalLevelParity pins the reproductions.

Intentional differences, NOT covered here:
- Step quantisation: QLC+ plays the export as a chaser of fixed-length
  steps (calculate_unified_step_grid), so between two steps the export
  holds a value the native renderer keeps animating. Parity is checked
  at the sample instants only.
- Export intensity overrides (group_max_intensity) scale the export
  only; the tests run at the default 255, except
  TestFractionalLevelParity, which pins that a lower one plays like
  native playing the block at level * max / 255.
- Native pan/tilt speed limiting (set_max_pan_tilt_speed) has no
  export equivalent; it is off by default.
- Ramps, crossfades and overlaps (v1.7 stage 3, the lane-level classes
  at the end): exact at the sample instants; where the export collapses
  a linear stretch into one QLC+ fade step, within 1 DMX value of native
  through the fade.
"""

import xml.etree.ElementTree as ET

import pytest

from config.models import (
    ColourBlock, Configuration, DimmerBlock, Fixture, FixtureGroup,
    FixtureMode, MovementBlock, Spot, Universe,
)
from effects import DIMMER_REGISTRY, MOVEMENT_REGISTRY
from utils.artnet.dmx_manager import DMXManager
from utils.to_xml.unified_sequence import (
    build_unified_step, sample_dimmer_at_time, sample_movement_at_time,
)

DEF_KEY = "TestMfr_TestModel"
BAR_KEY = "TestMfr_ParityBar"
STRIP_KEY = "TestMfr_ParityStrip"
BAR_SEGMENTS = 4

# Sample instants: off-grid values so no effect sits on a cycle seam.
TIMES = [0.0, 0.13, 0.37, 0.61, 0.9, 1.27, 1.55, 2.04, 2.71, 3.33,
         4.18, 5.02, 5.77, 6.49, 7.31, 7.96]


def _mover(idx, manufacturer="TestMfr", model="TestModel",
           ftype="MH", channels=10):
    return Fixture(
        universe=1, address=1 + idx * 20, manufacturer=manufacturer,
        model=model, name=f"FX{idx}", group="Lane",
        current_mode="Standard",
        available_modes=[FixtureMode(name="Standard", channels=channels)],
        type=ftype, x=float(idx), y=0.0, z=4.0,
    )


def _config(fixtures):
    return Configuration(
        fixtures=list(fixtures),
        groups={"Lane": FixtureGroup(name="Lane", fixtures=list(fixtures))},
        universes={1: Universe(id=1, name="U1", output={})},
    )


def _bar_def():
    """A pixel bar: master dimmer + four RGB segments. The colour
    channels carry no group, so neither side mistakes them for a
    dimmer or a colour wheel."""
    channels = [{"name": "Dimmer", "preset": "IntensityMasterDimmer",
                 "group": "Intensity", "capabilities": []}]
    mode = [{"number": 0, "name": "Dimmer"}]
    for seg in range(BAR_SEGMENTS):
        for colour in ("Red", "Green", "Blue"):
            name = f"{colour} {seg + 1}"
            channels.append({"name": name, "preset": f"Intensity{colour}",
                             "group": "", "capabilities": []})
            mode.append({"number": len(mode), "name": name})
    return {"manufacturer": "TestMfr", "model": "ParityBar",
            "channels": channels,
            "modes": [{"name": "Standard", "channels": mode}]}


def _parse_step(step):
    """Step text -> {fixture_id: {channel: value}} (absent = 0)."""
    out = {}
    text = step.text or ""
    tokens = text.split(":") if text else []
    for i in range(0, len(tokens) - 1, 2):
        pairs = tokens[i + 1].split(",") if tokens[i + 1] else []
        chans = out.setdefault(int(tokens[i]), {})
        for j in range(0, len(pairs) - 1, 2):
            chans.setdefault(int(pairs[j]), int(pairs[j + 1]))
    return out


# ── dimmer: non-segmented fixtures ───────────────────────────────────

N_FIXTURES = 5

DIMMER_CASES = [
    dict(effect_type=name) for name in sorted(DIMMER_REGISTRY)
] + [
    # Non-segmented waterfall cascades across the fixtures on both
    # sides (decision 2026-10-12; native used to render it static).
    dict(effect_type="waterfall", direction="up"),
    dict(effect_type="waterfall", effect_speed="2"),
    dict(effect_type="pulse", phase_offset_per_fixture=True),
    dict(effect_type="fade", direction="out"),
    dict(effect_type="cascade", build_fraction=0.4),
    dict(effect_type="chase", chase_scope="global"),
    dict(effect_type="stroke", effect_speed="2"),
    dict(effect_type="sparkle", effect_speed="1/2"),
    dict(effect_type="random_stroke", effect_speed="1/4"),
]


def _case_id(case):
    return "-".join(f"{v}" for v in case.values())


def _single_dimmer_def(mock_fixture_def):
    """The shared mock with its dimmer in no channel group, like real
    definitions (preset IntensityMasterDimmer AND group Intensity lists
    channel 0 under both keys; both sides count it once, see
    TestIntensityGroupChannelParity)."""
    import copy
    definition = copy.deepcopy(mock_fixture_def)
    for channel in definition["channels"]:
        if channel["name"] == "Dimmer":
            channel["group"] = ""
    return definition


@pytest.fixture
def dimmer_lane(mock_fixture_def):
    fixtures = [_mover(i) for i in range(N_FIXTURES)]
    config = _config(fixtures)
    defs = {DEF_KEY: _single_dimmer_def(mock_fixture_def)}
    manager = DMXManager(config, defs)
    id_map = {(f.universe, f.address): i for i, f in enumerate(fixtures)}
    return fixtures, manager, defs, id_map


def _dimmer_block(**kw):
    params = dict(start_time=0.0, end_time=8.0, intensity=200.0)
    params.update(kw)
    return DimmerBlock(**params)


def _native_dimmer(manager, fixture, block, time_s, idx, total):
    fmap = manager.fixture_maps[fixture.name]
    manager.clear_all_dmx()
    manager._apply_dimmer_block(fmap, block, time_s, idx, total)
    universe, channel = fmap.get_absolute_address(fmap.dimmer_channels[0])
    return manager.dmx_state[universe][channel]


# A whole level and a fractional one (club_band's autogen level).
LEVELS = [200.0, 208.675]


@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize("case", DIMMER_CASES, ids=_case_id)
def test_exported_dimmer_matches_native(dimmer_lane, case, level):
    fixtures, manager, defs, id_map = dimmer_lane
    block = _dimmer_block(intensity=level, **case)
    mismatches = []
    for time_s in TIMES:
        step = build_unified_step(
            0, time_s, 50, fixtures, id_map, defs, [block], [], [], [],
            1, all_lane_fixtures=fixtures, bpm=120.0)
        exported = _parse_step(step)
        for idx, fixture in enumerate(fixtures):
            native = _native_dimmer(manager, fixture, block, time_s,
                                    idx, len(fixtures))
            got = exported.get(id_map[(fixture.universe, fixture.address)],
                               {}).get(0, 0)
            if got != native:
                mismatches.append((time_s, idx, got, native))
    assert not mismatches, f"(t, fixture, export, native): {mismatches[:6]}"


def test_sampler_seeds_sparkle_from_the_fixture_name():
    """The randomness is keyed to the fixture, not to where the
    fixture happens to sit in a list."""
    block = _dimmer_block(effect_type="sparkle", intensity=255.0)
    a = [sample_dimmer_at_time(t, [block], 0, 4, 0, 1, fixture_name="FX9")
         for t in TIMES]
    b = [sample_dimmer_at_time(t, [block], 3, 4, 0, 1, fixture_name="FX9")
         for t in TIMES]
    c = [sample_dimmer_at_time(t, [block], 0, 4, 0, 1, fixture_name="FX8")
         for t in TIMES]
    assert a == b
    assert a != c


def test_unknown_effect_exports_static_like_native(dimmer_lane):
    fixtures, manager, defs, id_map = dimmer_lane
    block = _dimmer_block(effect_type="no_such_effect")
    assert sample_dimmer_at_time(1.0, [block], 0, 5, 0, 1) == 200
    assert _native_dimmer(manager, fixtures[0], block, 1.0, 0, 5) == 200


class TestNonSegmentedWaterfall:
    """Decision 2026-10-12: a waterfall on fixtures without segments
    sweeps across the lane's fixtures, natively AND in the export (the
    parity cases above compare them value for value). Native used to
    render it static while the export cascaded with a pseudo-random
    phase per fixture."""

    def test_native_cascades_across_fixtures(self, dimmer_lane):
        fixtures, manager, _, _ = dimmer_lane
        block = _dimmer_block(effect_type="waterfall")
        levels = [_native_dimmer(manager, fixture, block, 0.0, idx,
                                 len(fixtures))
                  for idx, fixture in enumerate(fixtures)]
        # direction "down" starts on the last fixture at full level.
        assert levels[-1] == 200
        assert len(set(levels)) == len(levels)


# ── dimmer: segmented pixel bars (sparkle + waterfall) ───────────────

@pytest.fixture
def bar_lane():
    fixtures = [_mover(i, model="ParityBar", ftype="PIXELBAR",
                       channels=1 + 3 * BAR_SEGMENTS) for i in range(3)]
    config = _config(fixtures)
    defs = {BAR_KEY: _bar_def()}
    manager = DMXManager(config, defs)
    id_map = {(f.universe, f.address): 10 + i
              for i, f in enumerate(fixtures)}
    return fixtures, manager, defs, id_map


# Every dimmer effect runs per segment on bars and sunstrips, natively
# and in the export (decision 2026-10-12; the export used to do this for
# sparkle and waterfall on RGB bars only).
SEGMENT_CASES = [
    dict(effect_type=name) for name in sorted(DIMMER_REGISTRY)
] + [
    dict(effect_type="sparkle", effect_speed="2"),
    dict(effect_type="waterfall", direction="up", effect_speed="1/2"),
    dict(effect_type="chase", chase_scope="global"),
    dict(effect_type="fade", direction="out"),
    dict(effect_type="pulse", phase_offset_per_fixture=True),
]


# Whole colour values, and fractional ones (the segment factor scales
# the stored value, truncated once).
BAR_COLOURS = [(200.0, 120.0, 60.0), (200.6, 120.5, 59.9)]


@pytest.mark.parametrize("rgb", BAR_COLOURS)
@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize("case", SEGMENT_CASES, ids=_case_id)
def test_exported_pixel_bar_matches_native(bar_lane, case, level, rgb):
    fixtures, manager, defs, id_map = bar_lane
    block = _dimmer_block(intensity=level, **case)
    colour = ColourBlock(start_time=0.0, end_time=8.0, red=rgb[0],
                         green=rgb[1], blue=rgb[2], white=0.0)
    n_channels = 1 + 3 * BAR_SEGMENTS
    mismatches = []
    for time_s in TIMES:
        step = build_unified_step(
            0, time_s, 50, fixtures, id_map, defs, [block], [colour],
            [], [], 1, all_lane_fixtures=fixtures, bpm=120.0)
        exported = _parse_step(step)
        for idx, fixture in enumerate(fixtures):
            fmap = manager.fixture_maps[fixture.name]
            manager.clear_all_dmx()
            manager._apply_dimmer_block(fmap, block, time_s, idx,
                                        len(fixtures))
            manager._apply_colour_block(fmap, colour, time_s)
            got = exported.get(id_map[(fixture.universe, fixture.address)],
                               {})
            for ch in range(n_channels):
                universe, channel = fmap.get_absolute_address(ch)
                native = manager.dmx_state[universe][channel]
                if got.get(ch, 0) != native:
                    mismatches.append((time_s, idx, ch, got.get(ch, 0),
                                       native))
    assert not mismatches, \
        f"(t, fixture, channel, export, native): {mismatches[:6]}"


def _strip_def():
    """A sunstrip: dimmer-only segments, one IntensityDimmer channel per
    cell and nothing else (no group, so no channel is listed twice)."""
    channels = [{"name": f"Dimmer {seg + 1}", "preset": "IntensityDimmer",
                 "group": "", "capabilities": []}
                for seg in range(STRIP_SEGMENTS)]
    mode = [{"number": i, "name": c["name"]} for i, c in enumerate(channels)]
    return {"manufacturer": "TestMfr", "model": "ParityStrip",
            "channels": channels,
            "modes": [{"name": "Standard", "channels": mode}]}


STRIP_SEGMENTS = 6


@pytest.fixture
def strip_lane():
    fixtures = [_mover(i, model="ParityStrip", ftype="SUNSTRIP",
                       channels=STRIP_SEGMENTS) for i in range(3)]
    config = _config(fixtures)
    defs = {STRIP_KEY: _strip_def()}
    manager = DMXManager(config, defs)
    id_map = {(f.universe, f.address): 20 + i
              for i, f in enumerate(fixtures)}
    return fixtures, manager, defs, id_map


@pytest.mark.parametrize("level", LEVELS)
@pytest.mark.parametrize("case", SEGMENT_CASES, ids=_case_id)
def test_exported_sunstrip_matches_native(strip_lane, case, level):
    fixtures, manager, defs, id_map = strip_lane
    block = _dimmer_block(intensity=level, **case)
    mismatches = []
    for time_s in TIMES:
        step = build_unified_step(
            0, time_s, 50, fixtures, id_map, defs, [block], [], [], [],
            1, all_lane_fixtures=fixtures, bpm=120.0)
        exported = _parse_step(step)
        for idx, fixture in enumerate(fixtures):
            fmap = manager.fixture_maps[fixture.name]
            manager.clear_all_dmx()
            manager._apply_dimmer_block(fmap, block, time_s, idx,
                                        len(fixtures))
            got = exported.get(id_map[(fixture.universe, fixture.address)],
                               {})
            for ch in range(STRIP_SEGMENTS):
                universe, channel = fmap.get_absolute_address(ch)
                native = manager.dmx_state[universe][channel]
                if got.get(ch, 0) != native:
                    mismatches.append((time_s, idx, ch, got.get(ch, 0),
                                       native))
    assert not mismatches, \
        f"(t, fixture, channel, export, native): {mismatches[:6]}"


def test_sunstrip_effect_differs_along_the_strip(strip_lane):
    """The export really animates the cells, not one value per strip."""
    fixtures, manager, defs, id_map = strip_lane
    block = _dimmer_block(effect_type="chase")
    step = build_unified_step(
        0, 0.37, 50, fixtures, id_map, defs, [block], [], [], [],
        1, all_lane_fixtures=fixtures, bpm=120.0)
    cells = _parse_step(step)[20]
    assert len({cells.get(ch, 0) for ch in range(STRIP_SEGMENTS)}) > 1


# ── movement ─────────────────────────────────────────────────────────

MOVEMENT_CASES = [
    dict(effect_type=name) for name in sorted(MOVEMENT_REGISTRY)
] + [
    dict(effect_type=name, phase_offset_enabled=True,
         phase_offset_degrees=90.0)
    for name in sorted(MOVEMENT_REGISTRY)
] + [
    dict(effect_type="lissajous", lissajous_ratio="3:2"),
    dict(effect_type="circle", effect_speed="4"),
    dict(effect_type="square", effect_speed="2", phase_offset_enabled=True,
         phase_offset_degrees=45.0),
]


@pytest.fixture
def mover_lane(mock_fixture_def):
    fixtures = [_mover(i) for i in range(3)]
    manager = DMXManager(_config(fixtures), {DEF_KEY: mock_fixture_def})
    return fixtures, manager


def _movement_block(**kw):
    params = dict(start_time=0.0, end_time=8.0, pan=120.0, tilt=110.0,
                  pan_amplitude=40.0, tilt_amplitude=30.0)
    params.update(kw)
    return MovementBlock(**params)


@pytest.mark.parametrize("case", MOVEMENT_CASES, ids=_case_id)
def test_exported_movement_matches_native(mover_lane, case):
    fixtures, manager = mover_lane
    block = _movement_block(**case)
    mismatches = []
    for time_s in TIMES:
        for idx, fixture in enumerate(fixtures):
            fmap = manager.fixture_maps[fixture.name]
            manager.clear_all_dmx()
            manager._apply_movement_block(fmap, block, time_s, idx,
                                          len(fixtures))
            pan_u, pan_ch = fmap.get_absolute_address(fmap.pan_channels[0])
            tilt_u, tilt_ch = fmap.get_absolute_address(
                fmap.tilt_channels[0])
            native = (manager.dmx_state[pan_u][pan_ch],
                      manager.dmx_state[tilt_u][tilt_ch])
            # fixture=None: solver-space values, no yoke conversion
            # (the native state above is solver space too).
            exported = sample_movement_at_time(
                time_s, [block], idx, len(fixtures), 0, 1, bpm=120.0,
                signature="4/4")
            if tuple(exported) != tuple(native):
                mismatches.append((time_s, idx, exported, native))
    assert not mismatches, f"(t, fixture, export, native): {mismatches[:6]}"


@pytest.mark.parametrize("signature", ["2/4", "3/4", "6/8", "7/8"])
@pytest.mark.parametrize("effect", ["circle", "fan", "figure_8"])
def test_exported_movement_ignores_the_meter_like_native(
        mover_lane, signature, effect):
    """Decision 2026-10-12: movement counts in beats (4 per bar unit)
    whatever the part's time signature, as native playback always did.
    The export used to measure the bar in the part's meter, so a 2/4
    part exported its movement twice as fast as the rig played it."""
    fixtures, manager = mover_lane
    block = _movement_block(effect_type=effect)
    mismatches = []
    for time_s in TIMES:
        for idx, fixture in enumerate(fixtures):
            fmap = manager.fixture_maps[fixture.name]
            manager.clear_all_dmx()
            manager._apply_movement_block(fmap, block, time_s, idx,
                                          len(fixtures))
            pan_u, pan_ch = fmap.get_absolute_address(fmap.pan_channels[0])
            tilt_u, tilt_ch = fmap.get_absolute_address(
                fmap.tilt_channels[0])
            native = (manager.dmx_state[pan_u][pan_ch],
                      manager.dmx_state[tilt_u][tilt_ch])
            exported = sample_movement_at_time(
                time_s, [block], idx, len(fixtures), 0, 1, bpm=120.0,
                signature=signature)
            if tuple(exported) != tuple(native):
                mismatches.append((time_s, idx, exported, native))
    assert not mismatches, f"(t, fixture, export, native): {mismatches[:6]}"


class TestDanglingSpotFallsThroughToPoint:
    """A spot name this config does not know (a morphed show carrying
    rig A's spot names) continues to target_point in the export too,
    like the native renderer since 2026-07-16."""

    def _setup(self):
        fixture = Fixture(
            universe=1, address=1, manufacturer="NoSuchMfr_parity",
            model="StepMover", name="MH1", group="Lane",
            current_mode="Standard",
            available_modes=[FixtureMode(name="Standard", channels=10)],
            type="MH", x=-1.0, y=0.0, z=4.0)
        config = _config([fixture])
        config.spots = {"Mark": Spot(name="Mark", x=1.0, y=-2.0, z=0.0)}
        return fixture, config

    def _sample(self, config, fixture, block):
        return sample_movement_at_time(
            0.0, [block], 0, 1, 0, 1, bpm=120.0, signature="4/4",
            config=config, fixture=fixture)

    def test_dangling_spot_uses_the_point(self):
        fixture, config = self._setup()
        point = [1.0, -2.0, 0.0]
        via_point = self._sample(config, fixture,
                                 _movement_block(effect_type="static",
                                                 target_point=point))
        dangling = self._sample(config, fixture, _movement_block(
            effect_type="static", target_spot_name="NoSuchSpot",
            target_point=point, pan=10.0, tilt=10.0))
        manual = self._sample(config, fixture, _movement_block(
            effect_type="static", pan=10.0, tilt=10.0))
        assert dangling == via_point
        assert dangling != manual

    def test_dangling_spot_without_point_stays_manual(self):
        fixture, config = self._setup()
        dangling = self._sample(config, fixture, _movement_block(
            effect_type="static", target_spot_name="NoSuchSpot",
            pan=10.0, tilt=10.0))
        manual = self._sample(config, fixture, _movement_block(
            effect_type="static", pan=10.0, tilt=10.0))
        assert dangling == manual


# ── step grid resolution for the newly exported effects ──────────────

@pytest.mark.parametrize("effect, max_step_ms", [
    ("throb", 500 / 8),      # per-beat decay: 8 steps per beat
    ("fade", 2000 / 16),     # ramps: 16 steps per bar
    ("cascade", 2000 / 16),
])
def test_step_grid_resolves_the_effect(effect, max_step_ms):
    """Sampled once per beat, throb sits on its attack peak every step
    (a static look again) and the fade/cascade ramps become stairs."""
    from utils.to_xml.unified_sequence import calculate_unified_step_grid
    block = _dimmer_block(effect_type=effect)
    _, step_ms = calculate_unified_step_grid([block], [], [], [], 120.0)
    assert step_ms <= max_step_ms


def test_single_fixture_wave_matches_native(dimmer_lane):
    """A one-fixture wave used to run an export-only breathing curve
    that ran in the opposite phase to native."""
    fixtures, manager, defs, id_map = dimmer_lane
    block = _dimmer_block(effect_type="wave")
    for time_s in TIMES:
        exported = sample_dimmer_at_time(time_s, [block], 0, 1, 0, 1,
                                         fixture_name=fixtures[0].name)
        native = _native_dimmer(manager, fixtures[0], block, time_s, 0, 1)
        assert exported == native, time_s


# ── colour channels: lime, and a dimmer without a colour block ───────

PAR_KEY = "TestMfr_ParityPar"
PAR_CHANNELS = [
    ("Dimmer", "IntensityMasterDimmer", ""),
    ("Red", "IntensityRed", ""),
    ("Green", "IntensityGreen", ""),
    ("Blue", "IntensityBlue", ""),
    ("White", "IntensityWhite", ""),
    ("Amber", "IntensityAmber", ""),
    ("UV", "IntensityUV", ""),
    ("Lime", "IntensityLime", ""),
    ("Colour Wheel", "ColorWheel", "Colour"),
]


def _par_def():
    """A colour-mixing par with every additive colour the native map
    knows, lime included, plus a colour wheel. The intensity channels
    carry no group (a "Colour" group would also list them as wheel
    channels on both sides, see tests/unit/test_dmx_masks.py)."""
    return {
        "manufacturer": "TestMfr", "model": "ParityPar",
        "channels": [{"name": name, "preset": preset, "group": group,
                      "capabilities": []}
                     for name, preset, group in PAR_CHANNELS],
        "modes": [{"name": "Standard", "channels": [
            {"number": i, "name": name}
            for i, (name, _, _) in enumerate(PAR_CHANNELS)]}],
    }


@pytest.fixture
def par_lane():
    fixtures = [_mover(i, model="ParityPar", ftype="PAR",
                       channels=len(PAR_CHANNELS)) for i in range(2)]
    config = _config(fixtures)
    defs = {PAR_KEY: _par_def()}
    manager = DMXManager(config, defs)
    id_map = {(f.universe, f.address): 20 + i
              for i, f in enumerate(fixtures)}
    return fixtures, manager, defs, id_map


def _par_mismatches(par_lane, dimmer, colour):
    """Every channel of every par, export vs native, at TIMES."""
    fixtures, manager, defs, id_map = par_lane
    colour_blocks = [colour] if colour is not None else []
    mismatches = []
    for time_s in TIMES:
        step = build_unified_step(
            0, time_s, 50, fixtures, id_map, defs, [dimmer], colour_blocks,
            [], [], 1, all_lane_fixtures=fixtures, bpm=120.0)
        exported = _parse_step(step)
        for idx, fixture in enumerate(fixtures):
            fmap = manager.fixture_maps[fixture.name]
            manager.clear_all_dmx()
            manager._apply_dimmer_block(fmap, dimmer, time_s, idx,
                                        len(fixtures))
            if colour is not None:
                manager._apply_colour_block(fmap, colour, time_s)
            got = exported.get(id_map[(fixture.universe, fixture.address)],
                               {})
            for ch in range(len(PAR_CHANNELS)):
                universe, channel = fmap.get_absolute_address(ch)
                native = manager.dmx_state[universe][channel]
                if got.get(ch, 0) != native:
                    mismatches.append((time_s, idx, PAR_CHANNELS[ch][0],
                                       got.get(ch, 0), native))
    return mismatches


def test_exported_colour_mix_matches_native_including_lime(par_lane):
    """The export never wrote IntensityLime; native does."""
    colour = ColourBlock(start_time=0.0, end_time=8.0, red=200.0,
                         green=120.0, blue=60.0, white=30.0, amber=90.0,
                         uv=15.0, lime=170.0)
    mismatches = _par_mismatches(par_lane, _dimmer_block(), colour)
    assert not mismatches, \
        f"(t, fixture, channel, export, native): {mismatches[:6]}"


def test_dimmer_without_colour_block_stays_dark_like_native(par_lane):
    """Native writes no colour without a colour block; the export used
    to light the fixture full white (decision 2026-10-13: dark)."""
    mismatches = _par_mismatches(par_lane, _dimmer_block(), None)
    assert not mismatches, \
        f"(t, fixture, channel, export, native): {mismatches[:6]}"



# ── lane level: ramps, crossfades, legacy overlaps (v1.7 stage 3) ────
#
# docs/timeline-ramps-plan.md D2-D6, D11. The oracle is native playback
# scheduling a whole lane (DMXManager.schedule_lane -> the shared
# timeline sampler -> update_dmx); the export side is the lane-sampled
# segment (unified_sequence.generate_lane_segment_steps). Uncollapsed,
# every step equals the native frame at its start instant, on every
# channel. Collapsed (step_fades), what QLC+ plays (the FadeIn model,
# step_fades.playback_values_at) stays within 1 DMX value of native at
# off-grid instants inside every fade step.

from config.models import LightBlock  # noqa: E402
from utils.to_xml.step_fades import playback_values_at  # noqa: E402
from utils.to_xml.unified_sequence import (  # noqa: E402
    LaneSampler, generate_lane_segment_steps, lane_segments,
    segment_step_times,
)

DIM_KEY = "TestMfr_ParityDim"


def _dim_def():
    """A single-channel dimmer (no LTP channel: a fade from dark may
    start on a sequence's first step)."""
    return {"manufacturer": "TestMfr", "model": "ParityDim",
            "channels": [{"name": "Dimmer", "preset": "IntensityDimmer",
                          "group": "", "capabilities": []}],
            "modes": [{"name": "Standard",
                       "channels": [{"number": 0, "name": "Dimmer"}]}]}


def _env(*blocks):
    env = LightBlock(start_time=min(b.start_time for b in blocks),
                     end_time=max(b.end_time for b in blocks),
                     effect_name="")
    for block in blocks:
        if isinstance(block, DimmerBlock):
            env.dimmer_blocks.append(block)
        elif isinstance(block, ColourBlock):
            env.colour_blocks.append(block)
        else:
            env.movement_blocks.append(block)
    return env


class _LaneRig:
    """Fixtures, definitions, a native manager and an export id map."""

    def __init__(self, fixtures, defs, n_channels):
        self.fixtures = fixtures
        self.defs = defs
        self.n_channels = n_channels
        self.manager = DMXManager(_config(fixtures), defs,
                                  emit_safe_idle=False)
        self.id_map = {(f.universe, f.address): 30 + i
                       for i, f in enumerate(fixtures)}

    def native(self, envelopes, time_s):
        """{(fixture id, channel): value} of the native frame."""
        manager = self.manager
        manager.clear_active_blocks()
        manager.schedule_lane("L", self.fixtures, envelopes, time_s)
        manager.update_dmx(time_s)
        out = {}
        for fixture in self.fixtures:
            fmap = manager.fixture_maps[fixture.name]
            fid = self.id_map[(fixture.universe, fixture.address)]
            for ch in range(self.n_channels):
                universe, channel = fmap.get_absolute_address(ch)
                out[(fid, ch)] = manager.dmx_state[universe][channel]
        return out

    def export(self, envelopes, collapse):
        sampler = LaneSampler(envelopes)
        (segment,) = lane_segments(envelopes)
        steps, start_ms = generate_lane_segment_steps(
            self.fixtures, self.id_map, self.defs, sampler, segment,
            bpm=120.0, all_lane_fixtures=self.fixtures, collapse=collapse)
        return steps, start_ms


def _step_starts(steps, start_ms):
    starts, at = [], start_ms
    for step in steps:
        starts.append(at)
        at += int(step.get("FadeIn")) + int(step.get("Hold"))
    return starts, at


def _exported(step, fids, n_channels):
    parsed = _parse_step(step)
    return {(fid, ch): parsed.get(fid, {}).get(ch, 0)
            for fid in fids for ch in range(n_channels)}


def _sample_mismatches(rig, envelopes, channels=None):
    """Uncollapsed export vs native at every step start."""
    steps, start_ms = rig.export(envelopes, collapse=False)
    starts, _ = _step_starts(steps, start_ms)
    fids = sorted(rig.id_map.values())
    bad = []
    for step, at in zip(steps, starts):
        native = rig.native(envelopes, at / 1000.0)
        got = _exported(step, fids, rig.n_channels)
        for key, value in native.items():
            if channels is not None and key[1] not in channels:
                continue
            if got[key] != value:
                bad.append((at, key, got[key], value))
    return bad, steps


def _fade_mismatches(rig, envelopes, channels=None, probe_ms=7):
    """Collapsed export (QLC+ fade model) vs native, at off-grid
    instants inside every fade step. Returns (mismatches, steps)."""
    steps, start_ms = rig.export(envelopes, collapse=True)
    starts, _ = _step_starts(steps, start_ms)
    bad = []
    for step, at in zip(steps, starts):
        fade = int(step.get("FadeIn"))
        for t_ms in range(at + 1, at + fade, probe_ms):
            model = playback_values_at(steps, start_ms, t_ms)
            native = rig.native(envelopes, t_ms / 1000.0)
            for key, value in native.items():
                if channels is not None and key[1] not in channels:
                    continue
                if abs(model.get(key, 0) - value) > 1.0 + 1e-6:
                    bad.append((t_ms, key, round(model.get(key, 0), 2),
                                value))
    return bad, steps


def _fades(steps):
    return [int(s.get("FadeIn")) for s in steps if int(s.get("FadeIn"))]


@pytest.fixture
def par_rig():
    fixtures = [_mover(i, model="ParityPar", ftype="PAR",
                       channels=len(PAR_CHANNELS)) for i in range(2)]
    return _LaneRig(fixtures, {PAR_KEY: _par_def()}, len(PAR_CHANNELS))


@pytest.fixture
def dim_rig():
    fixtures = [_mover(i, model="ParityDim", ftype="PAR", channels=1)
                for i in range(2)]
    return _LaneRig(fixtures, {DIM_KEY: _dim_def()}, 1)


@pytest.fixture
def bar_rig():
    fixtures = [_mover(i, model="ParityBar", ftype="PIXELBAR",
                       channels=1 + 3 * BAR_SEGMENTS) for i in range(2)]
    return _LaneRig(fixtures, {BAR_KEY: _bar_def()}, 1 + 3 * BAR_SEGMENTS)


@pytest.fixture
def mover_rig(mock_fixture_def):
    fixtures = [_mover(i) for i in range(2)]
    return _LaneRig(fixtures, {DEF_KEY: mock_fixture_def}, 10)


@pytest.fixture
def coarse_mover_rig(mock_fixture_def):
    """mover_rig's fixture in a mode without the fine channels."""
    import copy
    definition = copy.deepcopy(mock_fixture_def)
    definition["modes"][0]["channels"] = [
        ch for ch in definition["modes"][0]["channels"]
        if "Fine" not in ch["name"]]
    fixtures = [_mover(i) for i in range(2)]
    return _LaneRig(fixtures, {DEF_KEY: definition}, 8)


def _colour(start, end, **kw):
    params = dict(red=255.0, green=100.0, blue=0.0, white=0.0)
    params.update(kw)
    return ColourBlock(start_time=start, end_time=end, **params)


class TestRampParity:
    def test_dimmer_ramps_over_a_lit_colour(self, par_rig):
        lane = [_env(_dimmer_block(end_time=4.0, ramp_in=1.0, ramp_out=0.5),
                     _colour(0.0, 4.0))]
        bad, steps = _sample_mismatches(par_rig, lane)
        assert not bad, bad[:6]
        assert len(steps) > 20               # the ramps are sampled
        bad, collapsed = _fade_mismatches(par_rig, lane)
        assert not bad, bad[:6]
        # The ramp in starts the sequence (QLC+ would fade every
        # channel from the previous output there), so it stays
        # sampled; the ramp out runs inside the sequence and collapses.
        assert _fades(collapsed) == [459]

    def test_colour_ramp_fades_from_black(self, par_rig):
        lane = [_env(_dimmer_block(end_time=6.0),
                     _colour(0.0, 6.0, ramp_in=2.0, ramp_out=2.0))]
        bad, _ = _sample_mismatches(par_rig, lane)
        assert not bad, bad[:6]
        bad, _ = _fade_mismatches(par_rig, lane)
        assert not bad, bad[:6]

    def test_ramp_inside_a_segment_collapses_to_a_fade(self, par_rig):
        """Containment with ramps: B fades in over A and back out, both
        fades run inside the sequence, so each is ONE step."""
        lane = [_env(_dimmer_block(end_time=8.0, intensity=100.0),
                     _dimmer_block(start_time=2.0, end_time=6.0,
                                   intensity=220.0, ramp_in=1.0,
                                   ramp_out=1.0),
                     _colour(0.0, 8.0))]
        bad, _ = _sample_mismatches(par_rig, lane)
        assert not bad, bad[:6]
        bad, collapsed = _fade_mismatches(par_rig, lane)
        assert not bad, bad[:6]
        assert _fades(collapsed) == [1000, 1000]
        assert len(collapsed) == 3          # A, fade to B, fade to A

    def test_fade_from_dark_collapses_on_the_first_step(self, dim_rig):
        """A lone dimmer fading in from 0 on intensity-only fixtures:
        the fade from 0 survives zero-skip (the first sample is dark,
        so its text is empty) and the whole block is two steps."""
        lane = [_env(_dimmer_block(end_time=4.0, ramp_in=1.0,
                                   ramp_out=1.0))]
        raw, start_ms = dim_rig.export(lane, collapse=False)
        assert raw[0].text == ""
        bad, collapsed = _fade_mismatches(dim_rig, lane)
        assert not bad, bad[:6]
        assert len(collapsed) == 2
        assert _fades(collapsed) == [1000, 960]

    @pytest.mark.parametrize("effect", ["pulse", "strobe", "sparkle"])
    def test_animated_effect_under_a_ramp_keeps_its_samples(
            self, dim_rig, effect):
        lane = [_env(_dimmer_block(start_time=1.0, end_time=5.0,
                                   effect_type=effect, ramp_in=2.0),
                     _dimmer_block(start_time=0.0, end_time=1.0,
                                   intensity=50.0))]
        bad, _ = _sample_mismatches(dim_rig, lane)
        assert not bad, bad[:6]
        _, collapsed = _fade_mismatches(dim_rig, lane)
        assert _fades(collapsed) == []

    def test_pixel_bar_ramp(self, bar_rig):
        lane = [_env(_dimmer_block(end_time=4.0, effect_type="chase",
                                   ramp_in=1.0),
                     _dimmer_block(start_time=4.0, end_time=8.0,
                                   ramp_out=2.0),
                     _colour(0.0, 8.0, blue=60.0))]
        bad, _ = _sample_mismatches(bar_rig, lane)
        assert not bad, bad[:6]
        bad, _ = _fade_mismatches(bar_rig, lane)
        assert not bad, bad[:6]


class TestCrossfadeParity:
    def test_segue_across_envelopes_is_one_sequence(self, par_rig):
        a = _env(_dimmer_block(end_time=6.0), _colour(0.0, 6.0))
        b = _env(_dimmer_block(start_time=4.0, end_time=10.0,
                               intensity=120.0, crossfade=True),
                 _colour(4.0, 10.0, red=0.0, blue=255.0, crossfade=True))
        lane = [a, b]
        assert lane_segments(lane) == [[a, b]]
        bad, _ = _sample_mismatches(par_rig, lane)
        assert not bad, bad[:6]
        bad, collapsed = _fade_mismatches(par_rig, lane)
        assert not bad, bad[:6]
        assert _fades(collapsed) == [2000]

    def test_crossfade_inside_one_envelope(self, par_rig):
        lane = [_env(_dimmer_block(end_time=5.0, intensity=60.0),
                     _dimmer_block(start_time=3.0, end_time=8.0,
                                   intensity=240.0, crossfade=True),
                     _colour(0.0, 8.0))]
        bad, _ = _sample_mismatches(par_rig, lane)
        assert not bad, bad[:6]
        bad, collapsed = _fade_mismatches(par_rig, lane)
        assert not bad, bad[:6]
        assert _fades(collapsed) == [2000]

    def test_movement_crossfade_interpolates_in_solver_space(
            self, coarse_mover_rig):
        a = _env(_movement_block(end_time=6.0, effect_type="static",
                                 pan=40.0, tilt=200.0))
        b = _env(_movement_block(start_time=4.0, end_time=10.0,
                                 effect_type="static", pan=220.0,
                                 tilt=30.0, crossfade=True))
        bad, _ = _sample_mismatches(coarse_mover_rig, [a, b],
                                    channels={5, 6})
        assert not bad, bad[:6]
        bad, collapsed = _fade_mismatches(coarse_mover_rig, [a, b],
                                          channels={5, 6})
        assert not bad, bad[:6]
        assert _fades(collapsed) == [2000]

    def test_movement_crossfade_with_fine_channels_stays_sampled(
            self, mover_rig):
        """docs/yoke-export-parity-plan.md Stage 4: native writes the
        crossfade's solver value at 16 bits, so on a mode with fine
        channels the fine byte carries the fraction and moves every
        frame. The export writes the same fine bytes (an unconverted
        mover passes them through) and keeps the crossfade sampled
        (step_fades hold_keys): a QLC+ fade of a fine channel would not
        follow the fraction."""
        a = _env(_movement_block(end_time=6.0, effect_type="static",
                                 pan=40.0, tilt=200.0))
        b = _env(_movement_block(start_time=4.0, end_time=10.0,
                                 effect_type="static", pan=220.0,
                                 tilt=30.0, crossfade=True))
        bad, steps = _sample_mismatches(mover_rig, [a, b],
                                        channels={5, 6, 7, 8})
        assert not bad, bad[:6]
        fine_values = {parse_step_values(step.text).get((30, 7))
                       for step in steps}
        assert len(fine_values - {None}) >= 3, fine_values
        _, collapsed = _fade_mismatches(mover_rig, [a, b],
                                        channels={5, 6, 7, 8})
        assert _fades(collapsed) == []

    def test_moving_shape_crossfade_stays_sampled(self, mover_rig):
        a = _env(_movement_block(end_time=6.0, effect_type="circle"))
        b = _env(_movement_block(start_time=4.0, end_time=10.0,
                                 effect_type="static", pan=220.0,
                                 tilt=30.0, crossfade=True))
        bad, _ = _sample_mismatches(mover_rig, [a, b], channels={5, 6})
        assert not bad, bad[:6]
        _, collapsed = _fade_mismatches(mover_rig, [a, b], channels={5, 6})
        assert _fades(collapsed) == []

    def test_segue_across_a_tempo_change_samples_each_step_tempo(
            self, dim_rig):
        """A crossfade cluster spanning a part boundary with a tempo
        change: every step samples with the tempo at its own time, as
        native does, so the later pulse runs at its part's BPM (review
        fix: the whole cluster used to run at the earliest block's
        tempo)."""
        from config.models import ShowPart
        from timeline.song_structure import SongStructure
        structure = SongStructure()
        structure.load_from_show_parts([
            ShowPart("A", "#ffffff", "4/4", 120.0, 4, "instant"),
            ShowPart("B", "#ffffff", "4/4", 170.0, 8, "instant")])
        dim_rig.manager.song_structure = structure
        a = _env(_dimmer_block(end_time=8.5, intensity=100.0))
        b = _env(_dimmer_block(start_time=8.0, end_time=16.0,
                               intensity=255.0, effect_type="pulse",
                               crossfade=True))
        lane = [a, b]
        (segment,) = lane_segments(lane)

        def tempo_at(t):
            return structure.get_bpm_at_time(t), "4/4"

        steps, start_ms = generate_lane_segment_steps(
            dim_rig.fixtures, dim_rig.id_map, dim_rig.defs,
            LaneSampler(lane), segment, bpm=120.0,
            all_lane_fixtures=dim_rig.fixtures, collapse=False,
            tempo_at=tempo_at)
        starts, _ = _step_starts(steps, start_ms)
        fids = sorted(dim_rig.id_map.values())
        bad = [at for step, at in zip(steps, starts)
               if _exported(step, fids, 1) != dim_rig.native(lane,
                                                            at / 1000.0)]
        assert len([at for at in starts if at >= 9000]) > 40
        assert not bad, bad[:6]


class TestLegacyOverlapParity:
    """Unflagged, unramped overlaps follow D5 on both sides: latest
    start wins while active, the block below resumes at its end."""

    def test_contained_block_ends_on_time(self, par_rig):
        lane = [_env(_dimmer_block(end_time=8.0, intensity=100.0),
                     _dimmer_block(start_time=2.0, end_time=4.0,
                                   intensity=200.0),
                     _colour(0.0, 8.0))]
        bad, steps = _sample_mismatches(par_rig, lane)
        assert not bad, bad[:6]
        levels = [_parse_step(s)[30][0] for s in
                  par_rig.export(lane, collapse=True)[0]]
        assert levels == [100, 200, 100]

    def test_head_overlap_cuts_hard(self, par_rig):
        a = _env(_dimmer_block(end_time=6.0, intensity=100.0),
                 _colour(0.0, 6.0))
        b = _env(_dimmer_block(start_time=4.0, end_time=10.0,
                               intensity=200.0),
                 _colour(4.0, 10.0, red=0.0, blue=255.0))
        bad, _ = _sample_mismatches(par_rig, [a, b])
        assert not bad, bad[:6]
        steps, _ = par_rig.export([a, b], collapse=True)
        assert _fades(steps) == []
        assert len(steps) == 2

    def test_same_start_later_block_wins(self, par_rig):
        lane = [_env(_dimmer_block(end_time=4.0, intensity=100.0),
                     _dimmer_block(end_time=4.0, intensity=200.0),
                     _colour(0.0, 4.0))]
        bad, steps = _sample_mismatches(par_rig, lane)
        assert not bad, bad[:6]
        assert _parse_step(steps[0])[30][0] == 200

    def test_grid_has_every_block_edge(self, par_rig):
        """The lane-sampled grid samples at every block start and end,
        so a static block inside a static envelope is never lost (the
        envelope path's one-step defect does not apply here)."""
        lane = [_env(_dimmer_block(end_time=8.0, intensity=100.0),
                     _dimmer_block(start_time=2.5, end_time=3.25,
                                   intensity=200.0))]
        times, cuts, _, start_ms, end_ms = segment_step_times(
            LaneSampler(lane), lane, 120.0)
        assert {0, 2500, 3250} <= set(times)
        assert end_ms in cuts


# ── envelope path: all-static envelopes (v1.7, plan Open items) ─────
#
# A clean envelope (no ramps, no sublane overlap, no overlapping
# neighbour) keeps the envelope path: the uniform grid of
# calculate_unified_step_grid. With every block static that grid is ONE
# step, so a second static block inside the envelope (different values,
# later start) used to be lost. The step times now include every inner
# block edge; native playback is the reference. Each row of the table
# is (rig, blocks, channels compared or None for all).

from utils.to_xml.unified_sequence import (  # noqa: E402
    envelope_bounds, generate_unified_sequence_steps, needs_lane_sampling,
)


def _static_move(start, end, pan, tilt):
    return MovementBlock(start_time=start, end_time=end,
                         effect_type="static", pan=pan, tilt=tilt)


STATIC_ENVELOPE_CASES = {
    "dimmer_levels": ("par_rig", lambda: [
        _dimmer_block(end_time=4.0, intensity=100.0),
        _dimmer_block(start_time=4.0, end_time=8.0, intensity=200.0),
        _colour(0.0, 8.0)], None),
    "dimmer_gap": ("par_rig", lambda: [
        _dimmer_block(end_time=3.0, intensity=100.0),
        _dimmer_block(start_time=5.0, end_time=8.0, intensity=200.0),
        _colour(0.0, 8.0)], None),
    "colour_change": ("par_rig", lambda: [
        _dimmer_block(end_time=8.0),
        _colour(0.0, 4.0),
        _colour(4.0, 8.0, red=0.0, blue=255.0)], None),
    "colour_ends_early": ("par_rig", lambda: [
        _dimmer_block(end_time=8.0), _colour(0.0, 4.0)], None),
    "colour_starts_late": ("par_rig", lambda: [
        _dimmer_block(start_time=1.0, end_time=8.0),
        _colour(2.25, 8.0)], None),
    "off_millisecond_edge": ("dim_rig", lambda: [
        _dimmer_block(end_time=2.5004, intensity=100.0),
        _dimmer_block(start_time=2.5004, end_time=6.0,
                      intensity=220.0)], None),
    "movement_positions": ("mover_rig", lambda: [
        _static_move(0.0, 4.0, 40.0, 200.0),
        _static_move(4.0, 8.0, 220.0, 30.0)], {5, 6}),
}


def _envelope_export(rig, env):
    """The envelope path for one envelope: (steps, start_ms)."""
    steps, _loops = generate_unified_sequence_steps(
        rig.fixtures, rig.id_map, rig.defs, env, 120.0,
        all_lane_fixtures=rig.fixtures)
    return steps, int(envelope_bounds(env)[0] * 1000)


def _envelope_mismatches(rig, env, channels=None):
    """What QLC+ plays (each step held until the next) vs native, at
    off-grid instants away from the block edges."""
    steps, start_ms = _envelope_export(rig, env)
    starts, end_ms = _step_starts(steps, start_ms)
    edges = [ms for attr in ("dimmer_blocks", "colour_blocks",
                             "movement_blocks", "special_blocks")
             for b in getattr(env, attr)
             for ms in (b.start_time * 1000, b.end_time * 1000)]
    fids = sorted(rig.id_map.values())
    bad = []
    for t_ms in range(start_ms + 7, end_ms, 53):
        if any(abs(t_ms - edge) < 2 for edge in edges):
            continue
        k = max(i for i, at in enumerate(starts) if at <= t_ms)
        got = _exported(steps[k], fids, rig.n_channels)
        native = rig.native([env], t_ms / 1000.0)
        for key, value in native.items():
            if channels is not None and key[1] not in channels:
                continue
            if got[key] != value:
                bad.append((t_ms, key, got[key], value))
    return bad, steps


class TestStaticEnvelopeParity:
    @pytest.mark.parametrize("case", sorted(STATIC_ENVELOPE_CASES))
    def test_every_static_block_plays_like_native(self, request, case):
        rig_name, blocks, channels = STATIC_ENVELOPE_CASES[case]
        rig = request.getfixturevalue(rig_name)
        env = _env(*blocks())
        assert not needs_lane_sampling(env)      # the envelope path
        bad, steps = _envelope_mismatches(rig, env, channels)
        assert not bad, bad[:6]
        assert len(steps) > 1

    def test_inner_edges_are_step_boundaries(self, par_rig):
        env = _env(_dimmer_block(end_time=3.0, intensity=100.0),
                   _dimmer_block(start_time=5.0, end_time=8.0,
                                 intensity=200.0),
                   _colour(0.0, 8.0))
        steps, start_ms = _envelope_export(par_rig, env)
        starts, end_ms = _step_starts(steps, start_ms)
        assert starts == [0, 3000, 5000]
        assert end_ms == 8000                    # the length is kept

    def test_edge_off_the_millisecond_starts_after_it(self, dim_rig):
        """An edge between two milliseconds becomes a step at the first
        whole millisecond after it, the lane path's rule (_event_ms)."""
        env = _env(*STATIC_ENVELOPE_CASES["off_millisecond_edge"][1]())
        steps, start_ms = _envelope_export(dim_rig, env)
        assert _step_starts(steps, start_ms) == ([0, 2501], 6000)

    def test_edge_at_the_envelope_start_is_not_inner(self, dim_rig):
        """A block starting WITH the envelope adds no step, even when its
        start is off the whole millisecond: the first step stays at
        int(start * 1000) as before, and samples at the envelope start
        (TestOffMillisecondStartParity), so it is lit."""
        env = _env(*OFF_MS_START_CASES["one_step_with_inner_edge"][1]())
        steps, start_ms = _envelope_export(dim_rig, env)
        assert _step_starts(steps, start_ms) == ([1000, 2500], 3999)
        assert _parse_step(steps[0])[30][0] == 200

    @pytest.mark.parametrize("blocks", [
        lambda: [_dimmer_block(end_time=8.0), _colour(0.0, 8.0)],
        lambda: [_dimmer_block(end_time=4.0),
                 _dimmer_block(start_time=4.0, end_time=8.0),
                 _colour(0.0, 8.0)],
    ], ids=["one_block", "equal_neighbours"])
    def test_unchanged_output_stays_one_step(self, par_rig, blocks):
        """Without a change at an inner edge the steps merge back into
        the single step the envelope path always wrote."""
        steps, start_ms = _envelope_export(par_rig, _env(*blocks()))
        assert len(steps) == 1
        assert (steps[0].get("Number"), steps[0].get("FadeIn"),
                steps[0].get("Hold")) == ("0", "0", "8000")

    def test_animated_envelope_keeps_its_uniform_grid(self, par_rig):
        """Only all-static envelopes take the edge grid: an animated
        block keeps the uniform grid (a static neighbour's edge is
        quantised to it, as before)."""
        from utils.to_xml.unified_sequence import calculate_unified_step_grid
        env = _env(_dimmer_block(end_time=4.0, effect_type="pulse"),
                   _dimmer_block(start_time=4.0, end_time=8.0),
                   _colour(0.0, 8.0))
        times, step_ms = calculate_unified_step_grid(
            env.dimmer_blocks, env.colour_blocks, [], [], 120.0)
        steps, start_ms = _envelope_export(par_rig, env)
        starts, _ = _step_starts(steps, start_ms)
        assert set(starts) <= set(times)


# ── envelope path: a start off the whole millisecond (v1.7) ─────────
#
# The ShowFunction starts at int(start * 1000) ms, so for a start like
# 1.0004 s the first step begins 0.4 ms early. It used to SAMPLE there
# too, where no block is active yet: a one-step envelope exported
# completely dark (zero-skip leaves the step empty) and an animated one
# exported its first step dark, while native played them lit. The first
# sample is now clamped to the envelope start (the lane path's rule,
# generate_lane_segment_steps); the step times are unchanged.

def _envelope_sample_mismatches(rig, env, channels=None):
    """Export vs native at each step's sample instant (its start,
    clamped to the envelope start)."""
    steps, start_ms = _envelope_export(rig, env)
    starts, _ = _step_starts(steps, start_ms)
    env_start = envelope_bounds(env)[0]
    fids = sorted(rig.id_map.values())
    bad = []
    for step, at in zip(steps, starts):
        t = max(at / 1000.0, env_start)
        got = _exported(step, fids, rig.n_channels)
        for key, value in rig.native([env], t).items():
            if channels is not None and key[1] not in channels:
                continue
            if got[key] != value:
                bad.append((at, key, got[key], value))
    return bad, steps


OFF_MS_START_CASES = {
    "one_step_dimmer": ("dim_rig", lambda: [
        _dimmer_block(start_time=1.0004, end_time=6.0)], None),
    "one_step_par": ("par_rig", lambda: [
        _dimmer_block(start_time=12.3456, end_time=20.0),
        _colour(12.3456, 20.0)], None),
    "one_step_with_inner_edge": ("dim_rig", lambda: [
        _dimmer_block(start_time=1.0004, end_time=2.5),
        _dimmer_block(start_time=2.5, end_time=4.0, intensity=90.0)], None),
    "pulse": ("dim_rig", lambda: [
        _dimmer_block(start_time=3.0007, end_time=7.0,
                      effect_type="pulse")], None),
    "static_position": ("mover_rig", lambda: [
        _static_move(0.5009, 4.0, 40.0, 200.0)], {5, 6}),
    "moving_shape": ("mover_rig", lambda: [
        MovementBlock(start_time=0.5009, end_time=4.0,
                      effect_type="circle")], {5, 6}),
}


class TestOffMillisecondStartParity:
    @pytest.mark.parametrize("case", sorted(OFF_MS_START_CASES))
    def test_first_step_samples_at_the_envelope_start(self, request,
                                                      case):
        rig_name, blocks, channels = OFF_MS_START_CASES[case]
        rig = request.getfixturevalue(rig_name)
        env = _env(*blocks())
        assert not needs_lane_sampling(env)      # the envelope path
        bad, steps = _envelope_sample_mismatches(rig, env, channels)
        assert not bad, bad[:6]

    def test_one_step_envelope_plays_lit_like_native(self, dim_rig):
        """What QLC+ plays (each step held) vs native between the steps:
        the whole envelope used to be dark."""
        env = _env(*OFF_MS_START_CASES["one_step_dimmer"][1]())
        bad, steps = _envelope_mismatches(dim_rig, env)
        assert not bad, bad[:6]
        assert _step_starts(steps, 1000) == ([1000], 5999)
        assert _parse_step(steps[0])[30][0] == 200

    def test_step_times_are_unchanged(self, dim_rig):
        """Only the sample moves: no extra step at the start, the
        ShowFunction start and the length stay as they were."""
        env = _env(*OFF_MS_START_CASES["pulse"][1]())
        from utils.to_xml.unified_sequence import calculate_unified_step_grid
        times, step_ms = calculate_unified_step_grid(
            env.dimmer_blocks, [], [], [], 120.0)
        steps, start_ms = _envelope_export(dim_rig, env)
        starts, _ = _step_starts(steps, start_ms)
        assert start_ms == 3000
        assert set(starts) <= set(times)


# ── envelope path: the tempo of each step's own time (v1.7, D13) ────
#
# Native playback reads the BPM every frame (effects.timing.get_bpm).
# The envelope path used to run a whole envelope at the tempo of the
# part it starts in, so an effect playing past a part boundary with a
# BPM change exported its later part at the old tempo. Each step now
# samples with tempo_at(its time), as the lane path does; the step grid
# keeps the start tempo, so an envelope inside one tempo is unchanged.

def _structure(*parts):
    from config.models import ShowPart
    from timeline.song_structure import SongStructure
    structure = SongStructure()
    structure.load_from_show_parts([
        ShowPart(name, "#ffffff", "4/4", bpm, bars, transition)
        for name, bpm, bars, transition in parts])
    return structure


def _tempo_at(structure):
    def tempo_at(t):
        part = structure.get_part_at_time(t)
        return (structure.get_bpm_at_time(t),
                part.signature if part else "4/4")
    return tempo_at


def _tempo_export(rig, env, structure, tempo_at=True):
    part = structure.get_part_at_time(envelope_bounds(env)[0])
    return generate_unified_sequence_steps(
        rig.fixtures, rig.id_map, rig.defs, env, part.bpm,
        signature=part.signature, all_lane_fixtures=rig.fixtures,
        tempo_at=_tempo_at(structure) if tempo_at else None)[0]


def _tempo_mismatches(rig, env, structure, channels=None):
    """Export vs native (reading the structure's tempo) at each step's
    sample instant."""
    rig.manager.song_structure = structure
    steps = _tempo_export(rig, env, structure)
    env_start = envelope_bounds(env)[0]
    starts, _ = _step_starts(steps, int(env_start * 1000))
    fids = sorted(rig.id_map.values())
    bad = []
    for step, at in zip(steps, starts):
        t = max(at / 1000.0, env_start)
        got = _exported(step, fids, rig.n_channels)
        for key, value in rig.native([env], t).items():
            if channels is not None and key[1] not in channels:
                continue
            if got[key] != value:
                bad.append((at, key, got[key], value))
    return bad, steps, starts


# Part A: 4 bars at 120 BPM = 8 s, then part B.
TEMPO_CASES = {
    "pulse_instant": ("dim_rig", ("B", 170.0, 8, "instant"), lambda: [
        _dimmer_block(start_time=4.0, end_time=14.0,
                      effect_type="pulse")], None),
    "pulse_gradual": ("dim_rig", ("B", 170.0, 8, "gradual"), lambda: [
        _dimmer_block(start_time=4.0, end_time=14.0,
                      effect_type="pulse")], None),
    "circle_instant": ("mover_rig", ("B", 90.0, 8, "instant"), lambda: [
        MovementBlock(start_time=5.0, end_time=12.0,
                      effect_type="circle")], {5, 6}),
}


class TestEnvelopeTempoParity:
    @pytest.mark.parametrize("case", sorted(TEMPO_CASES))
    def test_each_step_samples_at_the_tempo_of_its_time(self, request,
                                                        case):
        rig_name, part_b, blocks, channels = TEMPO_CASES[case]
        rig = request.getfixturevalue(rig_name)
        structure = _structure(("A", 120.0, 4, "instant"), part_b)
        env = _env(*blocks())
        assert not needs_lane_sampling(env)      # the envelope path
        bad, steps, starts = _tempo_mismatches(rig, env, structure,
                                               channels)
        assert len([at for at in starts if at >= 8000]) > 20
        assert not bad, bad[:6]

    def test_the_part_after_the_boundary_changes(self, dim_rig):
        """Without the per-step tempo the later part runs at the old BPM
        and differs from native (the reproduction)."""
        structure = _structure(("A", 120.0, 4, "instant"),
                               ("B", 170.0, 8, "instant"))
        env = _env(*TEMPO_CASES["pulse_instant"][2]())
        old = _tempo_export(dim_rig, env, structure, tempo_at=False)
        new = _tempo_export(dim_rig, env, structure)
        starts, _ = _step_starts(new, 4000)
        assert [s.text for s in old] != [s.text for s in new]
        before = [i for i, at in enumerate(starts) if at < 8000]
        assert ([old[i].text for i in before]
                == [new[i].text for i in before])

    def test_an_envelope_inside_one_tempo_is_unchanged(self, mover_rig):
        structure = _structure(("A", 120.0, 4, "instant"),
                               ("B", 170.0, 8, "instant"))
        env = _env(MovementBlock(start_time=9.0, end_time=14.0,
                                 effect_type="circle"),
                   _dimmer_block(start_time=9.0, end_time=14.0,
                                 effect_type="pulse"))
        old = _tempo_export(mover_rig, env, structure, tempo_at=False)
        new = _tempo_export(mover_rig, env, structure)
        assert ([(s.get("Hold"), s.text) for s in old]
                == [(s.get("Hold"), s.text) for s in new])


# ── fractional levels: one truncation, like native (D15) ─────────────
#
# Reproductions of the strict census of 2026-11-22: every demo show
# (all autogen levels are fractional) exported 1 below native at 25337
# dimmer values of its envelope-path steps, e.g. club_band's back wash,
# a throb at 208.675, exported 182 where native played 183.

from utils.timeline_sampling import ramp_weight  # noqa: E402

FRACTIONAL = 208.675


class TestFractionalLevelParity:
    @pytest.mark.parametrize("effect", ["throb", "pulse"])
    def test_envelope_at_a_fractional_level_plays_like_native(
            self, dim_rig, effect):
        env = _env(_dimmer_block(start_time=0.0, end_time=8.0,
                                 intensity=FRACTIONAL, effect_type=effect))
        assert not needs_lane_sampling(env)      # the envelope path
        bad, steps = _envelope_sample_mismatches(dim_rig, env)
        assert len(steps) > 20
        assert not bad, bad[:6]

    def test_the_factor_applies_to_the_stored_level(self):
        """The reproduction in one value: a pulse at 0.4 s has factor
        0.98287 (fixture 0 of 2 at 120 BPM); native writes
        int(208.675 * f) = 205, the export wrote int(208 * f) = 204."""
        block = _dimmer_block(end_time=4.0, intensity=FRACTIONAL,
                              effect_type="pulse")
        assert sample_dimmer_at_time(0.4, [block], 0, 2, 0, 1,
                                     fixture_name="FX0") == 205

    def test_ramp_weight_half_rounds_the_same_value(self, dim_rig):
        """A ramp in of 0.8 s puts weight 0.5 on the 400 ms sample. The
        pulse layer is 205 natively, so the fold gives 102.5 -> 103
        (half up, D9); the export folded its 204 to 102."""
        block = _dimmer_block(end_time=4.0, intensity=FRACTIONAL,
                              effect_type="pulse", ramp_in=0.8)
        lane = [_env(block)]
        assert ramp_weight(block, 0.4) == 0.5
        steps, start_ms = dim_rig.export(lane, collapse=False)
        starts, _ = _step_starts(steps, start_ms)
        assert 400 in starts
        assert dim_rig.native(lane, 0.4)[(30, 0)] == 103
        bad, _ = _sample_mismatches(dim_rig, lane)
        assert not bad, bad[:6]

    @pytest.mark.parametrize("effect", ["throb", "pulse", "static",
                                        "fade"])
    @pytest.mark.parametrize("master", [200, 77])
    def test_export_intensity_plays_like_the_dimmed_block(
            self, dimmer_lane, effect, master):
        """A group export intensity below 255 (export only) plays
        exactly like native playing the block at level * master / 255:
        the level is scaled, then truncated once with the factor. The
        export truncated the level, scaled it, truncated again and
        only then applied the factor."""
        fixtures, manager, defs, id_map = dimmer_lane
        block = _dimmer_block(intensity=FRACTIONAL, effect_type=effect)
        dimmed = _dimmer_block(intensity=FRACTIONAL * master / 255,
                               effect_type=effect)
        mismatches = []
        for time_s in TIMES:
            step = build_unified_step(
                0, time_s, 50, fixtures, id_map, defs, [block], [], [],
                [], 1, all_lane_fixtures=fixtures, bpm=120.0,
                export_overrides={"group_max_intensity": master})
            exported = _parse_step(step)
            for idx, fixture in enumerate(fixtures):
                native = _native_dimmer(manager, fixture, dimmed, time_s,
                                        idx, len(fixtures))
                got = exported.get(
                    id_map[(fixture.universe, fixture.address)], {}).get(0, 0)
                if got != native:
                    mismatches.append((time_s, idx, got, native))
        assert not mismatches, \
            f"(t, fixture, export, native): {mismatches[:6]}"

    @pytest.mark.parametrize("master", [200, 77])
    def test_export_intensity_on_a_pixel_bar(self, bar_lane, master):
        fixtures, manager, defs, id_map = bar_lane
        block = _dimmer_block(intensity=FRACTIONAL, effect_type="chase")
        dimmed = _dimmer_block(intensity=FRACTIONAL * master / 255,
                               effect_type="chase")
        colour = ColourBlock(start_time=0.0, end_time=8.0, red=200.6,
                             green=120.5, blue=59.9, white=0.0)
        n_channels = 1 + 3 * BAR_SEGMENTS
        mismatches = []
        for time_s in TIMES:
            step = build_unified_step(
                0, time_s, 50, fixtures, id_map, defs, [block], [colour],
                [], [], 1, all_lane_fixtures=fixtures, bpm=120.0,
                export_overrides={"group_max_intensity": master})
            exported = _parse_step(step)
            for idx, fixture in enumerate(fixtures):
                fmap = manager.fixture_maps[fixture.name]
                manager.clear_all_dmx()
                manager._apply_dimmer_block(fmap, dimmed, time_s, idx,
                                            len(fixtures))
                manager._apply_colour_block(fmap, colour, time_s)
                got = exported.get(
                    id_map[(fixture.universe, fixture.address)], {})
                for ch in range(n_channels):
                    universe, channel = fmap.get_absolute_address(ch)
                    native = manager.dmx_state[universe][channel]
                    if got.get(ch, 0) != native:
                        mismatches.append((time_s, idx, ch,
                                           got.get(ch, 0), native))
        assert not mismatches, \
            f"(t, fixture, channel, export, native): {mismatches[:6]}"

    def test_fractional_colour_is_written_once(self, par_lane):
        """Every emitter fractional: each is truncated once, on both
        sides."""
        colour = ColourBlock(start_time=0.0, end_time=8.0, red=200.6,
                             green=120.5, blue=59.9, white=30.7,
                             amber=90.2, uv=15.9, lime=170.4)
        mismatches = _par_mismatches(
            par_lane, _dimmer_block(intensity=FRACTIONAL,
                                    effect_type="throb"), colour)
        assert not mismatches, \
            f"(t, fixture, channel, export, native): {mismatches[:6]}"

    def test_white_mixes_into_rgb_before_the_truncation(self, bar_lane):
        """The parity bar has no white channel, so white mixes into
        red, green and blue: 200.6 + 30.7 = 231.3, scaled by the
        segment factor, truncated once. The export truncated both
        values first (200 + 30 = 230)."""
        fixtures, manager, defs, id_map = bar_lane
        block = _dimmer_block(intensity=FRACTIONAL, effect_type="chase")
        colour = ColourBlock(start_time=0.0, end_time=8.0, red=200.6,
                             green=120.5, blue=10.4, white=30.7)
        n_channels = 1 + 3 * BAR_SEGMENTS
        mismatches = []
        for time_s in TIMES:
            step = build_unified_step(
                0, time_s, 50, fixtures, id_map, defs, [block], [colour],
                [], [], 1, all_lane_fixtures=fixtures, bpm=120.0)
            exported = _parse_step(step)
            for idx, fixture in enumerate(fixtures):
                fmap = manager.fixture_maps[fixture.name]
                manager.clear_all_dmx()
                manager._apply_dimmer_block(fmap, block, time_s, idx,
                                            len(fixtures))
                manager._apply_colour_block(fmap, colour, time_s)
                got = exported.get(
                    id_map[(fixture.universe, fixture.address)], {})
                for ch in range(n_channels):
                    universe, channel = fmap.get_absolute_address(ch)
                    native = manager.dmx_state[universe][channel]
                    if got.get(ch, 0) != native:
                        mismatches.append((time_s, idx, ch,
                                           got.get(ch, 0), native))
        assert not mismatches, \
            f"(t, fixture, channel, export, native): {mismatches[:6]}"


# ── intensity-group channels without a dimmer preset ─────────────────
# Native files every channel of group "Intensity" under the fixture's
# dimmer channels (FixtureChannelMap.dimmer_channels), so a channel such
# as the MagicBlade R's "Color Presets Dimmer" (group Intensity, no
# preset) follows the dimmer. The export wrote the master dimmer only;
# it now drives the same list (unified_sequence.dimmer_channels), and a
# non-segmented fixture with several dimmer channels runs the effect
# with one segment per channel, like native (per-channel sparkle).

from utils.to_xml.unified_sequence import dimmer_channels  # noqa: E402

BLADE_KEY = "TestMfr_ParityBlade"
BLADE_CHANNELS = 3


def _blade_def():
    """Master dimmer, an intensity-group channel without a preset, and
    a pan channel (an LTP channel neither side may touch as a dimmer)."""
    channels = [
        {"name": "Dimmer", "preset": "IntensityMasterDimmer", "group": "",
         "capabilities": []},
        {"name": "Color Presets Dimmer", "preset": None,
         "group": "Intensity", "capabilities": []},
        {"name": "Pan", "preset": "PositionPan", "group": "Pan",
         "capabilities": []},
    ]
    return {"manufacturer": "TestMfr", "model": "ParityBlade",
            "channels": channels,
            "modes": [{"name": "Standard", "channels": [
                {"number": i, "name": c["name"]}
                for i, c in enumerate(channels)]}]}


@pytest.fixture
def blade_lane():
    fixtures = [_mover(i, model="ParityBlade", channels=BLADE_CHANNELS)
                for i in range(N_FIXTURES)]
    defs = {BLADE_KEY: _blade_def()}
    manager = DMXManager(_config(fixtures), defs)
    id_map = {(f.universe, f.address): i for i, f in enumerate(fixtures)}
    return fixtures, manager, defs, id_map


@pytest.fixture
def blade_rig():
    fixtures = [_mover(i, model="ParityBlade", channels=BLADE_CHANNELS)
                for i in range(2)]
    return _LaneRig(fixtures, {BLADE_KEY: _blade_def()}, BLADE_CHANNELS)


class TestIntensityGroupChannelParity:
    @pytest.mark.parametrize("level", LEVELS)
    @pytest.mark.parametrize("case", DIMMER_CASES, ids=_case_id)
    def test_every_dimmer_channel_matches_native(self, blade_lane, case,
                                                 level):
        fixtures, manager, defs, id_map = blade_lane
        block = _dimmer_block(intensity=level, **case)
        mismatches = []
        for time_s in TIMES:
            step = build_unified_step(
                0, time_s, 50, fixtures, id_map, defs, [block], [], [], [],
                1, all_lane_fixtures=fixtures, bpm=120.0)
            exported = _parse_step(step)
            for idx, fixture in enumerate(fixtures):
                fmap = manager.fixture_maps[fixture.name]
                manager.clear_all_dmx()
                manager._apply_dimmer_block(fmap, block, time_s, idx,
                                            len(fixtures))
                got = exported.get(
                    id_map[(fixture.universe, fixture.address)], {})
                for ch in range(BLADE_CHANNELS):
                    universe, channel = fmap.get_absolute_address(ch)
                    native = manager.dmx_state[universe][channel]
                    if got.get(ch, 0) != native:
                        mismatches.append((time_s, idx, ch,
                                           got.get(ch, 0), native))
        assert not mismatches, \
            f"(t, fixture, channel, export, native): {mismatches[:6]}"

    def test_the_group_channel_follows_the_dimmer(self, blade_lane):
        fixtures, _, defs, id_map = blade_lane
        block = _dimmer_block(intensity=FRACTIONAL, effect_type="throb")
        step = build_unified_step(
            0, 0.37, 50, fixtures, id_map, defs, [block], [], [], [], 1,
            all_lane_fixtures=fixtures, bpm=120.0)
        values = _parse_step(step)[0]
        assert values[1] == values[0] > 0
        assert 2 not in values          # pan is no dimmer

    def test_sparkle_draws_per_channel(self, blade_lane):
        """Native runs sparkle with one segment per dimmer channel; the
        two channels twinkle independently on both sides."""
        fixtures, _, defs, id_map = blade_lane
        block = _dimmer_block(effect_type="sparkle")
        differ = False
        for time_s in TIMES:
            step = build_unified_step(
                0, time_s, 50, fixtures, id_map, defs, [block], [], [],
                [], 1, all_lane_fixtures=fixtures, bpm=120.0)
            for values in _parse_step(step).values():
                differ |= values[0] != values[1]
        assert differ

    def test_envelope_and_ramp_paths_match_native(self, blade_rig):
        lane = [_env(_dimmer_block(start_time=0.0, end_time=4.0,
                                   intensity=FRACTIONAL,
                                   effect_type="pulse", ramp_in=0.8))]
        bad, steps = _sample_mismatches(blade_rig, lane)
        assert len(steps) > 10
        assert not bad, bad[:6]

    def test_a_channel_listed_twice_counts_once(self, mock_fixture_def):
        """The shared mock's dimmer carries preset IntensityMasterDimmer
        AND group Intensity: both sides list it once (native used to
        count it as two dimmer channels)."""
        from utils.effects_utils import get_channels_by_property
        from utils.to_xml.unified_sequence import _ALL_PRESETS
        channels = get_channels_by_property(mock_fixture_def, "Standard",
                                            _ALL_PRESETS)
        assert [ch["channel"] for ch in dimmer_channels(channels)] == [0]
        fixture = _mover(0)
        manager = DMXManager(_config([fixture]),
                             {DEF_KEY: mock_fixture_def})
        assert manager.fixture_maps[fixture.name].dimmer_channels == [0]


# ── yoke-converted movers: export vs the native WIRE ─────────────────
#
# docs/yoke-export-parity-plan.md, Stage 1. A mover with a resolved
# yoke chain is aimed in solver convention; native output writes the
# solver value at 16 bits (coarse int(v), the fraction on the fine
# channel where the mode has one, Stage 4), and the arbiter's hardware
# pass converts the frame for the node (utils/yoke.wire_pan_tilt). The
# export converts each step with the same function, so pan and tilt
# match the WIRE exactly, coarse and fine, at every sample instant.

from utils.artnet.arbiter import OutputArbiter  # noqa: E402
from utils.to_xml import unified_sequence  # noqa: E402
from utils.to_xml.unified_sequence import (  # noqa: E402
    generate_unified_sequence_steps as _envelope_steps,
)
from utils.to_xml.step_fades import parse_step_values  # noqa: E402

#: Non-default travel, so the range source matters (aim and convert).
YOKE_RANGES = (630.0, 265.0)


def _yoke_def(model, fine, ranges=YOKE_RANGES, axes=("Pan", "Tilt"),
              fine_axes=None):
    """A mover definition; ``axes`` names the position axes the mode
    has (a pan-only or tilt-only mode passes one), ``fine_axes`` the
    ones with a fine channel when ``fine`` (all of ``axes`` when
    None)."""
    if fine_axes is None:
        fine_axes = axes
    names = (["Dimmer"] + list(axes)
             + ([f"{axis} Fine" for axis in fine_axes] if fine else []))
    presets = {"Dimmer": "IntensityMasterDimmer", "Pan": "PositionPan",
               "Tilt": "PositionTilt", "Pan Fine": "PositionPanFine",
               "Tilt Fine": "PositionTiltFine"}
    return {"manufacturer": "TestMfr", "model": model,
            "physical": {"pan_max": ranges[0],
                         "tilt_max": ranges[1]},
            "channels": [{"name": n, "preset": presets[n], "group": "",
                          "capabilities": []} for n in names],
            "modes": [{"name": "Standard",
                       "channels": [{"number": i, "name": n}
                                    for i, n in enumerate(names)]}]}


class _NoSend:
    def send_dmx(self, *args, **kwargs):     # pragma: no cover
        raise RuntimeError("never sends")


class _WireRig:
    """Two converted movers, a show-playback DMXManager (safe idle on)
    and the arbiter's hardware pass as the oracle."""

    def __init__(self, monkeypatch, fine=True, flipped=True,
                 invert=False, ranges=YOKE_RANGES, convert=True,
                 fine_axes=("Pan", "Tilt")):
        import utils.yoke as yoke
        model = "YokeCoarse"
        if fine:
            model = "YokeFine" + ("" if tuple(fine_axes) == ("Pan", "Tilt")
                                  else "".join(fine_axes))
        self.n_channels = 3 + (len(fine_axes) if fine else 0)
        self.fixtures = [
            Fixture(universe=1, address=1 + i * 20, manufacturer="TestMfr",
                    model=model, name=f"YK{i}", group="Lane",
                    current_mode="Standard",
                    available_modes=[FixtureMode(
                        name="Standard", channels=self.n_channels)],
                    type="MH", x=float(i) - 0.5, y=0.0, z=4.0,
                    invert_pan=invert, invert_tilt=invert)
            for i in range(2)]
        monkeypatch.setitem(yoke._YOKE_CACHE,
                            ("TestMfr", model, "Standard"),
                            (convert, flipped))
        self.defs = {f"TestMfr_{model}": _yoke_def(
            model, fine, ranges, fine_axes=fine_axes)}
        self.config = _config(self.fixtures)
        self.config.spots = {"Mark": Spot(name="Mark", x=1.0, y=-2.0,
                                          z=0.0)}
        self.manager = DMXManager(self.config, self.defs)
        from autogen.spatial import compute_stage_planes
        self.manager.set_stage_planes(
            {plane.name: plane
             for plane in compute_stage_planes(self.config)})
        self.arbiter = OutputArbiter(sender=_NoSend())
        self.id_map = {(f.universe, f.address): 40 + i
                       for i, f in enumerate(self.fixtures)}

    def wire(self, envelopes, time_s):
        """{(fixture id, channel): byte} the node gets (channels 1..),
        with the playback frame's pan alias references (Stage 3)."""
        manager = self.manager
        manager.clear_active_blocks()
        manager.schedule_lane("L", self.fixtures, envelopes, time_s)
        manager.update_dmx(time_s)
        frame = self.arbiter._hardware_frame(
            {u: bytearray(b) for u, b in manager.dmx_state.items()},
            manager.fixture_maps, dict(manager.pan_references))
        out = {}
        for fixture in self.fixtures:
            fmap = manager.fixture_maps[fixture.name]
            fid = self.id_map[(fixture.universe, fixture.address)]
            for ch in range(1, self.n_channels):
                universe, channel = fmap.get_absolute_address(ch)
                out[(fid, ch)] = frame[universe][channel]
        return out

    def lane_export(self, envelopes, collapse=False):
        sampler = LaneSampler(envelopes)
        (segment,) = lane_segments(envelopes)
        return generate_lane_segment_steps(
            self.fixtures, self.id_map, self.defs, sampler, segment,
            bpm=120.0, all_lane_fixtures=self.fixtures, config=self.config,
            collapse=collapse)

    def envelope_export(self, env):
        steps, _loops = _envelope_steps(
            self.fixtures, self.id_map, self.defs, env, 120.0,
            all_lane_fixtures=self.fixtures, config=self.config)
        return steps, int(envelope_bounds(env)[0] * 1000)

    def mismatches(self, envelopes, steps, start_ms):
        """Export vs wire at every step's sample instant (a FadeIn step
        where it reaches its values)."""
        seg_start = min(envelope_bounds(env)[0] for env in envelopes)
        bad, at = [], start_ms
        for step in steps:
            fade = int(step.get("FadeIn", "0"))
            t = max((at + fade) / 1000.0, seg_start)
            at += fade + int(step.get("Hold", "0"))
            got = parse_step_values(step.text)
            for key, value in self.wire(envelopes, t).items():
                if got.get(key, 0) != value:
                    bad.append((round(t, 3), key, got.get(key, 0), value))
        return bad


YOKE_SHAPES = sorted(MOVEMENT_REGISTRY)


class TestYokeWireParity:
    @pytest.mark.parametrize("invert", [False, True],
                             ids=["plain", "inverted"])
    @pytest.mark.parametrize("fine", [True, False],
                             ids=["fine", "coarse_only"])
    @pytest.mark.parametrize("shape", YOKE_SHAPES)
    def test_every_shape_matches_the_wire(self, monkeypatch, shape, fine,
                                          invert):
        rig = _WireRig(monkeypatch, fine=fine, invert=invert)
        env = _env(_movement_block(effect_type=shape, end_time=4.0,
                                   phase_offset_enabled=True,
                                   phase_offset_degrees=60.0))
        steps, start_ms = rig.envelope_export(env)
        assert steps
        bad = rig.mismatches([env], steps, start_ms)
        assert not bad, bad[:6]
        steps, start_ms = rig.lane_export([env])
        bad = rig.mismatches([env], steps, start_ms)
        assert not bad, bad[:6]

    @pytest.mark.parametrize("flipped", [True, False],
                             ids=["hanging_chain", "standing_chain"])
    def test_spot_aimed_figure_matches_the_wire(self, monkeypatch,
                                                flipped):
        """A spot-centred figure: the aim runs at the definition's own
        ranges on both sides (one range source)."""
        rig = _WireRig(monkeypatch, flipped=flipped)
        env = _env(_movement_block(effect_type="circle", end_time=4.0,
                                   target_spot_name="Mark"))
        steps, start_ms = rig.envelope_export(env)
        bad = rig.mismatches([env], steps, start_ms)
        assert not bad, bad[:6]

    @pytest.mark.parametrize("fine", [True, False],
                             ids=["fine", "coarse_only"])
    def test_movement_crossfade_matches_the_wire(self, monkeypatch, fine):
        rig = _WireRig(monkeypatch, fine=fine)
        a = _env(_movement_block(end_time=6.0, effect_type="circle"))
        b = _env(_movement_block(start_time=4.0, end_time=10.0,
                                 effect_type="static", pan=220.0,
                                 tilt=30.0, crossfade=True))
        steps, start_ms = rig.lane_export([a, b])
        bad = rig.mismatches([a, b], steps, start_ms)
        assert not bad, bad[:6]
        # Collapsed as exported, still exact at the sample instants.
        steps, start_ms = rig.lane_export([a, b], collapse=True)
        bad = rig.mismatches([a, b], steps, start_ms)
        assert not bad, bad[:6]

    def test_fine_bytes_are_written_where_the_mode_has_them(
            self, monkeypatch):
        rig = _WireRig(monkeypatch, fine=True)
        env = _env(_movement_block(effect_type="circle", end_time=2.0))
        steps, _ = rig.envelope_export(env)
        written = set()
        for step in steps:
            written |= {ch for _, ch in parse_step_values(step.text)}
        assert {1, 2, 3, 4} <= written
        coarse = _WireRig(monkeypatch, fine=False)
        steps, _ = coarse.envelope_export(env)
        assert all(ch < 3 for step in steps
                   for _, ch in parse_step_values(step.text))

    def test_full_turn_alias_flips_at_the_same_step(self, monkeypatch):
        """A solver sweep across the pan alias boundary (solver pan 170
        to 171 at these ranges' 540 degree sibling: the converted pan
        swings a full turn): the export swings on the same step as the
        wire, and on that step only."""
        rig = _WireRig(monkeypatch)
        a = _env(_movement_block(end_time=6.0, effect_type="static",
                                 pan=120.0, tilt=127.0))
        b = _env(_movement_block(start_time=4.0, end_time=10.0,
                                 effect_type="static", pan=230.0,
                                 tilt=127.0, crossfade=True))
        steps, start_ms = rig.lane_export([a, b])
        fid = 40
        seg_start = min(envelope_bounds(env)[0] for env in (a, b))
        pan_range = YOKE_RANGES[0]
        export_jumps, wire_jumps = [], []
        previous = None
        at = start_ms
        for idx, step in enumerate(steps):
            t = max(at / 1000.0, seg_start)
            at += int(step.get("FadeIn", "0")) + int(step.get("Hold", "0"))
            got = parse_step_values(step.text)
            wire = rig.wire([a, b], t)
            pans = ((got.get((fid, 1), 0) << 8) | got.get((fid, 3), 0),
                    (wire[(fid, 1)] << 8) | wire[(fid, 3)])
            if previous is not None:
                for jumps, now, before in ((export_jumps, pans[0],
                                            previous[0]),
                                           (wire_jumps, pans[1],
                                            previous[1])):
                    if abs(now - before) / 65535.0 * pan_range >= 270.0:
                        jumps.append(idx)
            previous = pans
        assert wire_jumps, "the sweep must cross the alias boundary"
        assert export_jumps == wire_jumps

    def test_spot_aimed_crossfade_matches_the_wire(self, monkeypatch):
        """A crossfade between two spot- and point-aimed blocks: the
        blended path aims at the definition's own ranges too (these
        differ from the library fallback, 540/270)."""
        rig = _WireRig(monkeypatch)
        a = _env(_movement_block(end_time=6.0, effect_type="static",
                                 target_spot_name="Mark"))
        b = _env(_movement_block(start_time=4.0, end_time=10.0,
                                 effect_type="circle", crossfade=True,
                                 target_point=(-1.5, -3.0, 1.0)))
        for collapse in (False, True):
            steps, start_ms = rig.lane_export([a, b], collapse=collapse)
            bad = rig.mismatches([a, b], steps, start_ms)
            assert not bad, bad[:6]

    def test_no_fade_step_moves_a_fine_byte(self, monkeypatch):
        """QLC+ fades coarse and fine as separate channels, so a fade
        is never the 16-bit line the samples lie on: a run in which a
        fine byte changes stays sampled (step_fades hold_keys, through
        the lane export's _fine_channel_keys). At these ranges the
        wire's fine byte steps by one now and then under a straight
        coarse crossfade (the conversion's rounding, inside the collapse
        tolerance), so without the guard the whole crossfade collapses
        into one fade that plays a frozen fine byte."""
        rig = _WireRig(monkeypatch, invert=False, ranges=(540.0, 270.0))
        lane = [_env(_movement_block(end_time=6.0, effect_type="static",
                                     pan=173.0, tilt=116.0)),
                _env(_movement_block(start_time=4.0, end_time=10.0,
                                     effect_type="static", pan=199.0,
                                     tilt=157.0, crossfade=True))]
        sampled, start_ms = rig.lane_export(lane)
        fine_keys = [(fid, ch) for fid in (40, 41) for ch in (3, 4)]
        fines = {tuple(parse_step_values(step.text).get(key, 0)
                       for key in fine_keys) for step in sampled}
        assert len(fines) > 1, "the case must move a fine byte"
        steps, collapsed_ms = rig.lane_export(lane, collapse=True)
        previous = None
        for step in steps:
            values = parse_step_values(step.text)
            if previous is not None and int(step.get("FadeIn", "0")):
                for key in fine_keys:
                    assert values.get(key, 0) == previous.get(key, 0), key
            previous = values
        # Played back as QLC+ would, the collapsed export carries the
        # wire's fine bytes at every sample instant.
        seg_start = min(envelope_bounds(env)[0] for env in lane)
        at = start_ms
        for step in sampled:
            t_ms = max(at, seg_start * 1000.0)
            played = playback_values_at(steps, collapsed_ms, t_ms)
            wire = rig.wire(lane, t_ms / 1000.0)
            for key in fine_keys:
                assert played.get(key, 0) == wire[key], (t_ms, key)
            at += int(step.get("FadeIn", "0")) + int(step.get("Hold", "0"))


class TestPanAliasPerBlock:
    """docs/yoke-export-parity-plan.md, Stage 3: within one movement
    block a converted mover keeps its pan alias (utils/pan_track), on
    the wire and in the export alike. At _WireRig's 630 degree pan a
    sweep of solver pan 124 to 204 carries the converted pan from 81
    through 180 to -82 degrees, where the principal value swings a full
    turn."""

    SWEEP = dict(effect_type="linear_sweep", pan=164.0, tilt=127.0,
                 pan_amplitude=40.0, tilt_amplitude=0.0)

    @staticmethod
    def _pans(rig, envelopes, steps, start_ms, fid=40):
        """(export, wire) 16-bit pans at every step's sample instant."""
        seg_start = min(envelope_bounds(env)[0] for env in envelopes)
        out, at = [], start_ms
        for step in steps:
            fade = int(step.get("FadeIn", "0"))
            t = max((at + fade) / 1000.0, seg_start)
            at += fade + int(step.get("Hold", "0"))
            got = parse_step_values(step.text)
            wire = rig.wire(envelopes, t)
            out.append((((got.get((fid, 1), 0) << 8) | got.get((fid, 3), 0)),
                        ((wire[(fid, 1)] << 8) | wire[(fid, 3)])))
        return out

    @staticmethod
    def _full_turns(values):
        scale = YOKE_RANGES[0] / 65535.0
        return sum(abs(b - a) * scale >= 270.0
                   for a, b in zip(values, values[1:]))

    def test_premise_the_principal_value_swings(self, monkeypatch):
        from utils.yoke import wire_pan_tilt
        pans = [wire_pan_tilt(p, 127, 127, 127, *YOKE_RANGES, True)
                for p in (124, 204)]
        degrees = [((w.pan << 8 | w.pan_fine) / 65535.0 - 0.5)
                   * YOKE_RANGES[0] for w in pans]
        assert degrees[0] > 60.0 and degrees[1] < -60.0

    @pytest.mark.parametrize("path", ["envelope", "lane"])
    def test_a_sweep_across_the_boundary_keeps_its_alias(self, monkeypatch,
                                                         path):
        rig = _WireRig(monkeypatch)
        env = _env(_movement_block(end_time=8.0, **self.SWEEP))
        steps, start_ms = (rig.envelope_export(env) if path == "envelope"
                           else rig.lane_export([env]))
        assert not rig.mismatches([env], steps, start_ms)
        pans = self._pans(rig, [env], steps, start_ms)
        export, wire = zip(*pans)
        assert self._full_turns(wire) == 0
        assert self._full_turns(export) == 0
        span = (max(wire) - min(wire)) / 65535.0 * YOKE_RANGES[0]
        assert span > 60.0   # it does cross: 360 - span is the old swing

    @pytest.mark.parametrize("shape", ["circle", "figure_8", "square",
                                       "bounce", "random"])
    def test_figures_on_the_boundary_match_the_wire(self, monkeypatch,
                                                    shape):
        rig = _WireRig(monkeypatch)
        env = _env(_movement_block(end_time=6.0, effect_type=shape,
                                   pan=164.0, tilt=110.0,
                                   pan_amplitude=30.0, tilt_amplitude=20.0,
                                   phase_offset_enabled=True,
                                   phase_offset_degrees=90.0))
        for collapse in (False, True):
            steps, start_ms = rig.lane_export([env], collapse=collapse)
            assert not rig.mismatches([env], steps, start_ms)
        pans = self._pans(rig, [env], *rig.envelope_export(env))
        assert self._full_turns([w for _, w in pans]) == 0

    def test_a_crossfade_between_agreeing_blocks_does_not_flip(
            self, monkeypatch):
        """Two sweeps on the same stretch of the boundary: their tracks
        agree, so the blended reference (utils/pan_track.blend_references)
        keeps the alias through the crossfade, where the principal value
        swung."""
        rig = _WireRig(monkeypatch)
        a = _env(_movement_block(end_time=6.0, **self.SWEEP))
        b = _env(_movement_block(start_time=4.0, end_time=10.0,
                                 crossfade=True,
                                 **dict(self.SWEEP, pan=170.0,
                                        effect_speed="2")))
        for collapse in (False, True):
            steps, start_ms = rig.lane_export([a, b], collapse=collapse)
            assert not rig.mismatches([a, b], steps, start_ms)
        steps, start_ms = rig.lane_export([a, b])
        export, wire = zip(*self._pans(rig, [a, b], steps, start_ms))
        assert self._full_turns(wire) == 0
        assert self._full_turns(export) == 0


class TestTiltFlipAlias:
    """docs/yoke-export-parity-plan.md, the tilt-flip alias (2026-11-23):
    a yoke reaches every beam also with the pan turned half round and
    the tilt mirrored. A figure crossing solver tilt +90 degrees passes
    straight through the real yoke's pan axis, where the principal pan
    swings half round (tilt unchanged near 0). The block's track flips
    the tilt there instead, the pan carries on, and the export picks the
    same pose at every step."""

    #: Solver tilt +90 degrees (the real yoke's pan axis) at 265 degrees
    #: of tilt is DMX 214.9; the circle crosses it twice per cycle.
    THROUGH_AXIS = dict(effect_type="circle", pan=150.0, tilt=210.0,
                        pan_amplitude=30.0, tilt_amplitude=25.0)

    @staticmethod
    def _poses(rig, envelopes, steps, start_ms, fid=40):
        """(export, wire) (pan, tilt) in degrees at every step's sample
        instant."""
        seg_start = min(envelope_bounds(env)[0] for env in envelopes)
        pan_range, tilt_range = YOKE_RANGES
        out, at = [], start_ms
        for step in steps:
            fade = int(step.get("FadeIn", "0"))
            t = max((at + fade) / 1000.0, seg_start)
            at += fade + int(step.get("Hold", "0"))
            got = parse_step_values(step.text)
            wire = rig.wire(envelopes, t)
            poses = []
            for source in (got, wire):
                pan16 = ((source.get((fid, 1), 0) << 8)
                         | source.get((fid, 3), 0))
                tilt16 = ((source.get((fid, 2), 0) << 8)
                          | source.get((fid, 4), 0))
                poses.append(((pan16 / 65535.0 - 0.5) * pan_range,
                              (tilt16 / 65535.0 - 0.5) * tilt_range))
            out.append(tuple(poses))
        return out

    @staticmethod
    def _swings(pans):
        """(full, half) pan swings between consecutive samples."""
        jumps = [abs(b - a) for a, b in zip(pans, pans[1:])]
        return (sum(j >= 270.0 for j in jumps),
                sum(120.0 <= j < 270.0 for j in jumps))

    def test_premise_the_principal_pose_swings_half_round(self):
        """Without a reference the conversion of two solver tilts either
        side of the axis puts the pan half a turn apart, the tilt near 0
        on the same side."""
        from utils.yoke import wire_pan_tilt
        poses = []
        for tilt in (212, 218):
            w = wire_pan_tilt(150, 0, tilt, 0, *YOKE_RANGES, True)
            poses.append((((w.pan << 8 | w.pan_fine) / 65535.0 - 0.5)
                          * YOKE_RANGES[0],
                          ((w.tilt << 8 | w.tilt_fine) / 65535.0 - 0.5)
                          * YOKE_RANGES[1]))
        assert 150.0 < abs(poses[1][0] - poses[0][0]) < 210.0
        assert abs(poses[0][1]) < 5.0 and abs(poses[1][1]) < 5.0
        assert poses[0][1] * poses[1][1] >= 0.0

    @pytest.mark.parametrize("path", ["envelope", "lane"])
    def test_a_figure_through_the_axis_flips_the_tilt(self, monkeypatch,
                                                      path):
        rig = _WireRig(monkeypatch)
        env = _env(_movement_block(end_time=8.0, **self.THROUGH_AXIS))
        steps, start_ms = (rig.envelope_export(env) if path == "envelope"
                           else rig.lane_export([env]))
        assert not rig.mismatches([env], steps, start_ms)
        poses = self._poses(rig, [env], steps, start_ms)
        export, wire = zip(*poses)
        assert export == wire
        assert self._swings([p for p, _ in wire]) == (0, 0)
        tilts = [t for _, t in wire]
        assert min(tilts) < -1.0 and max(tilts) > 1.0   # it does flip

    def test_collapsed_lane_export_matches_the_wire(self, monkeypatch):
        rig = _WireRig(monkeypatch)
        env = _env(_movement_block(end_time=8.0, **self.THROUGH_AXIS))
        steps, start_ms = rig.lane_export([env], collapse=True)
        assert not rig.mismatches([env], steps, start_ms)

    def test_a_crossfade_into_a_flipping_figure_matches_the_wire(
            self, monkeypatch):
        """The blended reference (pan and tilt) is the same on both
        sides, whichever pose each layer's track holds."""
        rig = _WireRig(monkeypatch)
        a = _env(_movement_block(end_time=6.0, effect_type="static",
                                 pan=150.0, tilt=190.0))
        b = _env(_movement_block(start_time=4.0, end_time=10.0,
                                 crossfade=True, **self.THROUGH_AXIS))
        for collapse in (False, True):
            steps, start_ms = rig.lane_export([a, b], collapse=collapse)
            assert not rig.mismatches([a, b], steps, start_ms)


class TestSolver16BitParity:
    """docs/yoke-export-parity-plan.md, Stage 4: native writes the
    solver value at 16 bits (utils/yoke.solver_dmx16: coarse int(v),
    fine the fraction) on modes with fine channels, and the export
    splits with the same function. Converted movers are covered by
    TestYokeWireParity; these pin the fine bytes themselves and the
    movers the arbiter leaves alone."""

    @pytest.mark.parametrize("shape", YOKE_SHAPES)
    def test_unconverted_mover_exports_native_fine_bytes(self, monkeypatch,
                                                         shape):
        """No yoke chain and no inversion: the node gets native's own
        bytes, so the export writes the solver's fine bytes too (it
        wrote none before Stage 4)."""
        rig = _WireRig(monkeypatch, convert=False)
        env = _env(_movement_block(effect_type=shape, end_time=4.0,
                                   phase_offset_enabled=True,
                                   phase_offset_degrees=60.0))
        for steps, start_ms in (rig.envelope_export(env),
                                rig.lane_export([env]),
                                rig.lane_export([env], collapse=True)):
            assert not rig.mismatches([env], steps, start_ms)

    def test_unconverted_crossfade_exports_native_fine_bytes(
            self, monkeypatch):
        rig = _WireRig(monkeypatch, convert=False)
        a = _env(_movement_block(end_time=6.0, effect_type="circle"))
        b = _env(_movement_block(start_time=4.0, end_time=10.0,
                                 effect_type="static", pan=173.4,
                                 tilt=31.7, crossfade=True))
        for collapse in (False, True):
            steps, start_ms = rig.lane_export([a, b], collapse=collapse)
            assert not rig.mismatches([a, b], steps, start_ms)

    def test_the_wire_carries_the_solver_fraction(self, monkeypatch):
        """An unconverted mover's wire IS native's frame: a static block
        at a fractional solver pan/tilt sends coarse int(v) and the
        fraction on the fine channel, exported alike. Before Stage 4
        the fine byte was the safe idle 127 and the export wrote
        none."""
        rig = _WireRig(monkeypatch, convert=False)
        env = _env(_movement_block(end_time=2.0, effect_type="static",
                                   pan=150.75, tilt=40.25))
        wire = rig.wire([env], 1.0)
        assert (wire[(40, 1)], wire[(40, 3)]) == (150, 192)
        assert (wire[(40, 2)], wire[(40, 4)]) == (40, 64)
        steps, _ = rig.envelope_export(env)
        got = parse_step_values(steps[0].text)
        assert (got[(40, 1)], got[(40, 3)], got[(40, 2)],
                got[(40, 4)]) == (150, 192, 40, 64)

    def test_converted_wire_resolves_below_one_solver_step(self,
                                                           monkeypatch):
        """A converted mover: solver pans a quarter step apart reach
        the node as different 16-bit pans, in order (before Stage 4
        they all decoded as the same coarse byte)."""
        rig = _WireRig(monkeypatch)
        pans = []
        for pan in (150.0, 150.25, 150.5, 150.75):
            env = _env(_movement_block(end_time=2.0, effect_type="static",
                                       pan=pan, tilt=90.0))
            wire = rig.wire([env], 1.0)
            pans.append(wire[(40, 1)] << 8 | wire[(40, 3)])
            steps, start_ms = rig.envelope_export(env)
            assert not rig.mismatches([env], steps, start_ms)
        assert len(set(pans)) == 4, pans
        assert pans == sorted(pans) or pans == sorted(pans, reverse=True)

    @pytest.mark.parametrize("convert", [True, False],
                             ids=["converted", "unconverted"])
    @pytest.mark.parametrize("fine_axes", [("Pan",), ("Tilt",)],
                             ids=["pan_fine_only", "tilt_fine_only"])
    def test_a_fine_channel_on_one_axis_exports_on_that_axis(
            self, monkeypatch, fine_axes, convert):
        """A mode with the fine channel on one axis only: native writes
        the fraction there and nowhere else, and the export (the
        per-axis flags of _wire_fine, handed to convert_solver_dmx and
        the pan track) follows axis for axis. Every other rig has both
        fine channels or neither, so swapped flags passed them all."""
        rig = _WireRig(monkeypatch, fine_axes=fine_axes, convert=convert)
        fine_ch = 3
        fmap = rig.manager.fixture_maps["YK0"]
        assert (bool(fmap.pan_fine_channels), bool(fmap.tilt_fine_channels)) \
            == (fine_axes == ("Pan",), fine_axes == ("Tilt",))
        static = _env(_movement_block(end_time=2.0, effect_type="static",
                                      pan=150.75, tilt=40.25))
        wire = rig.wire([static], 1.0)
        if not convert:
            assert wire[(40, fine_ch)] == (192 if fine_axes == ("Pan",)
                                           else 64)
        figure = _env(_movement_block(effect_type="circle", end_time=4.0,
                                      target_spot_name="Mark"))
        for env in (static, figure):
            for steps, start_ms in (rig.envelope_export(env),
                                    rig.lane_export([env])):
                bad = rig.mismatches([env], steps, start_ms)
                assert not bad, bad[:6]


class TestTargetAimPrecision:
    """docs/yoke-export-parity-plan.md, Stage 4 review and the centre
    convention (2026-11-23): a target aim (spot, point, plane) is the
    16-bit encode of the solved angle on an axis whose mode has the fine
    channel (utils/yoke.solver_aim_dmx), so a static aim and every plane
    figure (the Live tab's shapes included) carry the sub-step fraction,
    and a coarse-only axis gets the whole byte the decode puts nearest
    the angle. Before the Stage 4 review the aim was truncated to a
    whole byte upstream (fine 0); before the centre convention it was
    encoded with centre 127 and travel 0..254."""

    def test_a_static_spot_aim_carries_the_fraction(self, monkeypatch):
        from utils.orientation import calculate_pan_tilt, pan_tilt_to_dmx16
        rig = _WireRig(monkeypatch, convert=False)
        env = _env(_movement_block(end_time=2.0, effect_type="static",
                                   target_spot_name="Mark"))
        wire = rig.wire([env], 1.0)
        fixture = rig.fixtures[0]
        group = rig.config.groups["Lane"]
        mounting, yaw, pitch, roll = fixture.get_effective_orientation(group)
        pan_deg, tilt_deg = calculate_pan_tilt(
            fixture_x=fixture.x, fixture_y=fixture.y,
            fixture_z=fixture.get_effective_z(group),
            target_x=1.0, target_y=-2.0, target_z=0.0,
            mounting=mounting, yaw=yaw, pitch=pitch, roll=roll,
            pan_range=YOKE_RANGES[0], tilt_range=YOKE_RANGES[1])
        # The wire carries exactly the 16-bit encode of the solved
        # angle, the Live POSITION pool's bytes for the same aim.
        assert (wire[(40, 1)], wire[(40, 3)], wire[(40, 2)],
                wire[(40, 4)]) == pan_tilt_to_dmx16(
            pan_deg, tilt_deg, *YOKE_RANGES)
        assert (wire[(40, 3)], wire[(40, 4)]) != (0, 0)
        steps, start_ms = rig.envelope_export(env)
        assert not rig.mismatches([env], steps, start_ms)

    @pytest.mark.parametrize("convert", [True, False],
                             ids=["converted", "unconverted"])
    def test_a_plane_figure_moves_the_fine_bytes(self, monkeypatch,
                                                 convert):
        rig = _WireRig(monkeypatch, convert=convert)
        env = _env(_movement_block(effect_type="circle", end_time=4.0,
                                   target_plane_name="Floor",
                                   pan_amplitude=40.0))
        fines = {rig.wire([env], i * 0.1)[(40, 3)] for i in range(40)}
        assert len(fines) > 10, fines
        for steps, start_ms in (rig.envelope_export(env),
                                rig.lane_export([env])):
            bad = rig.mismatches([env], steps, start_ms)
            assert not bad, bad[:6]

    def test_a_coarse_only_mode_keeps_the_whole_byte(self, monkeypatch):
        from utils.orientation import pan_tilt_to_dmx, pan_tilt_to_dmx16
        from utils.yoke import solver_aim_dmx
        for degrees in ((33.3, -20.1), (-400.0, 200.0), (0.0, 0.0)):
            whole = pan_tilt_to_dmx(*degrees, 540.0, 270.0)
            assert solver_aim_dmx(*degrees, 540.0, 270.0) == whole
            exact = solver_aim_dmx(*degrees, 540.0, 270.0, (True, True))
            pan_c, pan_f, tilt_c, tilt_f = pan_tilt_to_dmx16(
                *degrees, 540.0, 270.0)
            assert tuple(v * 256 for v in exact) == (
                pan_c * 256 + pan_f, tilt_c * 256 + tilt_f)
            # The whole byte is the 16-bit encode's nearest coarse step
            # (the top of the travel clamps to 255).
            assert all(abs(w - v) <= 0.5 or w == 255
                       for w, v in zip(whole, exact))
        rig = _WireRig(monkeypatch, fine=False, convert=False)
        env = _env(_movement_block(effect_type="circle", end_time=4.0,
                                   target_plane_name="Floor",
                                   pan_amplitude=40.0))
        steps, start_ms = rig.envelope_export(env)
        assert not rig.mismatches([env], steps, start_ms)


# ── static aims: preset scenes and the VC XY pad vs the native WIRE ──
#
# docs/yoke-export-parity-plan.md, Stage 2 and its 2026-11-23 entry. The
# exported movement position scenes ("<group> - Centre" etc.) and the
# XY pad's Position presets are the Live POSITION pool's positions (the
# geometry presets, the stage element presets and the spike marks,
# utils/position_presets.pool_positions), a static aim an operator
# recalls: natively the busk layer's position claim
# (live_layer.aim_fixture_at_position), not a timeline movement block.
# It aims each fixture at the pool's target FOR THAT FIXTURE (a pattern
# such as Fan Out or Cross gives each head its own point), writes the
# 16-bit solver aim, coarse and fine, and the arbiter's hardware pass
# converts it for the node. The export calls the same target resolver,
# the same aim (live_layer.aim_point_dmx16) and the same conversion
# (yoke.wire_pan_tilt), so every exported byte equals the wire, fine
# bytes included; the pad stores the first fixture's coarse bytes.

from config.models import StageElement  # noqa: E402
from gui.tabs.live_tab import COLOUR_SWATCHES, LiveState  # noqa: E402
from utils.artnet.live_layer import LiveBuskLayer  # noqa: E402
from utils.fixture_utils import (  # noqa: E402
    detect_fixture_group_capabilities,
)
from utils.position_presets import mark_id  # noqa: E402
from utils.to_xml.preset_scenes_to_xml import (  # noqa: E402
    export_positions, generate_all_preset_functions,
)
from utils.to_xml.virtual_console_to_xml import (  # noqa: E402
    build_virtual_console,
)

# The rig's pool, in the pool's order: the six geometry presets, the
# drum riser's element preset, then the marks. The mark "Centre" clashes
# with the geometry preset and is exported as "Centre (Mark)".
STATIC_POSITION_NAMES = [
    "Centre", "Audience", "Cross", "Fan Out", "Floor", "Ceiling",
    "Drums", "DS Left", "Centre (Mark)",
]


class _StaticAimRig:
    """Two converted movers in one group, the Live POSITION pool's busk
    layer and the arbiter's hardware pass as the oracle. With
    ``group_defaults`` the fixtures' orientation and height come from
    the GROUP defaults (their own fields say floor level, standing);
    without, their own fields carry the same hanging aim. The config
    carries a drum riser (an element preset) and two spike marks, so
    the pool holds every kind of position."""

    def __init__(self, monkeypatch, fine=True, flipped=True,
                 invert=False, ranges=YOKE_RANGES, group_defaults=True,
                 axes=("Pan", "Tilt"), first_axes=None):
        """``axes`` are the position axes of every fixture's mode;
        ``first_axes`` overrides them for the group's first fixture
        (the one the XY pad aims for)."""
        import utils.yoke as yoke
        own = dict(z=0.0, mounting="standing", pitch=0.0) \
            if group_defaults else dict(z=5.5, mounting="hanging",
                                        yaw=20.0, pitch=90.0)
        self.fixtures = []
        self.defs = {}
        for i in range(2):
            fx_axes = first_axes if (i == 0 and first_axes) else axes
            model = ("YokeFine" if fine else "YokeCoarse") + "".join(fx_axes)
            self.fixtures.append(Fixture(
                universe=1, address=1 + i * 20, manufacturer="TestMfr",
                model=model, name=f"SA{i}", group="Movers",
                current_mode="Standard",
                available_modes=[FixtureMode(
                    name="Standard",
                    channels=1 + len(fx_axes) * (2 if fine else 1))],
                type="MH", x=2.5 * i - 1.5, y=1.0,
                orientation_uses_group_default=group_defaults,
                z_uses_group_default=group_defaults,
                invert_pan=invert, invert_tilt=invert, **own))
            monkeypatch.setitem(yoke._YOKE_CACHE,
                                ("TestMfr", model, "Standard"),
                                (True, flipped))
            self.defs[f"TestMfr_{model}"] = _yoke_def(model, fine, ranges,
                                                      fx_axes)
        group = FixtureGroup(name="Movers", fixtures=list(self.fixtures),
                             default_mounting="hanging", default_yaw=20.0,
                             default_pitch=90.0, default_z_height=5.5)
        self.config = Configuration(
            fixtures=list(self.fixtures), groups={"Movers": group},
            universes={1: Universe(id=1, name="U1", output={})},
            spots={"DS Left": Spot(name="DS Left", x=-2.0, y=-2.0, z=1.0),
                   "Centre": Spot(name="Centre", x=1.0, y=0.5, z=0.0)},
            stage_elements=[StageElement(kind="drum-riser", x=0.5,
                                         y=2.0, element_id="riser")])
        self.maps = DMXManager(self.config, self.defs).fixture_maps
        self.arbiter = OutputArbiter(sender=_NoSend())
        self.id_map = {(f.universe, f.address): 60 + i
                       for i, f in enumerate(self.fixtures)}

    def positions(self):
        """[(pool position id, scene label)] the export offers."""
        return export_positions(self.config)

    def wire(self, position_id):
        """{(fixture id, channel): byte} the node gets while the Live
        POSITION pool holds the group on ``position_id``."""
        state = LiveState()
        state.update_from_config(self.config.groups.keys())
        state.positions = {"Movers": position_id}
        layer = LiveBuskLayer(state, config_provider=lambda: self.config,
                              swatches=COLOUR_SWATCHES)
        layer.set_fixture_maps(self.maps)
        frame = {u: bytearray(v) for u, (v, _m) in layer.render(0.0).items()}
        frame = self.arbiter._hardware_frame(frame, self.maps)
        out = {}
        for fixture in self.fixtures:
            fmap = self.maps[fixture.name]
            fid = self.id_map[(fixture.universe, fixture.address)]
            for offsets in (fmap.pan_channels, fmap.pan_fine_channels,
                            fmap.tilt_channels, fmap.tilt_fine_channels):
                for offset in offsets:
                    universe, channel = fmap.get_absolute_address(offset)
                    out[(fid, offset)] = frame[universe][channel]
        return out

    def workspace(self):
        """(engine, root) of an export with the preset scenes and the
        group's XY pad, as create_qlc_workspace builds them."""
        root = ET.Element("Workspace")
        engine = ET.SubElement(root, "Engine")
        caps = {name: detect_fixture_group_capabilities(group.fixtures,
                                                        self.defs)
                for name, group in self.config.groups.items()}
        presets, _ = generate_all_preset_functions(
            engine, self.config, self.id_map, self.defs, caps, 100)
        build_virtual_console(
            root, engine, self.config, self.id_map, self.defs, caps,
            {"generate_vc": True, "group_controls": True,
             "movement_presets": True, "scene_presets": True},
            preset_function_map=presets)
        return engine, root

    def scene(self, engine, position):
        name = f"Movers - {position}"
        (function,) = [fn for fn in engine.iter("Function")
                       if fn.get("Name") == name]
        values = {}
        for fixture_val in function.iter("FixtureVal"):
            tokens = (fixture_val.text or "").split(",")
            for i in range(0, len(tokens) - 1, 2):
                values[(int(fixture_val.get("ID")), int(tokens[i]))] = \
                    int(tokens[i + 1])
        return values

    def pad_preset(self, root, position):
        name = f"Movers - {position}"
        (preset,) = [p for p in root.iter("Preset")
                     if p.findtext("Type") == "Position"
                     and p.findtext("Name") == name]
        return int(preset.findtext("X")), int(preset.findtext("Y"))


class TestStaticAimWireParity:
    @pytest.mark.parametrize("group_defaults", [True, False],
                             ids=["group_orientation", "own_orientation"])
    @pytest.mark.parametrize("invert", [False, True],
                             ids=["plain", "inverted"])
    @pytest.mark.parametrize("flipped", [True, False],
                             ids=["hanging_chain", "standing_chain"])
    @pytest.mark.parametrize("fine", [True, False],
                             ids=["fine", "coarse_only"])
    def test_position_scenes_match_the_wire(self, monkeypatch, fine,
                                            flipped, invert,
                                            group_defaults):
        rig = _StaticAimRig(monkeypatch, fine=fine, flipped=flipped,
                            invert=invert, group_defaults=group_defaults)
        engine, _ = rig.workspace()
        for position_id, position in rig.positions():
            wire = rig.wire(position_id)
            assert rig.scene(engine, position) == wire, position

    @pytest.mark.parametrize("fine", [True, False],
                             ids=["fine", "coarse_only"])
    def test_xy_pad_presets_carry_the_wire_coarse_bytes(self, monkeypatch,
                                                        fine):
        """The pad's Position preset stores one 8-bit position, aimed
        for the group's first fixture."""
        rig = _StaticAimRig(monkeypatch, fine=fine, invert=True)
        _, root = rig.workspace()
        first = rig.id_map[(1, 1)]
        for position_id, position in rig.positions():
            wire = rig.wire(position_id)
            assert rig.pad_preset(root, position) == \
                (wire[(first, 1)], wire[(first, 2)]), position

    def test_fine_bytes_are_written_where_the_mode_has_them(
            self, monkeypatch):
        engine, _ = _StaticAimRig(monkeypatch, fine=True).workspace()
        assert {ch for _, ch in _StaticAimRig.scene(
            None, engine, "Centre")} == {1, 2, 3, 4}
        engine, _ = _StaticAimRig(monkeypatch, fine=False).workspace()
        assert {ch for _, ch in _StaticAimRig.scene(
            None, engine, "Centre")} == {1, 2}

    @pytest.mark.parametrize("fine", [True, False],
                             ids=["fine", "coarse_only"])
    @pytest.mark.parametrize("axes", [("Pan",), ("Tilt",)],
                             ids=["pan_only", "tilt_only"])
    def test_single_axis_mode_exports_the_unconverted_aim(
            self, monkeypatch, axes, fine):
        """A mode with only pan or only tilt: the arbiter skips its
        hardware pass (the yoke conversion needs both axes), so the
        node gets the pool's solver aim as is, even on a converted,
        inverted head. The export must skip the conversion too."""
        rig = _StaticAimRig(monkeypatch, fine=fine, invert=True,
                            axes=axes)
        engine, _ = rig.workspace()
        for position_id, position in rig.positions():
            wire = rig.wire(position_id)
            assert wire, position
            assert rig.scene(engine, position) == wire, position

    @pytest.mark.parametrize("axis", ["Pan", "Tilt"],
                             ids=["pan_only", "tilt_only"])
    def test_single_axis_first_fixture_pad_preset_is_unconverted(
            self, monkeypatch, axis):
        """The pad exists when a fixture in the group has both axes,
        but aims for the group's FIRST fixture: when that one's mode
        has a single axis, the pad's coordinate on that axis is its
        wire byte, unconverted like the node gets it."""
        rig = _StaticAimRig(monkeypatch, fine=True, invert=True,
                            first_axes=(axis,))
        _, root = rig.workspace()
        first = rig.id_map[(1, 1)]
        for position_id, position in rig.positions():
            wire = rig.wire(position_id)
            x, y = rig.pad_preset(root, position)
            assert (x if axis == "Pan" else y) == wire[(first, 1)], \
                position

    def test_position_scenes_are_the_pool_positions(self, monkeypatch):
        """One scene per Live POSITION pool position, in the pool's
        order with its displayed names (the element preset and the
        marks included); the old fixed points (Center, Front, Up,
        Left, Right) are gone."""
        rig = _StaticAimRig(monkeypatch)
        assert [label for _, label in rig.positions()] == \
            STATIC_POSITION_NAMES
        engine, root = rig.workspace()
        scene_names = [fn.get("Name")[len("Movers - "):]
                       for fn in engine.iter("Function")
                       if fn.get("Type") == "Scene"
                       and fn.get("Name", "").startswith("Movers - ")
                       and fn.get("Name")[len("Movers - "):]
                       in STATIC_POSITION_NAMES + [
                           "Center", "Front", "Up", "Left", "Right"]]
        assert scene_names == STATIC_POSITION_NAMES
        pad_names = [p.findtext("Name") for p in root.iter("Preset")
                     if p.findtext("Type") == "Position"]
        assert pad_names == [f"Movers - {name}"
                             for name in STATIC_POSITION_NAMES]

    def test_pattern_positions_aim_each_head_at_its_own_point(
            self, monkeypatch):
        """Fan Out and Cross give each fixture its own target (the two
        heads sit either side of the centreline), so the scene is not
        one shared aim: each head's bytes are its own wire."""
        from utils.position_presets import (
            compute_presets, resolve_position_target,
        )
        rig = _StaticAimRig(monkeypatch)
        engine, _ = rig.workspace()
        presets = {p.preset_id: p for p in compute_presets(rig.config)}
        for position_id, label in (("preset:fanout", "Fan Out"),
                                   ("preset:cross", "Cross")):
            first, second = (resolve_position_target(
                rig.config, presets, position_id, fixture)
                for fixture in rig.fixtures)
            assert first != second, label
            assert rig.scene(engine, label) == rig.wire(position_id), \
                label

    def test_scene_names_are_unique_and_qlc_safe(self):
        """A mark that clashes with another position (case-insensitive)
        gets " (Mark)", then a number; control characters become
        spaces and an empty name falls back to "Mark"."""
        config = Configuration(spots={
            "centre": Spot(name="centre"),
            "Line\nBreak\t ": Spot(name="Line\nBreak\t "),
            "\x01": Spot(name="\x01"),
            "Centre (Mark)": Spot(name="Centre (Mark)"),
        })
        names = [label for _, label in export_positions(config)]
        assert names[6:] == ["centre (Mark)", "Line Break", "Mark",
                             "Centre (Mark) (Mark)"]
        assert len({n.casefold() for n in names}) == len(names)

    def test_a_placed_mark_appears_in_the_export(self, tmp_path):
        """A spike mark placed on the Stage tab becomes a position
        scene of every mover group and a Position preset of its XY
        pad, as it becomes a cell of the Live POSITION pool."""
        import os
        from utils.create_workspace import create_qlc_workspace
        rig = os.path.join(os.path.dirname(__file__), "..", "..",
                           "demos", "rigs", "club_band.lms")

        def export(config):
            out = str(tmp_path / "workspace.qxw")
            create_qlc_workspace(config, {
                "generate_vc": True, "group_controls": True,
                "movement_presets": True, "scene_presets": True},
                output_path=out)
            root = ET.parse(out).getroot()
            return ({fn.get("Name") for fn in root.iter()
                     if fn.tag.endswith("Function")},
                    {p.findtext("{*}Name") or p.findtext("Name")
                     for p in root.iter() if p.tag.endswith("Preset")})

        config = Configuration.load(rig)
        functions, presets = export(config)
        assert "Movers - Downstage" not in functions
        config.spots["Downstage"] = Spot(name="Downstage", x=1.0,
                                         y=-2.0, z=0.0)
        functions, presets = export(config)
        assert "Movers - Downstage" in functions
        assert "Movers - Downstage" in presets

    def test_mark_names_never_repeat_another_group_function(
            self, tmp_path):
        """A mark named like one of the group's other exported
        functions (a colour scene "Red", an intensity scene "100%", a
        movement EFX "Circle") gets " (Mark)" too: no two functions of
        the export share a name, so the operator can tell the position
        scene from the colour scene in QLC+'s Function Manager."""
        import collections
        import os
        from utils.create_workspace import create_qlc_workspace
        config = Configuration.load(os.path.join(
            os.path.dirname(__file__), "..", "..", "demos", "rigs",
            "club_band.lms"))
        clashing = ["Red", "circle", "100%", "Blackout"]
        config.spots = {name: Spot(name=name, x=1.0, y=-2.0, z=0.0)
                        for name in clashing}
        assert [label for _, label in export_positions(config)][6:] == \
            [f"{name} (Mark)" for name in clashing]
        out = str(tmp_path / "workspace.qxw")
        create_qlc_workspace(config, {
            "generate_vc": True, "group_controls": True,
            "movement_presets": True, "scene_presets": True},
            output_path=out)
        names = collections.Counter(
            fn.get("Name") for fn in ET.parse(out).getroot().iter()
            if fn.tag.endswith("Function") and fn.get("Name"))
        assert [n for n, c in names.items() if c > 1] == []
        for name in clashing:
            assert f"Movers - {name} (Mark)" in names


class TestLoopedYokeParity:
    """A long movement is exported as one period that QLC+ repeats: every
    pass must aim the real yoke where native playback aims it, alias and
    fine bytes included."""

    @pytest.mark.parametrize("aim", [
        (127.5, 127.5, 60, 60), (40.0, 200.0, 40, 40),
        (127.5, 60.0, 100, 20), (200.0, 127.5, 30, 90)],
        ids=["centre", "corner", "beyond_the_travel", "across_the_axis"])
    @pytest.mark.parametrize("shape", YOKE_SHAPES)
    def test_every_pass_matches_the_wire(self, monkeypatch, shape, aim):
        pan, tilt, pan_amplitude, tilt_amplitude = aim
        rig = _WireRig(monkeypatch)
        real, built = unified_sequence.build_unified_step, []

        def build(*args, **kwargs):
            built.append((kwargs["time_s"], kwargs["step_duration_ms"]))
            return real(*args, **kwargs)
        monkeypatch.setattr(unified_sequence, "build_unified_step", build)
        env = _env(_movement_block(
            effect_type=shape, end_time=64.0, pan=pan, tilt=tilt,
            pan_amplitude=pan_amplitude, tilt_amplitude=tilt_amplitude,
            phase_offset_enabled=True, phase_offset_degrees=60.0))
        steps, loops = _envelope_steps(
            rig.fixtures, rig.id_map, rig.defs, env, 120.0,
            all_lane_fixtures=rig.fixtures, config=rig.config)
        if shape == "static":
            assert not loops and len(steps) == 1
            return
        assert loops
        period = sum(int(step.get("Hold")) for step in steps)
        # Steps are sampled at exact fractions of a millisecond; those of
        # equal values are merged, so look the times up as they were built.
        grid, at = {}, 0
        for time_s, hold in built:
            grid[at] = time_s
            at += hold
        last = 64000 // period - 1
        for turn in {0, 1, last}:
            at = 0
            for step in steps:
                got = parse_step_values(step.text)
                want = rig.wire(
                    [env], grid[at] + turn * period / 1000.0)
                for fid in rig.id_map.values():
                    for coarse, fine in ((1, 3), (2, 4)):
                        have = got.get((fid, coarse), 0) * 256 \
                            + got.get((fid, fine), 0)
                        wire = want[(fid, coarse)] * 256 + want[(fid, fine)]
                        assert abs(have - wire) <= 1, (turn, at, coarse)
                at += int(step.get("Hold"))
