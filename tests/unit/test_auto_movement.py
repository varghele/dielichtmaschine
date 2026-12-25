"""Auto mode plays a movement shape to its end, over the bar lines.

The heads are followed where their beams meet the stage plane, in the frames
the output makes, with both light calculations (LM_LIGHT_ENGINE)."""

import math

import numpy as np
import pytest

from auto import engine as auto_engine
from auto.engine import AutoShowEngine
from autogen.spatial import compute_stage_planes
from audio.realtime_spectral import LiveFeatureFrame
from config.models import Configuration, FixtureGroup, primary_group
from effects.movement_effects import MOVEMENT_REGISTRY
from effects.types import MovementContext
from scripts.frame_referee import Today as Classic
from scripts.frame_referee_table import Program as Table
from utils.orientation import fixture_rotation_matrix

RIG = "demos/shows/club_band.lms"
FPS = 44
BAR = 2.0                       # seconds, at 120 BPM
MOVERS = "Movers"
QUIET, LOW, MIDDLE, LOUD = 0.1, 0.3, 0.5, 0.9


class Heads:
    """Auto mode on a real rig: ``run`` returns where the beams of the movers
    meet the target plane, (frames, heads, x and z) in metres from its
    middle."""

    def __init__(self, output, energy, plane="Front", config=None):
        self.config = config or Configuration.load(RIG)
        self.out = output(self.config, next(iter(self.config.songs)))
        self.now, self.frames = 1000.0, []
        self.planes = {p.name: p for p in compute_stage_planes(self.config)}
        self.out.now = self.now
        self.out._auto = None
        self.engine = None
        self._start(energy, plane)

    def _start(self, energy, plane):
        self.out.auto(energy)
        self.engine = self.out._auto._engine
        self.out._auto.dmx_manager.set_stage_planes(self.planes)
        self.out.auto(None)
        self.hear(energy)
        self.aim(plane)
        self.out.auto(energy)

    def aim(self, name):
        self.engine.set_target_plane(self.planes[name])
        self.plane = self.planes[name]

    def hear(self, energy):
        """Nothing but music of this energy, at full sensitivity."""
        self.engine.set_energy_sensitivity(1.0)
        with self.engine._lock:
            self.engine._window.clear()
        for number in range(200):
            self.engine.on_feature_frame(LiveFeatureFrame(
                number / 86, flux=0.5, transient=0.5, richness=0.5, vocal=0.3,
                centroid=0.4, rms=energy, contrast=0.5, centroid_hz=2000.0))

    def close(self):
        self.out.close()

    def frame(self):
        self.now += 1 / FPS
        self.out.now = self.now
        self.wire, shown = self.out.frame(None, self.now)
        self.frames.append((self.wire, shown))
        return shown

    def run(self, seconds):
        return np.array([self.points(self.frame())
                         for _ in range(round(seconds * FPS))])

    def angles(self, shown):
        """{name: (pan, tilt)} of the movers, degrees of the solver."""
        maps = self.out._auto.dmx_manager.fixture_maps
        found = {}
        for lamp in self.config.groups[MOVERS].fixtures:
            m = maps[lamp.name]
            values = shown[self.out.rig.arbiter._wire_universe(m.universe)]

            def axis(coarse, fine, full):
                at = [m.get_absolute_address(c[0])[1] for c in (coarse, fine)]
                return ((values[at[0]] * 256 + values[at[1]]) / 65535 - .5) \
                    * full
            found[lamp.name] = (
                axis(m.pan_channels, m.pan_fine_channels, m.pan_range),
                axis(m.tilt_channels, m.tilt_fine_channels, m.tilt_range))
        return found

    def points(self, shown):
        found = []
        for lamp in self.config.groups[MOVERS].fixtures:
            pan, tilt = map(math.radians, self.angles(shown)[lamp.name])
            group = primary_group(self.config, lamp)
            _, *turned = lamp.get_effective_orientation(group)
            way = fixture_rotation_matrix(*turned) @ np.array([
                math.cos(tilt) * math.cos(pan),
                math.cos(tilt) * math.sin(pan), math.sin(tilt)])
            x, z, y = way               # scene -> stage
            depth = self.plane.point[1] - lamp.y
            far = depth / y if y * depth > 0 else math.nan
            found.append((lamp.x + far * x - self.plane.point[0],
                          lamp.get_effective_z(group) + far * z
                          - self.plane.point[2]))
        return found


@pytest.fixture(params=[Classic, Table], ids=["classic", "table"])
def heads(request):
    made = []

    def make(energy, **more):
        made.append(Heads(request.param, energy, **more))
        return made[-1]
    yield make
    for one in made:
        one.close()


def steps(points):
    """The longest way between two frames, metres."""
    return np.linalg.norm(np.diff(points, axis=0), axis=2).max()


def fastest(amplitude):
    """The longest way in a frame that a shape makes at speed 1 (figure 8:
    1.8 amplitudes a second), with room for a change of its size."""
    return 3.0 * amplitude / 20.0 / FPS


def amplitude(energy):
    return 25.0 + 55.0 * energy


@pytest.mark.parametrize("name", sorted(auto_engine._SHAPE_START))
def test_the_start_of_a_shape_is_where_it_ends_and_where_it_is_said(name):
    start, place = auto_engine._SHAPE_START[name]

    def at(turns, index):
        found = MOVEMENT_REGISTRY[name](MovementContext(
            t=2 * math.pi * turns, progress=turns, total_cycles=1.0,
            center_pan=0.0, center_tilt=0.0, pan_amplitude=1.0,
            tilt_amplitude=1.0, fixture_index=index, total_fixtures=3,
            phase_offset_enabled=False, phase_offset_degrees=0.0,
            lissajous_ratio="1:2"))
        return found.pan, found.tilt
    expected = {"edge": (1.0, 0.0), "centre": (0.0, 0.0),
                "corner": (0.866, 0.5)}[place]
    for index in range(3):
        assert at(start, index) == pytest.approx(expected, abs=1e-6)
        assert at(start + 1.0, index) == pytest.approx(expected, abs=1e-6)


def test_every_shape_of_the_pools_has_a_start():
    used = {*auto_engine._HIGH_ENERGY_SHAPES, *auto_engine._LOW_ENERGY_SHAPES,
            *auto_engine._MEDIUM_ENERGY_SHAPES, *auto_engine._VERY_LOW_SHAPES}
    assert used == set(auto_engine._SHAPE_START)


def test_quiet_music_sweeps_from_side_to_side(heads):
    """The sweep takes 8 bars, there and back."""
    rig = heads(QUIET)
    points = rig.run(8 * BAR)
    reach = amplitude(QUIET) / 20.0
    assert points[:, :, 0].min() == pytest.approx(-reach, abs=0.02)
    assert points[:, :, 0].max() == pytest.approx(reach, abs=0.02)
    # And again, over every bar line.
    points = np.concatenate([points, rig.run(9 * BAR)])
    assert steps(points) < fastest(amplitude(QUIET)) / 2


@pytest.mark.parametrize("energy", [QUIET, LOUD])
def test_no_head_jumps_at_a_bar_line(heads, energy):
    points = heads(energy).run(17 * BAR)
    assert steps(points) < fastest(amplitude(energy))


@pytest.mark.parametrize("energy", [LOW, MIDDLE, LOUD])
def test_all_shapes_are_played_whole_and_without_a_jump(heads, energy):
    rig = heads(energy)
    pool = {LOW: auto_engine._LOW_ENERGY_SHAPES,
            MIDDLE: auto_engine._MEDIUM_ENERGY_SHAPES,
            LOUD: auto_engine._HIGH_ENERGY_SHAPES}[energy]
    parts = []                      # one for each shape that was drawn
    for _ in range(round((len(pool) + 1) * (8 if energy == LOW else 4)
                         * BAR * FPS)):
        point = rig.run(1 / FPS)[0]
        if not parts or parts[-1][0] is not rig.engine._shape:
            parts.append((rig.engine._shape, []))
        parts[-1][1].append(point)
    reach = amplitude(energy) / 20.0
    assert {shape.name for shape, _ in parts} == set(pool)
    for shape, points in parts[:len(pool)]:
        (left, low), (right, high) = (
            f(points, axis=(0, 1)) for f in (np.min, np.max))
        # The corners of the triangle are nearer.
        side = 0.866 if shape.name == "triangle" else 1.0
        assert (left, right) == pytest.approx(
            (-side * reach, side * reach), abs=0.05), shape
        up, down = {"linear_sweep": (0.0, 0.0), "fan": (0.3, 0.3),
                    "triangle": (0.5, 1.0)}.get(shape.name, (1.0, 1.0))
        assert (low, high) == pytest.approx(
            (-down * reach, up * reach), abs=0.05), shape
    assert steps(np.concatenate([p for _, p in parts])) \
        < fastest(amplitude(energy))


def test_a_shape_lasts_as_many_bars_as_it_needs(heads):
    for energy, bars in ((LOW, 8), (LOUD, 4)):
        rig = heads(energy)
        number, changes = rig.engine._movement_cycle_index, []
        for frame in range(round(17 * BAR * FPS)):
            rig.frame()
            if rig.engine._movement_cycle_index != number:
                number = rig.engine._movement_cycle_index
                changes.append(frame / FPS / BAR)
        assert np.diff([0.0, *changes]) == pytest.approx(bars, abs=0.05)


def test_louder_music_makes_the_running_shape_larger(heads):
    """Its size follows within a bar or two, shape and speed after its end."""
    rig = heads(QUIET)
    points = [rig.run(1.5 * BAR)]
    shape = rig.engine._shape
    rig.hear(LOUD)
    points.append(rig.run(2 * BAR))
    assert rig.engine._shape is shape
    assert rig.engine._amplitude.at(rig.now) == pytest.approx(amplitude(LOUD))
    points.append(rig.run(5 * BAR))
    assert rig.engine._shape is not shape and rig.engine._shape.speed == "1"
    assert steps(np.concatenate(points)) < fastest(amplitude(LOUD))


def test_another_tempo_goes_on_from_the_same_place(heads):
    """TAP, and the detected tempo that changes all the time."""
    rig = heads(QUIET)
    points = [rig.run(3.3 * BAR)]
    before = rig.engine._shape.turns_at(rig.now, 120.0)
    rig.engine.set_bpm(171.0)
    points.append(rig.run(1 / FPS))
    after = rig.engine._shape.turns_at(rig.now, 171.0)
    assert after - before == pytest.approx(0.0, abs=0.003)
    points.append(rig.run(3.0))
    for number in range(120):
        rig.engine.set_bpm(90.0 + 30 * math.sin(number / 9))
        points.append(rig.run(1 / FPS))
    assert steps(np.concatenate(points)) < fastest(amplitude(QUIET))


def test_the_shape_keeps_the_tempo_of_the_music(heads):
    """8 bars at 60 BPM are 32 seconds, not 16."""
    rig = heads(QUIET)
    rig.engine.set_bpm(60.0)
    number = rig.engine._movement_cycle_index
    points = rig.run(31.5)
    assert rig.engine._movement_cycle_index == number
    assert points[:, :, 0].min() == pytest.approx(
        -amplitude(QUIET) / 20, abs=0.02)
    rig.run(1.0)
    assert rig.engine._movement_cycle_index == number + 1


def test_a_fill_does_not_touch_the_movement(heads):
    rig, other = heads(MIDDLE), heads(MIDDLE)
    points, without = [], []
    for part in range(6):
        points.append(rig.run(0.8 * BAR))
        without.append(other.run(0.8 * BAR))
        rig.engine.force_fill()
    np.testing.assert_allclose(np.concatenate(points),
                               np.concatenate(without), atol=1e-6)


def test_a_new_plane_counts_from_the_next_bar(heads):
    rig = heads(LOW)
    rig.run(2.5 * BAR)
    turns = rig.engine._shape.turns_at(rig.now, 120.0)
    rig.engine.set_target_plane(rig.planes["Back"])
    assert np.isfinite(rig.run(0.4 * BAR)).all()        # still on Front
    rig.aim("Back")
    rig.run(0.2 * BAR)
    points = rig.run(BAR)
    assert np.isfinite(points).all()
    # The shape goes on where it was.
    assert rig.engine._shape.turns_at(rig.now, 120.0) == pytest.approx(
        turns + 1.6 / 8, abs=0.01)
    # No plane: around the middle of the travel.
    rig.engine.set_target_plane(None)
    rig.run(1.1 * BAR)
    for pan, tilt in rig.angles(rig.frame()).values():
        assert abs(pan) < 120 and abs(tilt) < 60


def test_a_locked_group_changes_with_the_next_cycle(heads):
    rig = heads(LOW)
    rig.run(1.5 * BAR)
    rig.engine.set_group_constraints(MOVERS, {"static"})
    points = rig.run(3 * BAR)
    assert rig.engine.per_group_rudiments[MOVERS][0] == "static"
    assert steps(points) < fastest(amplitude(LOW))


def test_a_muted_group_moves_on(heads):
    """Its light is not looked at: a muted group that only plays accents has
    no dimmer block, which riff it gets depends on the hash seed."""
    rig = heads(LOW)
    first = rig.run(1.5 * BAR)
    rig.engine.set_group_submaster(MOVERS, 0.0)
    points = np.concatenate([first, rig.run(2 * BAR)])
    assert steps(points) < fastest(amplitude(LOW))


def test_a_changed_group_is_followed_at_once(heads):
    """A lamp that joins the movers moves with them, one that leaves stops."""
    rig = heads(LOW)
    rig.run(1.2 * BAR)
    movers = rig.config.groups[MOVERS]
    left = movers.fixtures[-1]
    rig.config.groups["Others"] = FixtureGroup("Others", [left])
    movers.fixtures = movers.fixtures[:-1]
    left.groups = ["Others"]
    rig.engine.refresh_from_config(rig.config)
    rig.frame()
    blocks = rig.out._auto.dmx_manager.active_blocks
    assert blocks["movement_Movers"]["movement"][0] == movers.fixtures
    assert blocks["movement_Others"]["movement"][0] == [left]
    movers.fixtures.append(left)
    del rig.config.groups["Others"]
    left.groups = [MOVERS]
    rig.engine.refresh_from_config(rig.config)
    rig.frame()
    assert blocks["movement_Movers"]["movement"][0] == movers.fixtures
    assert "movement" not in blocks["movement_Others"]


def test_stop_lets_the_heads_go_and_start_begins_anew(heads):
    rig = heads(QUIET)
    rig.run(3 * BAR)
    rig.out.auto(None)
    blocks = rig.out._auto.dmx_manager.active_blocks
    assert not any(blocks.values())
    rig.now += 5.0
    rig.out.now = rig.now
    rig.out.auto(QUIET)
    assert rig.engine._shape.turns_at(rig.now, 120.0) == 0.0
    points = rig.run(8 * BAR)
    assert points[:, :, 0].min() == pytest.approx(
        -amplitude(QUIET) / 20, abs=0.02)


@pytest.mark.parametrize("energy", [QUIET, LOW, MIDDLE, LOUD])
def test_both_light_calculations_agree(energy):
    """Everything above in one go, byte for byte within a rounding step."""
    rigs = [Heads(output, energy) for output in (Classic, Table)]
    try:
        for bar in range(26):
            for rig in rigs:
                if bar == 5:
                    rig.engine.set_bpm(133.0)
                elif bar == 9:
                    rig.engine.force_fill()
                elif bar == 11:
                    rig.engine.set_target_plane(rig.planes["Back"])
                elif bar == 14:
                    rig.hear(0.6)
                elif bar == 18:
                    rig.engine.set_target_plane(None)
                for _ in range(round(BAR * FPS)):
                    rig.frame()
        coarse_and_fine = rigs[0].out.fine_pairs()
        for number, (one, other) in enumerate(zip(*(r.frames for r in rigs))):
            for a, b in zip(one, other):
                assert a.keys() == b.keys()
                for universe in a:
                    va, vb = (np.frombuffer(v[universe], np.uint8).astype(int)
                              for v in (a, b))
                    for wire, coarse, fine in coarse_and_fine:
                        if wire == universe:
                            both = [v[coarse] * 256 + v[fine]
                                    for v in (va, vb)]
                            assert abs(both[0] - both[1]) <= 1, number
                            va[[coarse, fine]] = vb[[coarse, fine]]
                    np.testing.assert_array_equal(va, vb, f"frame {number}")
    finally:
        for rig in rigs:
            rig.close()
