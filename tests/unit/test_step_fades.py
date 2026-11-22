# tests/unit/test_step_fades.py
"""The lossless linear collapse of sampled QLC+ steps (v1.7 stage 3,
docs/timeline-ramps-plan.md D6, D11; utils/to_xml/step_fades.py).

Pure step lists here; the lane-level proof against native playback is
tests/unit/test_export_live_parity.py (TestRampParity,
TestCrossfadeParity)."""

import math
import xml.etree.ElementTree as ET

import pytest

from utils.to_xml.step_compaction import compact_step_values
from utils.to_xml.step_fades import (
    collapse_linear_runs, parse_step_values, playback_values_at,
)
from utils.to_xml.unified_sequence import merge_identical_steps


def _step(level, hold=100, fade=0, extra=None):
    """One fixture (id 1): channel 0 at ``level``, plus ``extra``."""
    pairs = [(0, level)] + sorted((extra or {}).items())
    chunk = "1:" + ",".join(f"{ch},{v}" for ch, v in pairs)
    compacted, count = compact_step_values([chunk])
    step = ET.Element("Step")
    step.set("Number", "0")
    step.set("FadeIn", str(fade))
    step.set("Hold", str(hold))
    step.set("FadeOut", "0")
    step.set("Values", str(count))
    step.text = ":".join(compacted)
    return step


def _sampled(levels, spacing=100, extra=None):
    steps = [_step(v, spacing, extra=extra) for v in levels]
    times = [i * spacing for i in range(len(levels))]
    return steps, times


def _levels(steps):
    return [parse_step_values(s.text).get((1, 0), 0) for s in steps]


def _shape(steps):
    return [(int(s.get("FadeIn")), int(s.get("Hold"))) for s in steps]


class TestAffineRunsCollapse:
    def test_ramp_after_a_flat_step_becomes_one_fade(self):
        # flat 50 until 100 ms, then 50 -> 150 linearly over 100..1100
        levels = [50] + [50 + 10 * k for k in range(11)]
        steps, times = _sampled(levels)
        out = collapse_linear_runs(steps, times, cut_points_ms=[100, 1100],
                                   regions_ms=[(100, 1100)])
        assert _shape(out) == [(0, 100), (1000, 0), (0, 100)]
        merged = merge_identical_steps(out)
        assert _shape(merged) == [(0, 100), (1000, 100)]
        assert _levels(merged) == [50, 150]

    def test_collinear_pieces_merge_into_one_fade(self):
        levels = [0] + [10 * k for k in range(21)]
        steps, times = _sampled(levels)
        out = collapse_linear_runs(steps, times,
                                   cut_points_ms=[100, 1100, 2100],
                                   regions_ms=[(100, 2100)])
        assert [f for f, _ in _shape(out) if f] == [2000]

    def test_a_kink_gives_two_fades(self):
        up = [10 * k for k in range(11)]
        down = [100 - 5 * k for k in range(1, 11)]
        steps, times = _sampled([0] + up + down)
        out = collapse_linear_runs(steps, times,
                                   cut_points_ms=[100, 1100, 2100],
                                   regions_ms=[(100, 1100), (1100, 2100)])
        assert [f for f, _ in _shape(out) if f] == [1000, 1000]
        assert _levels(merge_identical_steps(out)) == [0, 100, 50]

    def test_rounded_samples_within_one_value_still_collapse(self):
        levels = [0] + [round(200 * k / 13 + 0.4) for k in range(14)]
        steps, times = _sampled(levels)
        out = collapse_linear_runs(steps, times, cut_points_ms=[100, 1400],
                                   regions_ms=[(100, 1400)])
        assert [f for f, _ in _shape(out) if f] == [1300]


class TestNeverSmeared:
    def test_strobe_never_collapses(self):
        levels = [0] + [255 if k % 2 else 0 for k in range(12)]
        steps, times = _sampled(levels)
        out = collapse_linear_runs(steps, times, cut_points_ms=[100, 1200],
                                   regions_ms=[(100, 1200)])
        assert _shape(out) == _shape(steps)

    def test_pulse_never_collapses(self):
        levels = [0] + [round(127.5 + 127.5 * math.sin(k * math.pi / 8))
                        for k in range(16)]
        steps, times = _sampled(levels)
        out = collapse_linear_runs(steps, times, cut_points_ms=[100, 1600],
                                   regions_ms=[(100, 1600)])
        assert _shape(out) == _shape(steps)

    def test_a_ramped_pulse_keeps_every_sample(self):
        """Only WHOLE pieces collapse: the near-straight stretch of a
        sine under a ramp is not enough."""
        levels = [0] + [round((k / 15) * (127.5 + 127.5 * math.sin(
            k * math.pi / 8))) for k in range(16)]
        steps, times = _sampled(levels)
        out = collapse_linear_runs(steps, times, cut_points_ms=[100, 1600],
                                   regions_ms=[(100, 1600)])
        assert _shape(out) == _shape(steps)

    def test_nothing_outside_a_ramp_region(self):
        levels = [0] + [10 * k for k in range(11)]
        steps, times = _sampled(levels)
        out = collapse_linear_runs(steps, times, cut_points_ms=[100, 1100],
                                   regions_ms=[(2000, 3000)])
        assert _shape(out) == _shape(steps)

    def test_a_jump_at_the_run_start_is_not_a_fade(self):
        """The fade starts from the output before the run; a sample
        that jumps away from it there breaks the line."""
        levels = [200] + [10 * k for k in range(11)]
        steps, times = _sampled(levels)
        out = collapse_linear_runs(steps, times, cut_points_ms=[100, 1100],
                                   regions_ms=[(100, 1100)])
        assert _shape(out) == _shape(steps)

    def test_two_samples_are_no_evidence(self):
        steps, times = _sampled([0, 0, 100])
        out = collapse_linear_runs(steps, times, cut_points_ms=[100, 200],
                                   regions_ms=[(100, 200)])
        assert _shape(out) == _shape(steps)

    def test_one_moving_channel_off_the_line_blocks_the_run(self):
        steps, times = _sampled([0] + [10 * k for k in range(11)])
        steps[5] = _step(40, extra={3: 90})     # a pan flick mid-ramp
        out = collapse_linear_runs(steps, times, cut_points_ms=[100, 1100],
                                   regions_ms=[(100, 1100)])
        assert _shape(out) == _shape(steps)


class TestSequenceStart:
    def test_fade_from_dark_survives_zero_skip(self):
        levels = [10 * k for k in range(11)]
        steps, times = _sampled(levels)
        assert steps[0].text == ""              # the zero was dropped
        out = collapse_linear_runs(steps, times, cut_points_ms=[0, 1000],
                                   regions_ms=[(0, 1000)],
                                   allow_dark_start=True)
        merged = merge_identical_steps(out)
        assert _shape(merged) == [(1000, 100)]
        assert playback_values_at(merged, 0, 500)[(1, 0)] == \
            pytest.approx(50.0)

    def test_first_step_needs_the_dark_start_permission(self):
        steps, times = _sampled([10 * k for k in range(11)])
        out = collapse_linear_runs(steps, times, cut_points_ms=[0, 1000],
                                   regions_ms=[(0, 1000)])
        assert _shape(out) == _shape(steps)

    def test_a_lit_first_step_is_no_dark_start(self):
        steps, times = _sampled([10 * k for k in range(11)],
                                extra={5: 255})
        out = collapse_linear_runs(steps, times, cut_points_ms=[0, 1000],
                                   regions_ms=[(0, 1000)],
                                   allow_dark_start=True)
        assert _shape(out) == _shape(steps)


class TestPlaybackModel:
    def test_fade_then_hold(self):
        steps = [_step(100, hold=500), _step(200, hold=300, fade=1000)]
        assert playback_values_at(steps, 0, 250)[(1, 0)] == 100
        assert playback_values_at(steps, 0, 1000)[(1, 0)] == \
            pytest.approx(150.0)
        assert playback_values_at(steps, 0, 1600)[(1, 0)] == 200
        # after the sequence: the last values stay
        assert playback_values_at(steps, 0, 5000)[(1, 0)] == 200

    def test_absent_channel_is_zero(self):
        steps = [_step(0, hold=100), _step(200, hold=0, fade=200)]
        assert playback_values_at(steps, 0, 200)[(1, 0)] == \
            pytest.approx(100.0)


class TestMergeKeepsFadeTimes:
    def test_fade_in_kept_and_durations_add(self):
        steps = [_step(100, hold=0, fade=400), _step(100, hold=300),
                 _step(100, hold=0, fade=200), _step(7, hold=50)]
        merged = merge_identical_steps(steps)
        # the 200 ms fade to the values already reached is a hold
        assert _shape(merged) == [(400, 500), (0, 50)]
        assert [s.get("Number") for s in merged] == ["0", "1"]


class TestHoldKeys:
    """A channel in ``hold_keys`` (the export's fine pan/tilt channels,
    docs/yoke-export-parity-plan.md) never changes inside a fade: QLC+
    fades coarse and fine separately, so a moving fine byte stays
    sampled even when every sample lies on the line."""

    def _ramp(self, fine_step):
        # channel 0 ramps 0..100, channel 7 (a fine byte) moves on a
        # straight line too when fine_step is not 0.
        levels = [0] + [10 * k for k in range(11)]
        steps = [_step(v, 100, extra={7: 20 + fine_step * max(k - 1, 0)})
                 for k, v in enumerate(levels)]
        return steps, [i * 100 for i in range(len(levels))]

    def test_a_moving_fine_byte_stays_sampled(self):
        steps, times = self._ramp(fine_step=10)
        args = dict(cut_points_ms=[100, 1100], regions_ms=[(100, 1100)])
        free = collapse_linear_runs(steps, times, **args)
        assert [f for f, _ in _shape(free) if f] == [1000]
        held = collapse_linear_runs(steps, times, hold_keys={(1, 7)},
                                    **args)
        assert [f for f, _ in _shape(held) if f] == []
        assert len(held) == len(steps)

    def test_a_constant_fine_byte_still_collapses(self):
        steps, times = self._ramp(fine_step=0)
        held = collapse_linear_runs(
            steps, times, cut_points_ms=[100, 1100],
            regions_ms=[(100, 1100)], hold_keys={(1, 7)})
        assert [f for f, _ in _shape(held) if f] == [1000]

    def test_the_export_holds_the_fine_pan_tilt_channels(self,
                                                         mock_fixture_def):
        from config.models import Fixture, FixtureMode
        from utils.to_xml.unified_sequence import _fine_channel_keys
        fixture = Fixture(universe=1, address=1, manufacturer="TestMfr",
                          model="TestModel", name="MH", group="G",
                          current_mode="Standard",
                          available_modes=[FixtureMode(name="Standard",
                                                       channels=10)],
                          type="MH")
        keys = _fine_channel_keys([fixture], {(1, 1): 5},
                                  {"TestMfr_TestModel": mock_fixture_def})
        assert keys == {(5, 7), (5, 8)}
