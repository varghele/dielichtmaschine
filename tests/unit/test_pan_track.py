# tests/unit/test_pan_track.py
"""The pan alias per movement block (docs/yoke-export-parity-plan.md,
Stage 3, utils/pan_track).

A yoke with more than 360 degrees of pan reaches most beam directions
at two pan values a full turn apart. The conversion used to return the
principal value per frame, so a figure crossing -180/180 swung the head
a full turn mid-figure. Each movement block now has a deterministic pan
TRACK (built from the block alone), every frame takes the alias nearest
it, and the arbiter applies it only for the producer whose claim wins
the mover's pan channel. The export side (the same track per step) is
pinned in tests/unit/test_export_live_parity.py (TestPanAliasPerBlock).
"""

import math

import pytest

from config.models import (
    Configuration, Fixture, FixtureGroup, FixtureMode, LightBlock,
    LightLane, MovementBlock, Universe,
)
from utils.artnet.arbiter import OutputArbiter, merge_pan_references
from utils.artnet.dmx_manager import FixtureChannelMap
from utils.artnet.shows_artnet_controller import ShowsArtNetController
from utils.pan_track import (
    PanTrackCache, blend_references, build_pan_track, figure_key,
    pan_alias, track_reference,
)
from utils.yoke import solver_to_gdtf_axes, wire_pan_tilt

PAN, TILT, PAN_FINE = 5, 6, 7   # mock_fixture_def offsets (address 1)
FULL_TURN = 270.0


def _wrap180(value):
    return (value + 180.0) % 360.0 - 180.0


# ── pan_alias ────────────────────────────────────────────────────────

class TestPanAlias:
    def test_takes_the_alias_nearest_the_reference(self):
        assert pan_alias(-170.0, 160.0, 270.0) == pytest.approx(190.0)
        assert pan_alias(170.0, -160.0, 270.0) == pytest.approx(-190.0)
        assert pan_alias(10.0, 200.0, 270.0) == pytest.approx(10.0)

    def test_stays_inside_the_travel(self):
        # 190 + 360 = 550 and -170 - 360 are outside a 540 yoke.
        assert pan_alias(-170.0, 600.0, 270.0) == pytest.approx(190.0)
        assert pan_alias(100.0, -400.0, 270.0) == pytest.approx(-260.0)

    def test_tie_goes_to_the_centre(self):
        assert pan_alias(-90.0, 90.0, 270.0) == pytest.approx(-90.0)

    def test_no_second_alias_under_360_degrees(self):
        assert pan_alias(170.0, -170.0, 150.0) == pytest.approx(170.0)


# ── build_pan_track ─────────────────────────────────────────────────

def _principal(unwrapped):
    return lambda x: _wrap180(unwrapped(x))


class TestBuildPanTrack:
    def test_a_figure_across_the_boundary_is_one_continuous_curve(self):
        figure = lambda x: 150.0 + 100.0 * math.sin(2 * math.pi * x)
        track = build_pan_track(_principal(figure), 2.0, 270.0)
        assert track.cyclic
        for x in (0.0, 0.1, 0.25, 0.5, 0.75, 0.9):
            assert track_reference(track, x) == pytest.approx(
                figure(x), abs=1.0)
        # Cyclic: a later cycle reads the same curve.
        assert track_reference(track, 3.25) == pytest.approx(
            track_reference(track, 0.25))

    def test_the_curve_is_placed_inside_the_travel(self):
        # 200 to 300: only the -160 to -60 placement fits 540 degrees.
        figure = lambda x: 250.0 + 50.0 * math.sin(2 * math.pi * x)
        track = build_pan_track(_principal(figure), 1.0, 270.0)
        assert max(track.us) <= 270.0 and min(track.us) >= -270.0
        assert track_reference(track, 0.25) == pytest.approx(-60.0, abs=1)

    def test_free_half_turns_close_the_cycle(self):
        """The beam passing the pan axis: the pan jumps 180 degrees at
        once, either way round. The track picks the directions so the
        curve closes over a cycle (no net turn per cycle)."""
        def principal(x):
            base = 20.0 * math.sin(2 * math.pi * x)
            return _wrap180(base + (180.0 if 0.25 <= x % 1.0 < 0.75
                                    else 0.0))
        track = build_pan_track(principal, 4.0, 270.0)
        assert track.us[-1] == pytest.approx(track.us[0], abs=1e-6)
        assert max(track.us) - min(track.us) < 270.0

    def test_a_closed_curve_beats_an_equally_compact_open_one(self):
        """The first choice criterion on its own: the figure rises
        continuously 0 to 400 and back to 200, then the beam passes the
        pan axis (a free jump to 0 or 360). Both ways span the same 400
        degrees, so travel, span and centring tie; the short way (+160)
        leaves a net turn per cycle, the long way (-200) closes it."""
        def unwrapped(x):
            x %= 1.0
            if x <= 0.25:
                return 1600.0 * x
            if x < 0.5:
                return 400.0 - 800.0 * (x - 0.25)
            return 360.0
        track = build_pan_track(_principal(unwrapped), 3.0, 270.0)
        assert track.us[-1] == pytest.approx(track.us[0], abs=1e-6)
        assert max(track.us) - min(track.us) == pytest.approx(400.0,
                                                              abs=1.0)

    def test_a_short_block_tracks_the_part_it_covers(self):
        # 170 to 210 fits either way; the placement nearer centre wins.
        figure = lambda x: 170.0 + 40.0 * x / 0.4
        track = build_pan_track(_principal(figure), 0.4, 270.0)
        assert not track.cyclic
        assert track.xs[-1] == pytest.approx(0.4)
        assert track_reference(track, 0.0) == pytest.approx(-190.0, abs=1)
        assert track_reference(track, 0.4) == pytest.approx(-150.0, abs=1)
        assert track_reference(track, 9.0) == pytest.approx(-150.0, abs=1)

    def test_a_fixed_aim_is_one_sample(self):
        calls = []

        def principal(x):
            calls.append(x)
            return 175.0
        track = build_pan_track(principal, 3.0, 270.0, samples=1)
        assert calls == [0.0]
        assert track_reference(track, 0.7) == pytest.approx(175.0)


class TestPanTrackCache:
    def test_builds_a_track_once_per_key(self):
        calls = []

        def principal(x):
            calls.append(x)
            return 10.0
        cache = PanTrackCache()
        for position in (0.1, 0.5, 0.9):
            cache.reference(("k",), principal, 2.0, position, 270.0)
        built = len(calls)
        assert built > 1
        cache.reference(("k",), principal, 2.0, 0.3, 270.0)
        assert len(calls) == built
        cache.reference(("other",), principal, 2.0, 0.3, 270.0)
        assert len(calls) == 2 * built and len(cache) == 2

    def test_is_bounded(self):
        cache = PanTrackCache(limit=2)
        for key in range(5):
            cache.reference((key,), lambda x: 0.0, 1.0, 0.0, 270.0,
                            static=True)
        assert len(cache) <= 2


class TestFigureKey:
    """The cache key is the figure's CONTENT: an edit during playback
    must build a new track, or native (a cache per DMXManager) and the
    export (one cache per process) pick aliases from different tracks
    depending on what each cached first."""

    @staticmethod
    def _setup():
        from types import SimpleNamespace
        from config.models import Spot
        fixture = _mover()
        config = Configuration(
            fixtures=[fixture],
            groups={"G": FixtureGroup(name="G", fixtures=[fixture])},
            universes={1: Universe(id=1, name="U1", output={})},
            spots={"S": Spot(name="S", x=1.0, y=-2.0, z=0.0)})
        block = _sweep(target_spot_name="S", target_point=[0.5, 0.5, 0.0],
                       target_plane_name="P")
        plane = SimpleNamespace(point=(0.0, 0.0, 0.0),
                                u_axis=(1.0, 0.0, 0.0),
                                v_axis=(0.0, 1.0, 0.0))
        return fixture, config, block, plane

    @staticmethod
    def _key(fixture, config, block, plane, index=0, total=1, cycles=4.0,
             wire=((540.0, 270.0), True, (0, 0))):
        return figure_key(block, fixture, config, index, total, cycles,
                          plane, wire)

    def test_equal_content_equal_key(self):
        a = self._key(*self._setup())
        b = self._key(*self._setup())
        assert a == b and hash(a) == hash(b)

    @pytest.mark.parametrize("field, value", [
        ("effect_type", "circle"), ("pan", 171.0), ("tilt", 120.0),
        ("pan_min", 10.0), ("pan_max", 200.0), ("tilt_min", 10.0),
        ("tilt_max", 200.0), ("pan_amplitude", 30.0),
        ("tilt_amplitude", 5.0), ("lissajous_ratio", "2:3"),
        ("phase_offset_enabled", True), ("phase_offset_degrees", 90.0),
        ("target_spot_name", "T"), ("target_point", [0.5, 0.6, 0.0]),
        ("target_plane_name", "Q"),
    ])
    def test_every_figure_field_is_in_the_key(self, field, value):
        fixture, config, block, plane = self._setup()
        before = self._key(fixture, config, block, plane)
        setattr(block, field, value)
        assert self._key(fixture, config, block, plane) != before

    @pytest.mark.parametrize("axis", ["x", "y", "z"])
    def test_moving_the_target_spot_changes_the_key(self, axis):
        fixture, config, block, plane = self._setup()
        before = self._key(fixture, config, block, plane)
        spot = config.spots["S"]
        setattr(spot, axis, getattr(spot, axis) + 0.25)
        assert self._key(fixture, config, block, plane) != before

    @pytest.mark.parametrize("attr", ["point", "u_axis", "v_axis"])
    def test_moving_the_target_plane_changes_the_key(self, attr):
        fixture, config, block, plane = self._setup()
        before = self._key(fixture, config, block, plane)
        setattr(plane, attr, (0.0, 0.0, 1.0))
        assert self._key(fixture, config, block, plane) != before

    @pytest.mark.parametrize("field, value", [
        ("x", 1.5), ("y", -1.0), ("name", "MH9"),
    ])
    def test_the_fixture_place_is_in_the_key(self, field, value):
        fixture, config, block, plane = self._setup()
        before = self._key(fixture, config, block, plane)
        setattr(fixture, field, value)
        assert self._key(fixture, config, block, plane) != before

    @pytest.mark.parametrize("field, value", [
        ("default_z_height", 6.0), ("default_mounting", "standing"),
        ("default_yaw", 45.0), ("default_pitch", 10.0),
        ("default_roll", 5.0),
    ])
    def test_the_primary_group_height_and_orientation_are_in_the_key(
            self, field, value):
        """The mover takes its height and orientation from its primary
        group (the defaults), as the aim reads them."""
        fixture, config, block, plane = self._setup()
        assert fixture.z_uses_group_default
        assert fixture.orientation_uses_group_default
        before = self._key(fixture, config, block, plane)
        setattr(config.groups["G"], field, value)
        assert self._key(fixture, config, block, plane) != before

    @pytest.mark.parametrize("field, value", [
        ("z", 6.0), ("mounting", "standing"), ("yaw", 45.0),
        ("pitch", 10.0), ("roll", 5.0),
    ])
    def test_the_own_height_and_orientation_are_in_the_key(self, field,
                                                           value):
        fixture, config, block, plane = self._setup()
        fixture.z_uses_group_default = False
        fixture.orientation_uses_group_default = False
        before = self._key(fixture, config, block, plane)
        setattr(fixture, field, value)
        assert self._key(fixture, config, block, plane) != before

    @pytest.mark.parametrize("change", [
        {"index": 1, "total": 2}, {"total": 3}, {"cycles": 0.5},
        {"wire": ((540.0, 270.0), False, (0, 0))},
        {"wire": ((540.0, 270.0), True, (127, 127))},
        {"wire": ((630.0, 270.0), True, (0, 0))},
    ])
    def test_place_in_the_lane_coverage_and_wire_are_in_the_key(
            self, change):
        fixture, config, block, plane = self._setup()
        before = self._key(fixture, config, block, plane)
        assert self._key(fixture, config, block, plane, **change) != before

    def test_whole_cycles_share_a_key(self):
        """A cyclic track reads the same curve for any cycle count of
        at least one, so those share it; a partial cycle does not."""
        fixture, config, block, plane = self._setup()
        assert self._key(fixture, config, block, plane, cycles=2.0) == \
            self._key(fixture, config, block, plane, cycles=4.0)


def test_crossfade_references_blend_like_the_pan():
    assert blend_references([(100.0, 1.0), (200.0, 0.25)]) == \
        pytest.approx(125.0)
    assert blend_references([(100.0, 1.0), (None, 0.5)]) is None
    assert blend_references([]) is None


# ── the conversion ──────────────────────────────────────────────────

class TestWirePanTiltReference:
    # Solver pan ~92 degrees, tilt 0: just across the converted pan's
    # -180/180 boundary on the synthetic (hanging) yoke.
    SOLVER = (170, 0, 127, 0)

    def test_no_reference_keeps_the_principal_value(self):
        plain = wire_pan_tilt(*self.SOLVER, 540.0, 270.0, True)
        assert wire_pan_tilt(*self.SOLVER, 540.0, 270.0, True,
                             pan_reference=None) == plain

    def test_the_reference_picks_the_other_alias_same_beam(self):
        plain = wire_pan_tilt(*self.SOLVER, 540.0, 270.0, True)
        plain_deg = ((plain.pan * 256 + plain.pan_fine) / 65535.0
                     - 0.5) * 540.0
        other = wire_pan_tilt(*self.SOLVER, 540.0, 270.0, True,
                              pan_reference=plain_deg - 360.0)
        other_deg = ((other.pan * 256 + other.pan_fine) / 65535.0
                     - 0.5) * 540.0
        assert other_deg == pytest.approx(plain_deg - 360.0, abs=0.02)
        assert (other.tilt, other.tilt_fine) == (plain.tilt,
                                                 plain.tilt_fine)

    def test_inversion_applies_after_the_alias(self):
        other = wire_pan_tilt(*self.SOLVER, 540.0, 270.0, True,
                              pan_reference=-300.0)
        inverted = wire_pan_tilt(*self.SOLVER, 540.0, 270.0, True,
                                 invert_pan=True, pan_reference=-300.0)
        assert inverted.pan * 256 + inverted.pan_fine == \
            65535 - (other.pan * 256 + other.pan_fine)


# ── the arbiter: who owns the reference ─────────────────────────────

class _Map:
    def __init__(self, name):
        self.fixture = type("F", (), {"name": name})()
        self.pan_channels = [PAN]

    @staticmethod
    def get_absolute_address(offset):
        return 1, offset


def _claim(*channels):
    values, mask = bytearray(512), bytearray(512)
    for ch in channels:
        mask[ch] = 1
    return {1: (bytes(values), bytes(mask))}


class _Layer:
    def __init__(self, refs=None):
        self.refs = refs

    def pan_references(self):
        return self.refs


class TestMergePanReferences:
    MAPS = {"MH1": _Map("MH1")}

    def test_the_layer_that_claims_the_pan_owns_its_reference(self):
        out = merge_pan_references(
            [(_Layer({"MH1": 190.0}), _claim(PAN, TILT))], self.MAPS)
        assert out == {"MH1": 190.0}

    def test_a_layer_above_without_a_reference_clears_it(self):
        """The Live busk aiming the mover: its aim keeps the principal
        value, whatever the show underneath was doing."""
        out = merge_pan_references(
            [(_Layer({"MH1": 190.0}), _claim(PAN)),
             (object(), _claim(PAN))], self.MAPS)
        assert out == {}

    def test_a_layer_above_that_leaves_the_pan_alone_keeps_it(self):
        out = merge_pan_references(
            [(_Layer({"MH1": 190.0}), _claim(PAN)),
             (object(), _claim(TILT + 3))], self.MAPS)
        assert out == {"MH1": 190.0}

    def test_no_claim_no_reference(self):
        assert merge_pan_references(
            [(_Layer({"MH1": 190.0}), _claim(TILT))], self.MAPS) == {}
        assert merge_pan_references(
            [(_Layer(None), _claim(PAN))], self.MAPS) == {}


# ── end to end: timeline playback through the arbiter ───────────────

class _Sender:
    target_ip = "127.0.0.1"

    def __init__(self):
        self.sent = []

    def send_dmx(self, universe, data, force=False):
        self.sent.append((universe, bytes(data)))
        return True

    def close(self):
        pass


def _mover(name="MH1", address=1, x=0.0):
    return Fixture(
        universe=1, address=address, manufacturer="TestMfr",
        model="TestModel", name=name, group="G", current_mode="Standard",
        available_modes=[FixtureMode(name="Standard", channels=10)],
        type="MH", x=x, y=0.0, z=4.0)


def _sweep(**kw):
    """A pan sweep (solver pan 145 to 195 at 540 degrees: about 51 to
    130 degrees, so the converted pan crosses -180/180) over four
    cycles."""
    fields = dict(start_time=0.0, end_time=8.0, effect_type="linear_sweep",
                  pan=170.0, tilt=127.0, pan_amplitude=25.0,
                  tilt_amplitude=0.0, effect_speed="1")
    fields.update(kw)
    return MovementBlock(**fields)


def _playback(monkeypatch, mock_fixture_def, blocks):
    import utils.yoke as yoke
    monkeypatch.setitem(yoke._YOKE_CACHE,
                        ("TestMfr", "TestModel", "Standard"), (True, True))
    fixture = _mover()
    config = Configuration(
        fixtures=[fixture],
        groups={"G": FixtureGroup(name="G", fixtures=[fixture])},
        universes={1: Universe(id=1, name="U1", output={})})
    sender, mirror = _Sender(), _Sender()
    arbiter = OutputArbiter(config=config, sender=sender)
    arbiter.set_broadcast_mirror(True, sender=mirror)
    controller = ShowsArtNetController(
        config, {"TestMfr_TestModel": mock_fixture_def}, arbiter=arbiter)
    env = LightBlock(start_time=min(b.start_time for b in blocks),
                     end_time=max(b.end_time for b in blocks),
                     effect_name="")
    env.movement_blocks.extend(blocks)
    controller.set_light_lanes([LightLane(name="L", fixture_targets=["G"],
                                          light_blocks=[env])])
    controller.output_enabled = True
    assert controller.start_playback()
    return controller, arbiter, sender, mirror


def _pan_degrees(data):
    return ((data[PAN] * 256 + data[PAN_FINE]) / 65535.0 - 0.5) * 540.0


def _play(controller, arbiter, sender, times):
    out = []
    for t in times:
        controller.current_time = t
        sender.sent.clear()
        arbiter.tick_once(0.0)
        out.append(dict(sender.sent)[0])
    return out


class TestPlaybackKeepsTheAlias:
    TIMES = [i * 0.02 for i in range(400)]

    def test_no_full_turn_inside_the_block(self, monkeypatch,
                                           mock_fixture_def):
        """Before Stage 3 the wire swung a full turn every time the
        sweep crossed the boundary."""
        controller, arbiter, sender, _ = _playback(
            monkeypatch, mock_fixture_def, [_sweep()])
        pans = [_pan_degrees(d) for d in _play(controller, arbiter, sender,
                                               self.TIMES)]
        jumps = [abs(b - a) for a, b in zip(pans, pans[1:])]
        assert max(jumps) < 30.0
        assert max(pans) - min(pans) > 60.0   # it does sweep
        assert all(abs(p) <= 270.0 for p in pans)

    def test_same_beam_as_the_principal_conversion(self, monkeypatch,
                                                   mock_fixture_def):
        """Only the pan alias changes: modulo a full turn every frame
        carries the principal conversion's pan, and the tilt bytes are
        untouched."""
        controller, arbiter, sender, mirror = _playback(
            monkeypatch, mock_fixture_def, [_sweep()])
        frames = _play(controller, arbiter, sender, self.TIMES[::7])
        fmap = FixtureChannelMap(controller.config.fixtures[0],
                                 mock_fixture_def, controller.config)
        assert fmap.pan_range == 540.0
        mirrors = [d for _, d in mirror.sent][-len(frames):]
        for wire, solver in zip(frames, mirrors):
            principal = wire_pan_tilt(solver[PAN], solver[PAN_FINE],
                                      solver[TILT], solver[TILT + 2],
                                      540.0, 270.0, True)
            principal_deg = ((principal.pan * 256 + principal.pan_fine)
                             / 65535.0 - 0.5) * 540.0
            assert _wrap180(_pan_degrees(wire) - principal_deg) == \
                pytest.approx(0.0, abs=0.02)
            assert (wire[TILT], wire[TILT + 2]) == (principal.tilt,
                                                    principal.tilt_fine)

    def test_the_mirror_keeps_the_solver_frame(self, monkeypatch,
                                               mock_fixture_def):
        """The visualizer feed (mirror and local callback) is the
        solver frame, untouched by the alias: a pan a full turn away
        draws the same pose, so the 3D view stays truthful."""
        controller, arbiter, sender, mirror = _playback(
            monkeypatch, mock_fixture_def, [_sweep()])
        wire = _play(controller, arbiter, sender, self.TIMES[:50])[-1]
        solver = controller.dmx_manager.get_dmx_data(1)
        mirrored = [d for _, d in mirror.sent][-1]
        position = slice(PAN, PAN_FINE + 2)
        assert mirrored[position] == solver[position]
        assert wire[position] != solver[position]

    def test_paused_playback_resends_the_reference(self, monkeypatch,
                                                   mock_fixture_def):
        controller, arbiter, sender, _ = _playback(
            monkeypatch, mock_fixture_def, [_sweep()])
        playing = _play(controller, arbiter, sender, [1.37])[0]
        controller.pause_playback()
        assert controller.pan_references()
        paused = _play(controller, arbiter, sender, [5.0])[0]
        assert paused == playing

    def test_live_on_top_keeps_the_principal_value(self, monkeypatch,
                                                   mock_fixture_def):
        controller, arbiter, sender, _ = _playback(
            monkeypatch, mock_fixture_def, [_sweep()])

        class _Live:
            def render(self, now):
                values, mask = bytearray(512), bytearray(512)
                values[PAN], values[TILT] = 170, 127
                values[PAN_FINE] = values[TILT + 2] = 0
                for ch in (PAN, TILT, PAN_FINE, TILT + 2):
                    mask[ch] = 1
                return {1: (bytes(values), bytes(mask))}
        arbiter.set_live_layer(_Live())
        wires = _play(controller, arbiter, sender, self.TIMES[::20])
        principal = wire_pan_tilt(170, 0, 127, 0, 540.0, 270.0, True)
        assert {(w[PAN], w[PAN_FINE]) for w in wires} == {
            (principal.pan, principal.pan_fine)}


class TestAutoKeepsTheAlias:
    """Auto mode's movement blocks keep their alias like the
    timeline's: AutoDMXController.pan_references hands its DMXManager's
    references to the arbiter."""

    @staticmethod
    def _auto(monkeypatch, mock_fixture_def):
        from auto.dmx_output import AutoDMXController
        import utils.yoke as yoke
        monkeypatch.setitem(yoke._YOKE_CACHE,
                            ("TestMfr", "TestModel", "Standard"),
                            (True, True))
        fixture = _mover()
        config = Configuration(
            fixtures=[fixture],
            groups={"G": FixtureGroup(name="G", fixtures=[fixture])},
            universes={1: Universe(id=1, name="U1", output={})})
        sender = _Sender()
        arbiter = OutputArbiter(config=config, sender=sender)
        controller = AutoDMXController(
            config, {"TestMfr_TestModel": mock_fixture_def},
            arbiter=arbiter)
        return controller, arbiter, sender, fixture

    def test_no_full_turn_inside_an_auto_block(self, monkeypatch,
                                               mock_fixture_def):
        controller, arbiter, sender, fixture = self._auto(
            monkeypatch, mock_fixture_def)
        assert controller.start()
        controller.dmx_manager.block_started(
            "auto:G", [fixture], _sweep(), "movement", 0.0)
        pans = []
        for i in range(400):
            sender.sent.clear()
            arbiter.tick_once(i * 0.02)
            pans.append(_pan_degrees(dict(sender.sent)[0]))
        assert controller.pan_references()
        jumps = [abs(b - a) for a, b in zip(pans, pans[1:])]
        assert max(jumps) < 30.0
        assert max(pans) - min(pans) > 60.0
        controller.stop()

    def test_a_stopped_controller_hands_no_reference(self, monkeypatch,
                                                     mock_fixture_def):
        controller, _, _, fixture = self._auto(monkeypatch,
                                               mock_fixture_def)
        controller.dmx_manager.block_started(
            "auto:G", [fixture], _sweep(), "movement", 0.0)
        controller.dmx_manager.update_dmx(1.0)
        assert controller.dmx_manager.pan_references
        assert controller.pan_references() == {}


def test_principal_conversion_crosses_the_boundary():
    """The scenario's premise: on the synthetic yoke the sweep's solver
    range straddles the converted pan's -180/180 boundary."""
    lo = solver_to_gdtf_axes((145 * 256 / 65535 - 0.5) * 540, 0, True)[0]
    hi = solver_to_gdtf_axes((195 * 256 / 65535 - 0.5) * 540, 0, True)[0]
    assert lo > 90.0 and hi < -90.0
