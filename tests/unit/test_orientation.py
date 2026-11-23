# tests/unit/test_orientation.py
"""Unit tests for utils/orientation.py - the mounting presets, the one
rotation convention, and pan/tilt calculations.

The mounting presets are BODY orientations (how the chassis sits), not
home-beam directions - see the module comment in utils/orientation.py.
They are pinned here by their exact angle values (restored 2026-07-13 to
the pre-rebrand convention after the 2026-07-12 beam-direction table
broke real mover rigs). What actually matters for aiming - that a mover
lands its beam on the target, not its mirror image - is pinned
end-to-end by TestAimingEndToEnd, which closes the solve+render loop.
"""

import math
import pytest
import numpy as np
from utils.orientation import (
    MOUNTING_PRESET_ANGLES,
    calculate_pan_tilt,
    fixture_rotation_matrix,
    migrate_orientation_angles,
    pan_tilt_fraction,
    pan_tilt_to_dmx,
    pan_tilt_to_dmx16,
    preset_angles,
)


class TestMountingPresets:
    """The presets are the pre-rebrand body orientations (restored
    2026-07-13). Pinned by value so the 2026-07-12 beam-direction table
    can never silently come back."""

    @pytest.mark.parametrize("mounting,angles", [
        ('hanging',    (0.0, 90.0, 0.0)),    # chassis flipped, hung
        ('standing',   (0.0, -90.0, 0.0)),   # chassis upright
        # All four walls were swapped with their opposites in the
        # pre-rebrand table; user-verified 2026-07-13: yaw 180 faces
        # the audience (back wall), yaw +90 faces stage right (left
        # wall mount).
        ('wall_left',  (90.0, 0.0, 0.0)),
        ('wall_right', (-90.0, 0.0, 0.0)),
        ('wall_back',  (180.0, 0.0, 0.0)),
        ('wall_front', (0.0, 0.0, 0.0)),
    ], ids=lambda v: v if isinstance(v, str) else "")
    def test_preset_values(self, mounting, angles):
        assert preset_angles(mounting) == angles

    def test_all_presets_defined(self):
        assert set(MOUNTING_PRESET_ANGLES) == {
            'hanging', 'standing', 'wall_left', 'wall_right',
            'wall_back', 'wall_front'}

    def test_hanging_is_a_pitch_flip_not_the_beam_math_roll(self):
        # The 2026-07-12 regression stored hanging as roll -90 (a
        # home-beam-points-down value); the real convention is a +90
        # pitch that flips the chassis to hang. Guard against reverting.
        assert preset_angles('hanging') == (0.0, 90.0, 0.0)
        assert preset_angles('standing') == (0.0, -90.0, 0.0)


class TestFixtureRotationMatrix:

    def test_returns_3x3(self):
        assert fixture_rotation_matrix(0, 0, 0).shape == (3, 3)

    def test_is_orthogonal(self):
        R = fixture_rotation_matrix(45, 30, 15)
        np.testing.assert_allclose(R @ R.T, np.eye(3), atol=1e-10)

    def test_determinant_is_one(self):
        # A proper rotation, never a reflection.
        R = fixture_rotation_matrix(90, 45, 10)
        assert abs(np.linalg.det(R) - 1.0) < 1e-10


class TestMigration:
    """Configs written before the fix carry `mounting` next to zeroed
    angles (or the old dialog's angles); load rewrites them."""

    def test_zeroed_angles_take_the_preset(self):
        assert migrate_orientation_angles('hanging', 0.0, 0.0, 0.0) == \
            preset_angles('hanging')
        assert migrate_orientation_angles('wall_back', 0.0, 0.0, 0.0) == \
            preset_angles('wall_back')

    def test_beam_math_angles_are_corrected(self):
        # Configs saved by the broken 2026-07-12 version stored the
        # beam-direction values; load must correct them back.
        assert migrate_orientation_angles('hanging', 0.0, 0.0, -90.0) == \
            preset_angles('hanging')          # -> (0, 90, 0)
        assert migrate_orientation_angles('standing', 0.0, 0.0, 90.0) == \
            preset_angles('standing')         # -> (0, -90, 0)
        assert migrate_orientation_angles('wall_back', 90.0, 0.0, 0.0) == \
            preset_angles('wall_back')        # -> (180, 0, 0)

    def test_swapped_wall_pairs_are_corrected(self):
        # The pre-rebrand table (and the brief 2026-07-13 revert) had
        # every wall carrying its opposite's yaw. Configs saved with the
        # old values heal on load: wall_back stored as zeros hits the
        # zero rule; the other three hit the swapped-wall rule.
        assert migrate_orientation_angles('wall_back', 0.0, 0.0, 0.0) == \
            (180.0, 0.0, 0.0)
        assert migrate_orientation_angles('wall_front', 180.0, 0.0, 0.0) == \
            (0.0, 0.0, 0.0)
        assert migrate_orientation_angles('wall_left', -90.0, 0.0, 0.0) == \
            (90.0, 0.0, 0.0)
        assert migrate_orientation_angles('wall_right', 90.0, 0.0, 0.0) == \
            (-90.0, 0.0, 0.0)
        # The NEW canonical values are left alone (idempotent).
        assert migrate_orientation_angles('wall_back', 180.0, 0.0, 0.0) == \
            (180.0, 0.0, 0.0)
        assert migrate_orientation_angles('wall_left', 90.0, 0.0, 0.0) == \
            (90.0, 0.0, 0.0)

    def test_custom_orientation_is_left_alone(self):
        assert migrate_orientation_angles('hanging', 33.0, 12.0, -5.0) == \
            (33.0, 12.0, -5.0)

    def test_is_idempotent(self):
        for mounting in MOUNTING_PRESET_ANGLES:
            once = migrate_orientation_angles(mounting,
                                              *preset_angles(mounting))
            twice = migrate_orientation_angles(mounting, *once)
            assert once == preset_angles(mounting)
            assert twice == once

    def test_unknown_mounting_is_left_alone(self):
        assert migrate_orientation_angles('bogus', 0.0, 0.0, 0.0) == \
            (0.0, 0.0, 0.0)


class TestPanTiltToDmx:
    """The 8-bit byte for an axis without a fine channel: the one the
    16-bit decode (coarse * 256 / 65535, fine 0) puts nearest the angle
    (docs/yoke-export-parity-plan.md, centre convention, 2026-11-23).
    It used to be int(127 + n * 127): centre 127, travel 0..254."""

    def test_center_position(self):
        pan_dmx, tilt_dmx = pan_tilt_to_dmx(0.0, 0.0)
        assert pan_dmx == 128      # 32767.5 / 256 = 127.998
        assert tilt_dmx == 128

    def test_max_pan(self):
        pan_dmx, tilt_dmx = pan_tilt_to_dmx(270.0, 0.0, pan_range=540.0)
        assert pan_dmx == 255

    def test_min_pan(self):
        pan_dmx, tilt_dmx = pan_tilt_to_dmx(-270.0, 0.0, pan_range=540.0)
        assert pan_dmx == 0

    def test_clamping(self):
        pan_dmx, tilt_dmx = pan_tilt_to_dmx(999.0, -999.0)
        assert (pan_dmx, tilt_dmx) == (255, 0)

    def test_pan_inversion(self):
        pan_normal, _ = pan_tilt_to_dmx(90.0, 0.0, pan_range=540.0)
        pan_inverted, _ = pan_tilt_to_dmx(90.0, 0.0, pan_range=540.0, pan_inverted=True)
        assert pan_normal > 128
        assert pan_inverted < 128

    def test_tilt_inversion(self):
        _, tilt_normal = pan_tilt_to_dmx(0.0, 45.0, tilt_range=270.0)
        _, tilt_inverted = pan_tilt_to_dmx(0.0, 45.0, tilt_range=270.0, tilt_inverted=True)
        assert tilt_normal > 128
        assert tilt_inverted < 128

    @pytest.mark.parametrize("full_range", [540.0, 270.0, 190.0])
    def test_the_byte_decodes_within_half_a_step(self, full_range):
        """Over many random angles the decoded byte lands within half a
        coarse step of the angle (the old encode: up to 3 steps off)."""
        import random
        rnd = random.Random(7)
        step = full_range * 256 / 65535
        top = (65280 / 65535 - 0.5) * full_range   # byte 255's angle
        for _ in range(5000):
            deg = rnd.uniform(-full_range / 2, top)
            byte = pan_tilt_to_dmx(deg, 0.0, full_range, 270.0)[0]
            decoded = (byte * 256 / 65535 - 0.5) * full_range
            assert abs(decoded - deg) <= step / 2 + 1e-9


class TestCalculatePanTilt:

    def test_target_at_fixture_returns_zero(self):
        """When target == fixture position, should return (0, 0)."""
        pan, tilt = calculate_pan_tilt(5, 3, 4, 5, 3, 4, 'hanging', 0, 0, 0)
        assert pan == 0.0
        assert tilt == 0.0

    def test_returns_tuple_of_two(self):
        result = calculate_pan_tilt(0, 0, 3, 5, 5, 0, 'hanging', 0, -90, 0)
        assert len(result) == 2

    def test_result_within_range(self):
        pan, tilt = calculate_pan_tilt(0, 0, 5, 3, 3, 0, 'hanging', 0, -90, 0)
        assert -270 <= pan <= 270
        assert -135 <= tilt <= 135


class TestPanTiltToDmx16:
    """16-bit encode: coarse + fine, decoded as coarse*256 + fine by
    the visualizer's MovementComponent and real fixtures alike."""

    def test_center_is_exact_half_travel(self):
        pan_c, pan_f, tilt_c, tilt_f = pan_tilt_to_dmx16(0.0, 0.0)
        assert (pan_c * 256 + pan_f) == 32768   # 32768/65535 = 0.5
        assert (tilt_c * 256 + tilt_f) == 32768

    def test_extremes_hit_the_rails(self):
        pan_c, pan_f, tilt_c, tilt_f = pan_tilt_to_dmx16(270.0, -135.0)
        assert (pan_c, pan_f) == (255, 255)     # +half range -> 65535
        assert (tilt_c, tilt_f) == (0, 0)       # -half range -> 0

    def test_clamps_beyond_range(self):
        pan_c, pan_f, _, _ = pan_tilt_to_dmx16(9999.0, 0.0)
        assert (pan_c, pan_f) == (255, 255)

    def test_inversion(self):
        normal = pan_tilt_to_dmx16(90.0, 0.0)
        inverted = pan_tilt_to_dmx16(90.0, 0.0, pan_inverted=True)
        # Mirrored around the centre of travel (rounding may split a
        # half-step either way).
        total = (normal[0] * 256 + normal[1]) + \
            (inverted[0] * 256 + inverted[1])
        assert total in (65535, 65536)

    def test_round_trip_accuracy_beats_8_bit(self):
        # 21.8 deg pan on a 540 range: the 8-bit step is ~2.1 deg; the
        # 16-bit decode must come back within one 16-bit step.
        pan_deg = 21.8
        pan_c, pan_f, _, _ = pan_tilt_to_dmx16(pan_deg, 0.0, 540.0, 270.0)
        decoded = ((pan_c * 256 + pan_f) / 65535.0 - 0.5) * 540.0
        assert abs(decoded - pan_deg) < 540.0 / 65535 + 1e-9

    def test_one_mapping_for_8_and_16_bits(self):
        """The 8-bit byte is the 16-bit value's nearest coarse step:
        both scale the one travel fraction (pan_tilt_fraction). Before
        2026-11-23 the 8-bit encode put the centre at 127 and the end
        at 254, up to 2 steps from the 16-bit coarse byte."""
        for pan in (-270.0, -200.0, -21.8, 0.0, 45.0, 180.0, 267.0):
            pan_c, pan_f, _, _ = pan_tilt_to_dmx16(pan, 0.0)
            coarse8 = pan_tilt_to_dmx(pan, 0.0)[0]
            assert abs(coarse8 * 256 - (pan_c * 256 + pan_f)) <= 128
            assert pan_tilt_fraction(pan, 540.0) == pytest.approx(
                pan / 540.0 + 0.5)


def _aimed_beam_stage(fixture_xyz, target_xyz, mounting):
    """Where a fixture ACTUALLY ends up pointing, in stage coordinates,
    after the solver aims it: run calculate_pan_tilt, then rebuild the
    beam the way the renderer does (R @ pan @ tilt @ +X) and convert
    back to stage. This is the end-to-end aiming contract - it closes
    the loop the visualizer draws."""
    yaw, pitch, roll = preset_angles(mounting)
    pan_deg, tilt_deg = calculate_pan_tilt(
        *fixture_xyz, *target_xyz, mounting, yaw, pitch, roll)

    p, t = math.radians(pan_deg), math.radians(tilt_deg)
    # tilt about Y by -t, then pan about Z, applied to local +X.
    local = np.array([math.cos(t) * math.cos(p),
                      math.cos(t) * math.sin(p),
                      math.sin(t)])
    scene = fixture_rotation_matrix(yaw, pitch, roll) @ local
    return np.array([scene[0], scene[2], scene[1]])   # scene -> stage


class TestAimingEndToEnd:
    """A hanging mover aimed at a stage point must actually look at it -
    not at its mirror image. Stage frame: +X right, +Y upstage, +Z up."""

    @pytest.mark.parametrize("target,description", [
        ((3.0, 0.0, 0.0), "stage right"),
        ((-3.0, 0.0, 0.0), "stage left"),
        ((0.0, -3.0, 0.0), "downstage / audience"),
        ((0.0, 3.0, 0.0), "upstage / back"),
        ((2.0, -2.0, 1.0), "off-axis, raised"),
    ], ids=lambda v: v if isinstance(v, str) else "")
    def test_hanging_mover_looks_at_its_target(self, target, description):
        fixture = (0.0, 0.0, 6.0)      # hung above centre stage
        beam = _aimed_beam_stage(fixture, target, 'hanging')
        want = np.array(target) - np.array(fixture)
        want = want / np.linalg.norm(want)
        np.testing.assert_allclose(beam, want, atol=1e-6)

    def test_the_beam_is_not_mirrored_in_x(self):
        # The user-visible symptom: aim stage-right, beam goes stage-left.
        beam = _aimed_beam_stage((0.0, 0.0, 6.0), (3.0, 0.0, 0.0), 'hanging')
        assert beam[0] > 0, "a target at +X must produce a beam toward +X"

    def test_the_beam_is_not_mirrored_in_depth(self):
        # Aim at the audience, the beam must not fly upstage.
        beam = _aimed_beam_stage((0.0, 0.0, 6.0), (0.0, -4.0, 0.0), 'hanging')
        assert beam[1] < 0, "a target toward the audience must aim -Y"

def test_no_home_beam_direction_helper():
    """beam_direction_stage (the pan/tilt-HOME beam direction) was removed
    in v1.5.6: it only ever served the 2026-07-12 beam-direction preset
    tests that broke every mover rig. Presets are body orientations,
    pinned by TestAimingEndToEnd; do not bring a home-beam helper back."""
    import utils.orientation as orientation
    assert not hasattr(orientation, "beam_direction_stage")


# -- the solved aim through the DMX encode and the wire's decode --------

def _local_beam_solver(pan_deg, tilt_deg):
    """The solver's local beam (the forward model calculate_pan_tilt
    inverts; the 3D view's MovementComponent + procedural yoke)."""
    p, t = math.radians(pan_deg), math.radians(tilt_deg)
    return np.array([math.cos(t) * math.cos(p),
                     math.cos(t) * math.sin(p), math.sin(t)])


def _local_beam_gdtf(pan_g, tilt_g, flipped):
    """The real yoke chain's beam for GDTF-chain angles, as
    gdtf_draw_plan.solver_to_gdtf_axes models it: flipped Rx(180)
    Rz(pan) Rx(tilt) -Z, unflipped Rz(pan) Rx(tilt) -Z."""
    p, t = math.radians(pan_g), math.radians(tilt_g)
    beam = np.array([-math.sin(t) * math.sin(p),
                     math.sin(t) * math.cos(p), -math.cos(t)])
    if flipped:
        beam = np.array([beam[0], -beam[1], -beam[2]])
    return beam


def _angle_deg(a, b):
    a = a / np.linalg.norm(a)
    b = b / np.linalg.norm(b)
    return math.degrees(math.acos(max(-1.0, min(1.0, float(a @ b)))))


from utils.yoke import solver_to_gdtf_axes  # noqa: E402


class TestAimingThroughTheWire:
    """TestAimingEndToEnd closes the loop on the solver's DEGREES. This
    closes it on the BYTES: a movement block aimed at a spot plays in
    DMXManager (show playback), the 3D view decodes the internal frame
    (MovementComponent, (coarse * 256 + fine) / 65535) and the node
    decodes the arbiter's wire frame for a converted yoke; both beams
    must land on the target within 0.01 degree on a mode with fine
    channels, and within half a coarse step without. Before the centre
    convention fix (2026-11-23) the aim was encoded with centre 127 and
    travel 0..254, so the decoded beam sat up to 4.2 degrees off on a
    540 degree pan (docs/yoke-export-parity-plan.md)."""

    RANGES = (540.0, 270.0)
    TARGETS = [(3.0, 0.0, 0.0), (-3.0, 1.0, 0.0), (0.0, -3.0, 0.0),
               (0.5, 3.0, 0.0), (2.0, -2.0, 1.0), (-1.3, -0.4, 0.0),
               (4.2, 2.7, 0.5)]

    def _rig(self, monkeypatch, fine, convert, flipped=True):
        import utils.yoke as yoke
        from config.models import (
            Configuration, Fixture, FixtureGroup, FixtureMode, Universe,
        )
        from utils.artnet.arbiter import OutputArbiter
        from utils.artnet.dmx_manager import DMXManager
        model = "AimFine" if fine else "AimCoarse"
        names = ["Dimmer", "Pan", "Tilt"] + (
            ["Pan Fine", "Tilt Fine"] if fine else [])
        presets = {"Dimmer": "IntensityMasterDimmer", "Pan": "PositionPan",
                   "Tilt": "PositionTilt", "Pan Fine": "PositionPanFine",
                   "Tilt Fine": "PositionTiltFine"}
        definition = {
            "manufacturer": "TestMfr", "model": model,
            "physical": {"pan_max": self.RANGES[0],
                         "tilt_max": self.RANGES[1]},
            "channels": [{"name": n, "preset": presets[n], "group": "",
                          "capabilities": []} for n in names],
            "modes": [{"name": "Standard",
                       "channels": [{"number": i, "name": n}
                                    for i, n in enumerate(names)]}]}
        monkeypatch.setitem(yoke._YOKE_CACHE, ("TestMfr", model, "Standard"),
                            (convert, flipped))
        yaw, pitch, roll = preset_angles("hanging")
        fixture = Fixture(
            universe=1, address=1, manufacturer="TestMfr", model=model,
            name="AIM", group="Movers", current_mode="Standard",
            available_modes=[FixtureMode(name="Standard",
                                         channels=len(names))],
            type="MH", x=0.4, y=-0.7, z=6.0, mounting="hanging",
            yaw=yaw, pitch=pitch, roll=roll,
            orientation_uses_group_default=False,
            z_uses_group_default=False)
        config = Configuration(
            fixtures=[fixture],
            groups={"Movers": FixtureGroup(name="Movers",
                                           fixtures=[fixture])},
            universes={1: Universe(id=1, name="U1", output={})})
        manager = DMXManager(config, {f"TestMfr_{model}": definition})
        arbiter = OutputArbiter(sender=None)
        return config, fixture, manager, arbiter, names

    @staticmethod
    def _play(config, fixture, manager, target):
        from config.models import LightBlock, MovementBlock, Spot
        config.spots = {"Mark": Spot(name="Mark", x=target[0],
                                     y=target[1], z=target[2])}
        block = MovementBlock(start_time=0.0, end_time=4.0,
                              effect_type="static", target_spot_name="Mark",
                              pan_amplitude=0.0, tilt_amplitude=0.0)
        env = LightBlock(start_time=0.0, end_time=4.0, effect_name="")
        env.movement_blocks.append(block)
        manager.clear_active_blocks()
        manager.schedule_lane("L", [fixture], [env], 1.0)
        manager.update_dmx(1.0)

    def _want(self, fixture, target):
        want = np.array(target) - np.array([fixture.x, fixture.y,
                                            fixture.z])
        return want / np.linalg.norm(want)

    def _to_stage(self, fixture, local):
        scene = fixture_rotation_matrix(fixture.yaw, fixture.pitch,
                                        fixture.roll) @ local
        return np.array([scene[0], scene[2], scene[1]])

    @pytest.mark.parametrize("fine,tolerance", [
        (True, 0.01),
        # Half a coarse step of the 540 degree pan, 1.05 degree.
        (False, 540.0 * 256 / 65535 / 2 + 1e-6),
    ], ids=["fine", "coarse_only"])
    def test_the_3d_view_draws_the_beam_on_the_target(self, monkeypatch,
                                                      fine, tolerance):
        from utils.fixture_capabilities import Movement, MovementType
        from visualizer.renderer.components import MovementComponent
        config, fixture, manager, _, names = self._rig(
            monkeypatch, fine, convert=False)
        component = MovementComponent(Movement(
            type=MovementType.YOKE, pan_max_deg=self.RANGES[0],
            tilt_max_deg=self.RANGES[1], pan_channel=names.index("Pan"),
            tilt_channel=names.index("Tilt"),
            pan_fine_channel=(names.index("Pan Fine") if fine else None),
            tilt_fine_channel=(names.index("Tilt Fine") if fine
                               else None)))
        for target in self.TARGETS:
            self._play(config, fixture, manager, target)
            component.update_dmx(bytes(manager.dmx_state[1]),
                                 fixture.address)
            beam = self._to_stage(fixture, _local_beam_solver(
                component.pan_deg, component.tilt_deg))
            pan_deg, tilt_deg = calculate_pan_tilt(
                fixture.x, fixture.y, fixture.z, *target, "hanging",
                fixture.yaw, fixture.pitch, fixture.roll, *self.RANGES)
            # Per axis within the tolerance; the beam within it overall.
            assert abs(component.pan_deg - pan_deg) <= tolerance
            assert abs(component.tilt_deg - tilt_deg) <= tolerance
            if fine:
                assert _angle_deg(beam, self._want(fixture, target)) \
                    <= tolerance, target

    def test_the_node_lands_the_beam_on_the_target(self, monkeypatch):
        """A converted yoke (a hanging-authored chain on a hung head):
        the arbiter's wire frame, decoded at 16 bits, is the solved aim
        on the real yoke's axes, and so the same beam."""
        flipped = True
        config, fixture, manager, arbiter, names = self._rig(
            monkeypatch, True, convert=True, flipped=flipped)
        fmap = manager.fixture_maps[fixture.name]
        for target in self.TARGETS:
            self._play(config, fixture, manager, target)
            wire = arbiter._hardware_frame(
                {u: bytearray(b) for u, b in manager.dmx_state.items()},
                manager.fixture_maps, dict(manager.pan_references))[1]

            def read(name):
                return wire[fmap.get_absolute_address(names.index(name))[1]]

            pan_g = ((read("Pan") * 256 + read("Pan Fine")) / 65535.0
                     - 0.5) * self.RANGES[0]
            tilt_g = ((read("Tilt") * 256 + read("Tilt Fine")) / 65535.0
                      - 0.5) * self.RANGES[1]
            pan_deg, tilt_deg = calculate_pan_tilt(
                fixture.x, fixture.y, fixture.z, *target, "hanging",
                fixture.yaw, fixture.pitch, fixture.roll, *self.RANGES)
            # The solved angles on the real yoke's axes (the arbiter's
            # and the 3D view's own conversion, pinned on the bench).
            want_pan, want_tilt = solver_to_gdtf_axes(pan_deg, tilt_deg,
                                                      flipped)
            assert abs(tilt_g - want_tilt) <= 0.01, target
            # The pan alias may sit a turn away (Stage 3): same beam.
            pan_off = (pan_g - want_pan + 180.0) % 360.0 - 180.0
            assert abs(pan_off) <= 0.01, target
            assert _angle_deg(_local_beam_gdtf(pan_g, tilt_g, flipped),
                              _local_beam_gdtf(want_pan, want_tilt,
                                               flipped)) <= 0.01, target

    @pytest.mark.parametrize("fine", [True, False],
                             ids=["fine", "coarse_only"])
    def test_the_export_aims_like_the_node(self, monkeypatch, fine):
        """The .qxw export's solver aim (export_solver_aim_dmx) and the
        conversion give the same wire bytes as native for the target,
        with and without fine channels."""
        from utils.yoke import convert_solver_dmx, export_solver_aim_dmx
        config, fixture, manager, arbiter, names = self._rig(
            monkeypatch, fine, convert=True)
        fmap = manager.fixture_maps[fixture.name]
        channels = (("Pan", "Pan Fine", "Tilt", "Tilt Fine") if fine
                    else ("Pan", "Tilt"))
        for target in self.TARGETS:
            self._play(config, fixture, manager, target)
            wire = arbiter._hardware_frame(
                {u: bytearray(b) for u, b in manager.dmx_state.items()},
                manager.fixture_maps, dict(manager.pan_references))[1]
            native = tuple(
                wire[fmap.get_absolute_address(names.index(n))[1]]
                for n in channels)
            pan_v, tilt_v = export_solver_aim_dmx(
                fixture, fixture.z, target, "hanging", fixture.yaw,
                fixture.pitch, fixture.roll, ranges=self.RANGES,
                fine_channels=(fine, fine))
            exported = convert_solver_dmx(
                fixture, pan_v, tilt_v, self.RANGES, (fine, fine),
                pan_reference=manager.pan_references.get(fixture.name))
            assert tuple(v for v in exported if v is not None) == native, \
                target

    def test_a_coarse_only_node_gets_the_nearest_byte(self, monkeypatch):
        """A converted yoke without fine channels: the node's bytes are
        the ones the decode puts nearest the converted aim, within half
        a coarse step of the frame's solver bytes on the real yoke's
        axes (utils/yoke.wire_pan_tilt). Before the review fix of
        2026-11-23 the re-encode truncated, up to a whole step low."""
        import random
        flipped = True
        config, fixture, manager, arbiter, names = self._rig(
            monkeypatch, False, convert=True, flipped=flipped)
        fmap = manager.fixture_maps[fixture.name]
        half = [r * 256 / 65535 / 2 + 1e-9 for r in self.RANGES]
        rnd = random.Random(11)
        targets = self.TARGETS + [
            (rnd.uniform(-6, 6), rnd.uniform(-4, 4), rnd.uniform(0, 2))
            for _ in range(60)]
        for target in targets:
            self._play(config, fixture, manager, target)
            frame = manager.dmx_state[1]
            wire = arbiter._hardware_frame(
                {u: bytearray(b) for u, b in manager.dmx_state.items()},
                manager.fixture_maps, dict(manager.pan_references))[1]

            def addr(name):
                return fmap.get_absolute_address(names.index(name))[1]

            pan_s = (frame[addr("Pan")] * 256 / 65535.0 - 0.5) \
                * self.RANGES[0]
            tilt_s = (frame[addr("Tilt")] * 256 / 65535.0 - 0.5) \
                * self.RANGES[1]
            want_pan, want_tilt = solver_to_gdtf_axes(pan_s, tilt_s,
                                                      flipped)
            if abs(want_tilt) > self.RANGES[1] / 2 - half[1]:
                continue
            pan_g = (wire[addr("Pan")] * 256 / 65535.0 - 0.5) \
                * self.RANGES[0]
            tilt_g = (wire[addr("Tilt")] * 256 / 65535.0 - 0.5) \
                * self.RANGES[1]
            pan_off = (pan_g - want_pan + 180.0) % 360.0 - 180.0
            assert abs(pan_off) <= half[0], target
            assert abs(tilt_g - want_tilt) <= half[1], target
