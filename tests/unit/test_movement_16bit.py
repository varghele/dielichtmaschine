# tests/unit/test_movement_16bit.py
"""Native movement output at 16 bits (docs/yoke-export-parity-plan.md,
Stage 4).

DMXManager._write_movement writes the solver value (a float in 8-bit
DMX units) through utils/yoke.solver_dmx16: the coarse byte int(v), as
before, and the fraction on the fine channel where the mode has one.
Before Stage 4 the fine channel kept whatever the frame held there (the
safe idle 127 in show playback, unclaimed in the Live engine), so the
wire threw the solver's sub-step precision away.
"""

import copy

import pytest

from config.models import (
    Configuration, Fixture, FixtureGroup, FixtureGroupCapabilities,
    FixtureMode, LightBlock, MovementBlock, Universe,
)
from utils.artnet.dmx_manager import DMXManager, SAFE_IDLE_PAN_TILT
from utils.yoke import solver_dmx16

# mock_fixture_def (tests/conftest.py): Pan 5, Tilt 6, Pan Fine 7,
# Tilt Fine 8.
PAN, TILT, PAN_FINE, TILT_FINE = 5, 6, 7, 8


def _fixture():
    return Fixture(
        universe=0, address=1, manufacturer="TestMfr", model="TestModel",
        name="MH1", group="Movers", current_mode="Standard",
        available_modes=[FixtureMode(name="Standard", channels=10)],
        type="MH", x=0.0, y=0.0, z=4.0)


def _manager(definition, emit_safe_idle=True):
    fixture = _fixture()
    group = FixtureGroup(
        name="Movers", fixtures=[fixture],
        capabilities=FixtureGroupCapabilities(has_movement=True))
    config = Configuration(
        fixtures=[fixture], groups={"Movers": group},
        universes={0: Universe(id=0, name="U0", output={})})
    manager = DMXManager(config, {"TestMfr_TestModel": definition},
                         emit_safe_idle=emit_safe_idle)
    return manager, fixture


def _coarse_only(definition):
    definition = copy.deepcopy(definition)
    definition["modes"][0]["channels"] = [
        ch for ch in definition["modes"][0]["channels"]
        if "Fine" not in ch["name"]]
    return definition


def _play(manager, fixture, block, time_s):
    env = LightBlock(start_time=block.start_time, end_time=block.end_time,
                     effect_name="")
    env.movement_blocks.append(block)
    manager.clear_active_blocks()
    manager.schedule_lane("L", [fixture], [env], time_s)
    manager.update_dmx(time_s)
    return manager.dmx_state[0], manager.dmx_touched[0]


def _static(pan, tilt):
    return MovementBlock(start_time=0.0, end_time=4.0, effect_type="static",
                         pan=pan, tilt=tilt, pan_amplitude=0.0,
                         tilt_amplitude=0.0)


class TestSolverDmx16:
    @pytest.mark.parametrize("value", [0.0, 0.4, 1.0, 63.999, 127.0, 127.5,
                                       200.25, 254.9, 255.0])
    def test_coarse_is_the_truncated_byte(self, value):
        coarse, fine = solver_dmx16(value)
        assert coarse == int(value)
        assert fine == int((value - int(value)) * 256)

    def test_clamps(self):
        assert solver_dmx16(-3.5) == (0, 0)
        assert solver_dmx16(255.7) == (255, 0)
        assert solver_dmx16(400.0) == (255, 0)

    def test_monotonic_below_one_step(self):
        values = [solver_dmx16(100.0 + i / 64.0) for i in range(64)]
        sixteen = [c << 8 | f for c, f in values]
        assert sixteen == sorted(sixteen)
        assert len(set(sixteen)) == 64


class TestNativeFineBytes:
    @pytest.mark.parametrize("emit_safe_idle", [True, False],
                             ids=["show_playback", "live_engine"])
    def test_a_fractional_aim_writes_its_fine_bytes(self, mock_fixture_def,
                                                    emit_safe_idle):
        manager, fixture = _manager(mock_fixture_def, emit_safe_idle)
        values, touched = _play(manager, fixture, _static(150.75, 40.25),
                                1.0)
        assert (values[PAN], values[PAN_FINE]) == (150, 192)
        assert (values[TILT], values[TILT_FINE]) == (40, 64)
        assert touched[PAN_FINE] and touched[TILT_FINE]

    def test_a_whole_byte_aim_writes_fine_zero(self, mock_fixture_def):
        """The movement owns the fine bytes: a whole solver byte is
        fine 0, not the safe idle 127 left underneath."""
        manager, fixture = _manager(mock_fixture_def)
        values, _ = _play(manager, fixture, _static(127.0, 127.0), 1.0)
        assert (values[PAN], values[PAN_FINE]) == (127, 0)
        assert (values[TILT], values[TILT_FINE]) == (127, 0)

    def test_an_idle_mover_keeps_the_safe_idle_bytes(self, mock_fixture_def):
        manager, _ = _manager(mock_fixture_def)
        manager.update_dmx(1.0)
        values = manager.dmx_state[0]
        assert [values[ch] for ch in (PAN, PAN_FINE, TILT, TILT_FINE)] \
            == [SAFE_IDLE_PAN_TILT] * 4

    def test_a_figure_moves_the_fine_bytes(self, mock_fixture_def):
        manager, fixture = _manager(mock_fixture_def)
        block = MovementBlock(start_time=0.0, end_time=8.0,
                              effect_type="circle", pan=120.0, tilt=110.0,
                              pan_amplitude=40.0, tilt_amplitude=30.0)
        fines = set()
        for i in range(40):
            values, _ = _play(manager, fixture, block, i * 0.2)
            fines.add(values[PAN_FINE])
        assert len(fines) > 10

    def test_coarse_only_mode_is_unchanged(self, mock_fixture_def):
        """No fine channel: the coarse bytes are int(v) as before and
        nothing else is written."""
        manager, fixture = _manager(_coarse_only(mock_fixture_def),
                                    emit_safe_idle=False)
        values, touched = _play(manager, fixture, _static(150.75, 40.25),
                                1.0)
        assert (values[PAN], values[TILT]) == (150, 40)
        assert sum(touched) == 2

    def test_the_speed_limit_runs_on_the_float(self, mock_fixture_def):
        """The limiter steps the float; the written bytes are its
        16-bit split, so a limited approach moves in sub-step
        increments on the fine channel."""
        manager, fixture = _manager(mock_fixture_def)
        manager.set_max_pan_tilt_speed(10.0)
        fmap = manager.fixture_maps[fixture.name]
        pan_step = (10.0 / fmap.pan_range) * 255.0 / 30.0
        tilt_step = (10.0 / fmap.tilt_range) * 255.0 / 30.0
        manager._write_movement(fmap, 100.0, 100.0)
        manager._limit_movement_speed(0.0)
        for frame in range(1, 6):
            manager._write_movement(fmap, 200.0, 50.0)
            manager._limit_movement_speed(frame / 30.0)
            values = manager.dmx_state[0]
            assert values[PAN] + values[PAN_FINE] / 256.0 == \
                pytest.approx(100.0 + frame * pan_step, abs=1.5 / 256.0)
            assert values[TILT] + values[TILT_FINE] / 256.0 == \
                pytest.approx(100.0 - frame * tilt_step, abs=1.5 / 256.0)
