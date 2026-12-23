"""The dimmer effects of effects/dimmer_effects.py for many places at once.

A part (one block on the lamps of its lane) gives every effect a few numbers
for each place it has a level for. In a frame all running parts with the same
effect are worked out together: ``KERNELS[name](t, beat, p)`` with the time in
the block and the seconds of a beat for each place. The arithmetic follows the
original step by step, so that the results are the same to the last bit but
for sine and exponential.
"""
from __future__ import annotations

import hashlib
import math
import random
from typing import Dict, List

import numpy as np

#: The same everywhere on the lane.
UNIFORM = frozenset(("stroke", "throb", "heartbeat", "cascade", "fade",
                     "strobe"))
#: One level for each lamp, all its pixels alike.
BY_LAMP = frozenset(("ping_pong", "random_stroke", "wave", "pulse"))
#: One for each pixel.
BY_PIXEL = frozenset(("chase", "waterfall", "fill", "sparkle"))


def cascade(t, beat, p):
    progress = t / p["length"]
    build = p["build"]
    return np.where(progress < build, progress / build, np.maximum(
        0.0, 1.0 - (progress - build) / (1.0 - build) * 3))


def fade(t, beat, p):
    progress = np.clip(t / p["length"], 0.0, 1.0)
    return np.where(p["out"], 1.0 - progress, progress)


def strobe(t, beat, p):
    return np.where((t * (2.0 * p["speed"])) % 1.0 < 0.5, 1.0, 0.0)


def stroke(t, beat, p):
    hit = beat / p["speed"]
    return np.exp(-(t % hit / hit) * 3)


def throb(t, beat, p):
    hit = beat / p["speed"]
    return 0.7 + (1.0 - 0.7) * np.exp(-(t % hit / hit) * 4)


def heartbeat(t, beat, p):
    cycle = beat * 4 / p["speed"]
    at = (t % cycle) / cycle
    low = 0.2
    return np.where(
        at < 0.10, low + (1.0 - low) * (at / 0.10), np.where(
            at < 0.20, 1.0 - (1.0 - 0.6) * ((at - 0.10) / 0.10), np.where(
                at < 0.30, 0.6 + (0.8 - 0.6) * ((at - 0.20) / 0.10), np.where(
                    at < 0.50, 0.8 - (0.8 - low) * ((at - 0.30) / 0.20),
                    low))))


def pulse(t, beat, p):
    cycle = beat * 4 / p["speed"]
    phase = ((t + p["share"] * cycle) / cycle) * 2 * math.pi
    return 0.3 + (1 - 0.3) * (np.sin(phase) + 1) / 2


def wave(t, beat, p):
    cycle = beat * 4 / p["speed"]
    return (np.sin(2 * math.pi * (p["place"] / np.maximum(2, p["count"] / 2)
                                  - t / cycle)) + 1) / 2


def ping_pong(t, beat, p):
    each = beat / p["speed"]
    last = p["count"] - 1
    steps = last * 2
    now = t % (each * steps) / each
    step = np.floor(now)
    within = (now - step) * each
    out = step < last
    active = np.where(out, step, steps - step)
    before = np.where(out, active - 1, active + 1)
    return np.where(
        p["place"] == active, 0.2 + 0.8 * np.exp(-(within / each) * 3),
        np.where((p["place"] == before) & (within < each * 0.3),
                 0.3 * (1.0 - within / (each * 0.3)), 0.0))


def chase(t, beat, p):
    count, place, tail = p["count"], p["place"], p["tail"]
    one_way = beat * 2 / p["speed"]
    now = t % (one_way * 2)
    forward = now < one_way
    head = np.where(forward, now / one_way * (count - 1),
                    (count - 1) * (1.0 - (now - one_way) / one_way))
    far = np.where(forward, head - place, place - head)
    return np.where(far < -0.5, 0.0, np.where(
        far < 0.5, 1.0, np.where(
            far <= tail, (1.0 - far / (tail + 1)) * 0.8, 0.0)))


def fill(t, beat, p):
    count = p["count"]
    half = beat * 2 / p["speed"]
    now = t % (half * 2)
    first = now < half
    full = np.where(first, now / half, 1.0 - (now - half) / half)
    centre = (count - 1) / 2.0
    reach = full * centre
    far = np.abs(p["place"] - centre)
    edge = (reach > 0) & (far > reach - 1)
    return np.where(p["whole"], first, np.where(
        far <= reach, np.where(edge, np.minimum(1.0, reach - far + 0.2), 1.0),
        0.0))


def waterfall(t, beat, p):
    count, place, down = p["count"], p["place"], p["down"]
    drift = 0.3 * np.sin(((p["start"] + t) / 30.0) * 2 * math.pi
                         + p["seed"]) * p["drifts"]
    head = (t / (beat / p["speed"] * count)
            + (p["offset"] + drift)) % 1.0 * count
    head = np.where(down, (count - 1) - head, head)
    away = np.where(down, place - head, head - place)
    return np.where(p["alone"], 1.0, np.exp(-1.5 * (away % count / count)))


KERNELS = {f.__name__: f for f in (
    cascade, fade, strobe, stroke, throb, heartbeat, pulse, wave, ping_pong,
    chase, fill, waterfall)}


def waterfall_seed(name: str):
    """(offset, seed of the drift) of a bar."""
    number = int(hashlib.md5(name.encode()).hexdigest()[:8], 16)
    return ((number % 1000) / 1000.0,
            (number % 997) / 997.0 * 2 * math.pi)


# -- the effects that draw random numbers ------------------------------------

_shuffled: Dict[tuple, List[int]] = {}


def random_stroke(level: np.ndarray, t: float, beat: float, start: float,
                  speed: float) -> None:
    """One lamp at a time in shuffled order, into ``level`` (one for each)."""
    count = len(level)
    each = beat / speed
    cycle = each * count
    now = t % cycle / each
    step = int(now)
    key = (int(start * 1000) + int(t / cycle), count)
    order = _shuffled.get(key)
    if order is None:
        order = list(range(count))
        random.Random(key[0]).shuffle(order)
        if len(_shuffled) > 4096:
            _shuffled.clear()
        _shuffled[key] = order
    level[:] = 0.0
    level[order[step % count]] = 0.2 + 0.8 * math.exp(
        -((now - step) * each / each) * 3)


class Sparkle:
    """The random numbers of ``sparkle`` for some places, kept by step.

    They are drawn from the names, as in the original, and that is slow. So
    the step after the next is drawn bit by bit while this one runs, and no
    frame has to draw them all."""
    KEPT = 512

    def __init__(self, seeds: List[str]):
        self.seeds = seeds
        self._steps: Dict[int, np.ndarray] = {}
        self._coming: List[float] = []
        self._coming_step = None
        self._last = 0.0

    def _draw(self, step: int, start: int, end: int) -> List[float]:
        drawn = []
        tail = f"_{step}".encode()
        for seed in self.seeds[start:end]:
            number = int(hashlib.md5(
                seed.encode() + tail).hexdigest()[:8], 16)
            drawn.append(random.Random(number).random() * 0.7 + 0.3)
        return drawn

    def step(self, step: int) -> np.ndarray:
        found = self._steps.get(step)
        if found is None:
            begun = self._coming if self._coming_step == step else []
            found = np.array(begun + self._draw(
                step, len(begun), len(self.seeds)))
            while len(self._steps) >= self.KEPT:
                self._steps.pop(next(iter(self._steps)))
            self._steps[step] = found
        return found

    def prepare(self, step: int, share: float) -> None:
        """Have at least this share of a step."""
        if step in self._steps:
            return
        if self._coming_step != step:
            self._coming_step, self._coming = step, []
        have = len(self._coming)
        need = min(len(self.seeds), int(share * len(self.seeds)) + 1)
        if need > have:
            self._coming += self._draw(step, have, need)
        if need == len(self.seeds):
            self.step(step)

    def write(self, level: np.ndarray, t: float, speed: float) -> None:
        exact = t / (0.2 / speed)
        step = int(exact)
        x = exact - step
        now, then = self.step(step), self.step(step + 1)
        np.add(now, (then - now) * (x * x * (3 - 2 * x)), out=level)
        # As far as this step will be in the next frame, and a bit.
        ahead = min(1.0, max(0.0, exact - self._last))
        self._last = exact
        self.prepare(step + 2, x + 1.5 * ahead)
