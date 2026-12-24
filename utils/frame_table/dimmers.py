"""The dimmer effects of effects/dimmer_effects.py for many rows at once.

A ROW is a level that is calculated once: a block, a lamp or a segment,
however many channels follow it. ``rows_for`` says which rows a block has
(when it is prepared), ``KERNELS`` calculates all rows of one kind."""
from __future__ import annotations

import hashlib
import math
import random

import numpy as np

from effects.dimmer_effects import DIMMER_REGISTRY
from effects.spread import is_spread

TAU = 2 * math.pi
#: One level for the whole block.
FLAT = ("cascade", "fade", "heartbeat", "strobe", "stroke", "throb")


# -- the random numbers of "sparkle" -----------------------------------------

class Sparkles:
    """For each name (a segment of a lamp) one number per step, drawn as
    ``sparkle`` draws them. Only the last ``STEPS`` are kept."""

    STEPS = 32

    def __init__(self):
        self._row = {}
        self._names = []
        self._step = np.full((256, self.STEPS), -1)
        self._value = np.zeros((256, self.STEPS))
        self._random = random.Random()

    def rows(self, names) -> np.ndarray:
        found = []
        for name in names:
            row = self._row.get(name)
            if row is None:
                row = self._row[name] = len(self._names)
                self._names.append(name)
            found.append(row)
        more = len(self._names) - len(self._step)
        if more > 0:
            more += len(self._step) // 2
            self._step = np.pad(self._step, ((0, more), (0, 0)),
                                constant_values=-1)
            self._value = np.pad(self._value, ((0, more), (0, 0)))
        return np.array(found, int)

    def missing(self, rows, step: int) -> np.ndarray:
        return rows[self._step[rows, step % self.STEPS] != step]

    def draw(self, rows, step: int) -> None:
        place = step % self.STEPS
        for row in rows.tolist():
            text = f"{self._names[row]}_{step}"
            self._random.seed(
                int(hashlib.md5(text.encode()).hexdigest()[:8], 16))
            self._value[row, place] = self._random.random() * 0.7 + 0.3
            self._step[row, place] = step

    def at(self, rows, step: int) -> np.ndarray:
        self.draw(self.missing(rows, step), step)
        return self._value[rows, step % self.STEPS]


# -- which rows a block has --------------------------------------------------

def rows_for(block, lamps, grid, sparkles):
    """``lamps``: for each lamp (number in the lane, how many, segments or
    None without, name, channel offsets of each segment). Returns the kind,
    its columns {name: array}, and for each lamp the rows its segments
    follow (one row for a lamp without)."""
    kind = block.effect_type if block.effect_type in DIMMER_REGISTRY \
        else "static"
    if kind == "static":
        return None, {}, [[-1] * (n or 1) for _, _, n, _, _ in lamps]
    if kind in FLAT:
        return kind, {"flat": np.zeros(1)}, [
            [0] * (n or 1) for _, _, n, _, _ in lamps]
    spread = grid is not None and is_spread(block)
    keys, follow = {}, []

    def row(*key):
        return keys.setdefault(key, len(keys))

    for number, count, segments, name, offsets in lamps:
        if spread:
            places = grid.places(number, block.spread, block.spread_mirror,
                                 block.spread_blocks,
                                 offsets if segments else None)
            follow.append([_spread_row(kind, block, row, grid.seed, *place)
                           for place in places])
            continue
        parts = range(segments or 1)
        if kind == "chase":
            if segments and block.chase_scope == "global":
                chain = segments * count
                rows = [row(number * segments + s, chain,
                            max(1, chain // 2)) for s in parts]
            elif segments:
                rows = [row(s, segments, max(1, segments // 2))
                        for s in parts]
            else:
                rows = [row(number, count, max(1, count // 2))]
        elif kind == "fill":
            rows = [row(s, segments) if segments else row(-1, 0)
                    for s in parts]
        elif kind == "waterfall":
            rows = [row(s, segments, *_drift(name)) if segments
                    else row(number, count, None, None) for s in parts]
        elif kind == "sparkle":
            # A lamp without segments: one number for each dimmer.
            rows = [row(f"{name}_seg{s}")
                    for s in (parts if segments else range(len(offsets)))]
        elif kind == "pulse":
            rows = [row(number / count if block.phase_offset_per_fixture
                        and count > 1 else 0.0)] * len(parts)
        elif kind == "wave":
            rows = [row(number / max(2, count / 2))] * len(parts)
        else:                       # ping_pong, random_stroke
            rows = [row(number, count)] * len(parts)
        follow.append(rows)
    return kind, _columns(kind, list(keys), sparkles), follow


def _spread_row(kind, block, row, seed, number, count):
    """effects/spread._level as a row."""
    if kind == "fill":
        if block.spread == "centre":
            number, count = count - 1 + number, 2 * count - 1
        return row(number + 1, count + 2)
    if kind == "chase":
        return row(number, count, max(1, count // 2))
    if kind == "waterfall":
        return row(number, count, None, None)
    if kind == "sparkle":
        return row(f"{seed} {number}_seg0")
    if kind == "pulse":
        return row(number / count if count > 1 else 0.0)
    if kind == "wave":
        return row(number / max(2, count / 2))
    return row(number, count)


def _drift(name):
    number = int(hashlib.md5(name.encode()).hexdigest()[:8], 16)
    return (number % 1000) / 1000.0, (number % 997) / 997.0 * 2 * math.pi


def _columns(kind, keys, sparkles):
    if kind == "sparkle":
        return {"row": sparkles.rows([k[0] for k in keys])}
    if kind == "waterfall":
        return {
            "at": np.array([k[0] for k in keys], float),
            "of": np.array([k[1] for k in keys], float),
            "drifts": np.array([k[2] is not None for k in keys]),
            "offset": np.array([k[2] or 0.0 for k in keys]),
            "phase": np.array([k[3] or 0.0 for k in keys])}
    names = {"chase": ("at", "of", "tail"), "pulse": ("shift",),
             "wave": ("shift",)}.get(kind, ("at", "of"))
    columns = np.array(keys, float).reshape(len(keys), len(names)).T
    return dict(zip(names, columns.copy()))


# -- the effects -------------------------------------------------------------
# ``c``: the columns of all rows of this kind. ``b``: the running blocks,
# one value each: time (in the block), duration, start, speed, beat (seconds),
# build, out (fade). ``c["j"]``: the block of each row.

def _cascade(c, b):
    j = c["j"]
    duration, build = b["duration"][j], b["build"][j]
    with np.errstate(divide="ignore", invalid="ignore"):
        progress = b["time"][j] / duration
        level = np.where(
            progress < build, progress / build,
            np.maximum(0.0, 1.0 - (progress - build) / (1.0 - build) * 3))
    return np.where(duration <= 0, 1.0, level)


def _fade(c, b):
    j = c["j"]
    duration = b["duration"][j]
    with np.errstate(divide="ignore", invalid="ignore"):
        progress = np.clip(b["time"][j] / duration, 0.0, 1.0)
    return np.where(duration <= 0, 1.0,
                    np.where(b["out"][j], 1.0 - progress, progress))


def _heartbeat(c, b):
    j = c["j"]
    cycle = b["beat"][j] * 4 / b["speed"][j]
    at = (b["time"][j] % cycle) / cycle
    return np.select(
        [at < 0.10, at < 0.20, at < 0.30, at < 0.50],
        [0.2 + (1.0 - 0.2) * (at / 0.10),
         1.0 - (1.0 - 0.6) * ((at - 0.10) / 0.10),
         0.6 + (0.8 - 0.6) * ((at - 0.20) / 0.10),
         0.8 - (0.8 - 0.2) * ((at - 0.30) / 0.20)], 0.2)


def _strobe(c, b):
    j = c["j"]
    return ((b["time"][j] * (2.0 * b["speed"][j])) % 1.0 < 0.5).astype(float)


def _stroke(c, b):
    j = c["j"]
    hit = b["beat"][j] / b["speed"][j]
    return np.exp(-((b["time"][j] % hit) / hit) * 3)


def _throb(c, b):
    j = c["j"]
    hit = b["beat"][j] / b["speed"][j]
    return 0.7 + (1.0 - 0.7) * np.exp(-((b["time"][j] % hit) / hit) * 4)


def _pulse(c, b):
    j = c["j"]
    cycle = b["beat"][j] * 4 / b["speed"][j]
    phase = (b["time"][j] + c["shift"] * cycle) / cycle * 2 * math.pi
    return 0.3 + (1 - 0.3) * (np.sin(phase) + 1) / 2


def _wave(c, b):
    j = c["j"]
    turns = b["time"][j] / (b["beat"][j] * 4 / b["speed"][j])
    return (np.sin(TAU * (c["shift"] - turns)) + 1) / 2


def _to_and_fro(j, b):
    """(0 to 1 within one way, on the way out)"""
    way = b["beat"][j] * 2 / b["speed"][j]
    at = b["time"][j] % (way * 2)
    out = at < way
    return np.where(out, at / way, (at - way) / way), out


def _chase(c, b):
    j, of, tail = c["j"], c["of"], c["tail"]
    progress, out = _to_and_fro(j, b)
    head = np.where(out, progress * (of - 1), (of - 1) * (1.0 - progress))
    far = np.where(out, head - c["at"], c["at"] - head)
    return np.where((far < -0.5) | (far > tail) & (far >= 0.5), 0.0,
                    np.where(far < 0.5, 1.0, (1.0 - far / (tail + 1)) * 0.8))


def _fill(c, b):
    j, of = c["j"], c["of"]
    progress, out = _to_and_fro(j, b)
    filled = np.where(out, progress, 1.0 - progress)
    middle = (of - 1) / 2.0
    reach = filled * middle
    far = np.abs(c["at"] - middle)
    edge = np.where((reach > 0) & (far > reach - 1),
                    np.minimum(1.0, reach - far + 0.2), 1.0)
    level = np.where(far <= reach, edge, 0.0)
    return np.where(of == 0, out, level)        # lamps without segments


def _ping_pong(c, b):
    j, at, of = c["j"], c["at"], np.maximum(c["of"], 2)
    step_time = b["beat"][j] / b["speed"][j]
    steps = (of - 1) * 2
    now = (b["time"][j] % (step_time * steps)) / step_time
    step = np.floor(now)
    within = (now - step) * step_time
    out = step < of - 1
    active = np.where(out, step, steps - step)
    before = np.where(out, active - 1, active + 1)
    level = np.where(
        at == active, 0.2 + 0.8 * np.exp(-(within / step_time) * 3),
        np.where((at == before) & (within < step_time * 0.3),
                 0.3 * (1.0 - within / (step_time * 0.3)), 0.0))
    return np.where(c["of"] <= 1, 1.0, level)


_decks = {}


def _deck(seed: int, count: int) -> np.ndarray:
    """The order in which ``random_stroke`` lights ``count`` lamps."""
    deck = _decks.get((seed, count))
    if deck is None:
        if len(_decks) > 4096:
            _decks.clear()
        order = list(range(count))
        random.Random(seed).shuffle(order)
        deck = _decks[seed, count] = np.array(order)
    return deck


def _random_stroke(c, b):
    j, of = c["j"], c["of"]
    step_time = b["beat"][j] / b["speed"][j]
    time = b["time"][j]
    cycle = step_time * of
    now = (time % cycle) / step_time
    step = np.floor(now)
    # The lamps of one block with the same count share a deck of cards.
    active = np.zeros(len(j))
    turn = (time / cycle).astype(int)
    edges = np.flatnonzero(np.r_[True, (j[1:] != j[:-1]) | (of[1:] != of[:-1])])
    for start, end in zip(edges, [*edges[1:], len(j)]):
        count = int(of[start])
        deck = _deck(int(b["start"][j[start]] * 1000) + int(turn[start]),
                     count)
        active[start:end] = deck[int(step[start]) % count]
    level = np.where(c["at"] == active,
                     0.2 + 0.8 * np.exp(-(now - step) * 3), 0.0)
    return np.where(of <= 1, 1.0, level)


def _sparkle_steps(b):
    """How many steps each block has run."""
    return b["time"] / (0.2 / b["speed"])


def _sparkle(c, b):
    """``c["blocks"]``: (block, its first row, its last) of each."""
    level = np.empty(len(c["row"]))
    steps = _sparkle_steps(b)
    for block, first, last in c["blocks"]:
        step = int(steps[block])
        t = steps[block] - step
        rows, table = c["row"][first:last], c["table"]
        before, after = table.at(rows, step), table.at(rows, step + 1)
        level[first:last] = before + (after - before) * (t * t * (3 - 2 * t))
    return level


def draw_ahead(c, b, until, ahead=2) -> bool:
    """Draw what ``_sparkle`` needs ``ahead`` steps from now, and some more.
    False: no time left."""
    for block, first, last in c["blocks"]:
        step = int(_sparkle_steps(b)[block]) + ahead
        for later in range(step, step + 4):
            missing = c["table"].missing(c["row"][first:last], later)
            for some in range(0, len(missing), 50):
                if until():
                    return False
                c["table"].draw(missing[some:some + 50], later)
    return True


def _waterfall(c, b):
    j, at, of = c["j"], c["at"], c["of"]
    step_time = b["beat"][j] / b["speed"][j]
    time, down = b["time"][j], b["down"][j]
    drift = c["offset"]
    if c["drifts"].any():
        now = b["start"][j] + time
        drift = drift + 0.3 * np.sin(now / 30.0 * 2 * math.pi + c["phase"]) \
            * c["drifts"]
    head = (time / (step_time * of) + drift) % 1.0 * of
    far = np.where(down, at - ((of - 1) - head), head - at)
    level = np.exp(-1.5 * ((far % of) / of))
    return np.where((of <= 1) & ~c["drifts"], 1.0, level)


KERNELS = {
    "cascade": _cascade, "fade": _fade, "heartbeat": _heartbeat,
    "strobe": _strobe, "stroke": _stroke, "throb": _throb, "pulse": _pulse,
    "wave": _wave, "chase": _chase, "fill": _fill, "ping_pong": _ping_pong,
    "random_stroke": _random_stroke, "sparkle": _sparkle,
    "waterfall": _waterfall}
