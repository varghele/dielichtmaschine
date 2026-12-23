"""Which light blocks repeat, and after how long.

A long block of a repeating effect does not need a step for every moment
of it: one full period, looped by QLC+ for the length of the block, is
exact and stays small. ``find_loop`` finds that period, or None when the
block has no usable one (a one-shot ramp, a random or drifting effect,
several blocks in one sublane, a tempo whose beat does not fit whole
milliseconds): those are written out step by step.
"""
from __future__ import annotations

import functools
import math
from fractions import Fraction
from typing import List, NamedTuple, Optional

from effects import parse_speed
from effects.content import look_content
from effects.looks import look_cycle_beats
from effects.spread import is_spread
from effects.timing import MOVEMENT_BEATS_PER_BAR, MOVEMENT_CYCLES_PER_BAR

MIN_STEP_DURATION_MS = 40  # Don't go faster than 25 steps/second

# How far the looped sequence may run away from the effect by the end of
# the block; a quarter of a QLC+ timer tick (20 ms).
MAX_DRIFT_MS = 5

# Fixture types whose waterfall drifts slowly and never repeats.
_SEGMENTED_TYPES = ("PIXELBAR", "BAR", "SUNSTRIP")

# Beats per cycle at speed 1, see effects/dimmer_effects.py.
_CYCLE_BEATS = {
    "stroke": 1, "throb": 1,
    "chase": 4, "fill": 4, "heartbeat": 4, "pulse": 4, "wave": 4,
}


class Loop(NamedTuple):
    period_ms: float    # of the effects
    length_ms: int      # of the sequence: the same in whole milliseconds


def _speed(block) -> Fraction:
    return Fraction(parse_speed(block.effect_speed)).limit_denominator(64)


def _dimmer_cycle(block, bpm: Fraction, fixtures,
                  grid=None) -> Optional[Fraction]:
    """Cycle in beats, 0 for a constant effect, None if it never repeats."""
    effect, speed, count = block.effect_type, _speed(block), len(fixtures)
    if grid is not None and is_spread(block):
        # Over the places of the grid; pixels are places like any other.
        count = grid.count(block.spread, block.spread_mirror,
                           block.spread_blocks)
        fixtures = ()
    if effect == "static":
        return Fraction(0)
    if speed <= 0:
        return None
    if effect == "strobe":     # 2 Hz at speed 1, whatever the tempo
        return bpm / 60 / (2 * speed)
    if effect in _CYCLE_BEATS:
        return _CYCLE_BEATS[effect] / speed
    if effect == "ping_pong":
        return Fraction(2 * max(0, count - 1)) / speed
    if effect == "waterfall" and not any(
            getattr(f, "type", "") in _SEGMENTED_TYPES for f in fixtures):
        return Fraction(count if count > 1 else 0) / speed
    return None


def _colour_cycle(block, surface=None) -> Optional[Fraction]:
    look = getattr(block, "look", "")
    beats = look_cycle_beats(
        look, block.second_color is not None,
        surface and look_content(block, surface.rows, surface.cols)) \
        if look else 0
    if not beats:
        return Fraction(0)
    speed = _speed(block)
    return beats / speed if speed > 0 else None


def _movement_cycle(block) -> Optional[Fraction]:
    if block.effect_type == "static":
        return Fraction(0)
    speed = _speed(block)
    if speed <= 0:
        return None
    return MOVEMENT_BEATS_PER_BAR / (Fraction(MOVEMENT_CYCLES_PER_BAR) * speed)


def _lcm(a: Fraction, b: Fraction) -> Fraction:
    return Fraction(math.lcm(a.numerator * b.denominator,
                             b.numerator * a.denominator),
                    a.denominator * b.denominator)


def find_loop(sublanes: List[List], bpm: float, fixtures: List,
              total_ms: int, grid=None,
              surface=None) -> Optional[Loop]:
    """The shortest loop that plays the block exactly at least twice.

    Args:
        sublanes: the dimmer, colour, movement and special blocks
        bpm: Tempo the effects run at
        fixtures: All fixtures of the lane (the effects run across them)
        total_ms: Length of the block
        grid: The lane's grid (utils/matrix_grid.lane_grid), if any
        surface: The grid its looks run over (lane_surface); needed when one
            of them has content, a text or a picture
    """
    dimmers, colours, movements, _specials = sublanes
    blocks = [b for lane in sublanes for b in lane]
    start = min(b.start_time for b in blocks)
    end = max(b.end_time for b in blocks)
    if any(len(lane) > 1 for lane in sublanes) or any(
            abs(b.start_time - start) > 1e-9 or abs(b.end_time - end) > 1e-9
            for b in blocks):
        return None

    tempo = Fraction(bpm).limit_denominator(1000)
    cycles = ([_dimmer_cycle(b, tempo, fixtures, grid) for b in dimmers]
              + [_colour_cycle(b, surface) for b in colours]
              + [_movement_cycle(b) for b in movements])
    if None in cycles:
        return None
    cycles = [cycle for cycle in cycles if cycle]
    # Too fast to show with two steps per cycle: the steps of a loop
    # could all fall on the same moment of the effect.
    if not cycles or min(cycles) * 60000 / tempo < 2 * MIN_STEP_DURATION_MS:
        return None
    beats = functools.reduce(_lcm, cycles)

    period = beats * 60000 / tempo
    for repeats in range(1, int(total_ms / (2 * period)) + 1):
        exact = repeats * period
        length = round(exact)
        if abs(length - exact) * total_ms <= MAX_DRIFT_MS * exact:
            return Loop(float(exact), length)
    return None
