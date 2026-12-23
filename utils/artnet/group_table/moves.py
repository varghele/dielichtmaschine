"""Movement for many heads at once: the shapes of
effects/movement_effects.py, the aim (utils/orientation), the 16 bit encode
and the real yoke with its alias (utils/yoke, utils/pan_track).

One row is one head under one movement block."""
from __future__ import annotations

import math
from typing import Dict

import numpy as np

TAU = 2 * math.pi


# -- the shapes -------------------------------------------------------------
# ``turns``: progress and cycles of the block for each row; ``r`` its numbers.

def _angle(progress, cycles, r):
    return TAU * cycles * progress + r["lead"]


def static(progress, cycles, r):
    return r["pan"], r["tilt"]


def circle(progress, cycles, r):
    t = _angle(progress, cycles, r)
    return (r["pan"] + r["wide"] * np.cos(t),
            r["tilt"] + r["high"] * np.sin(t))


def _polygon(corners):
    across = np.array([c[0] for c in corners] + [corners[0][0]])
    up = np.array([c[1] for c in corners] + [corners[0][1]])
    count = len(corners)

    def shape(progress, cycles, r):
        phase = progress * count * cycles + r["part"] * count
        whole = np.trunc(phase)
        at = phase - whole
        corner = whole.astype(np.int64) % count
        ends = []
        for middle, size, way in ((r["pan"], r["wide"], across),
                                  (r["tilt"], r["high"], up)):
            start = middle + size * way[corner]
            ends.append(start + at * (middle + size * way[corner + 1]
                                      - start))
        return ends
    return shape


diamond = _polygon(((0, -1), (1, 0), (0, 1), (-1, 0)))
square = _polygon(((-1, -1), (1, -1), (1, 1), (-1, 1)))
triangle = _polygon(((0, -1), (0.866, 0.5), (-0.866, 0.5)))


def figure_8(progress, cycles, r):
    t = _angle(progress, cycles, r)
    return (r["pan"] + r["wide"] * np.sin(t),
            r["tilt"] + r["high"] * np.sin(2 * t))


def lissajous(progress, cycles, r):
    t = _angle(progress, cycles, r)
    return (r["pan"] + r["wide"] * np.sin(r["ratio_pan"] * t),
            r["tilt"] + r["high"] * np.sin(r["ratio_tilt"] * t))


def random_movement(progress, cycles, r):
    t = _angle(progress, cycles, r)
    eleven = np.sin(11 * t)
    return (r["pan"] + r["wide"] * (0.5 * np.sin(3 * t) + 0.3 * np.sin(7 * t)
                                    + 0.2 * eleven),
            r["tilt"] + r["high"] * (0.5 * np.sin(5 * t) + 0.3 * eleven
                                     + 0.2 * np.sin(13 * t)))


def bounce(progress, cycles, r):
    t = progress * 4 * cycles + r["part"] * 4
    return (r["pan"] - r["wide"] + 2 * r["wide"] * np.abs(t % 2 - 1),
            r["tilt"] - r["high"] + 2 * r["high"] * np.abs((t + 0.5) % 2 - 1))


def linear_sweep(progress, cycles, r):
    t = progress * 2 * cycles + r["part"] * 2
    return (r["pan"] - r["wide"] + 2 * r["wide"] * np.abs(t % 2 - 1),
            r["tilt"])


def fan(progress, cycles, r):
    spread = (np.sin(_angle(progress, cycles, r)) + 1) / 2
    return (r["pan"] + r["wide"] * r["side"] * spread,
            r["tilt"] + r["high"] * r["side"] * spread * 0.3)


SHAPES = {
    "static": static, "circle": circle, "diamond": diamond, "square": square,
    "triangle": triangle, "figure_8": figure_8, "lissajous": lissajous,
    "random": random_movement, "bounce": bounce,
    "linear_sweep": linear_sweep, "fan": fan}

#: Every number of a row.
FIELDS = ("lead", "part", "pan", "tilt", "wide", "high", "ratio_pan",
          "ratio_tilt", "side", "pan_min", "pan_max", "tilt_min", "tilt_max",
          "pan_range", "tilt_range", "pan_fine", "tilt_fine", "flipped",
          "start", "length", "speed", "on_plane")
PLANE_FIELDS = 21       # point, u and v (metres), rotation, position


# -- the aim ----------------------------------------------------------------

def aim(plane: np.ndarray, u, v, r):
    """Pan and tilt (solver, DMX units) of heads at a place on their plane.
    ``plane``: PLANE_FIELDS x heads."""
    target = [plane[n] + u * plane[3 + n] + v * plane[6 + n]
              - plane[18 + n] for n in range(3)]
    length = np.sqrt(target[0] * target[0] + target[1] * target[1]
                     + target[2] * target[2])
    near = length < 0.001
    safe = np.where(near, 1.0, length)
    x, z, y = (part / safe for part in target)      # stage to scene
    turn = plane[9:18]                              # row by row
    lx = turn[0] * x + turn[3] * y + turn[6] * z
    ly = turn[1] * x + turn[4] * y + turn[7] * z
    lz = turn[2] * x + turn[5] * y + turn[8] * z
    tilt = np.arcsin(np.clip(lz, -1.0, 1.0))
    pan = np.where(np.abs(np.cos(tilt)) < 0.001, 0.0,
                   np.degrees(np.arctan2(ly, lx)))
    tilt = np.degrees(tilt)
    pan, tilt = np.where(near, 0.0, pan), np.where(near, 0.0, tilt)
    return (_solver_units(pan, r["pan_range"], r["pan_fine"]),
            _solver_units(tilt, r["tilt_range"], r["tilt_fine"]))


def _solver_units(degrees, travel, fine):
    share = (np.clip(degrees / (travel / 2), -1.0, 1.0) + 1.0) / 2.0
    return np.where(fine, np.rint(share * 65535) / 256.0,
                    np.minimum(255.0, np.rint(share * 65535 / 256.0)))


def targets(shape: str, progress, cycles, r, plane):
    """(pan, tilt) in solver DMX units of rows with the same shape."""
    return finish(*SHAPES.get(shape, static)(progress, cycles, r), r,
                  on_planes(r, plane))


def on_planes(r, plane):
    """What ``finish`` needs of the rows on a plane."""
    on = np.flatnonzero(r["on_plane"])
    return on, plane[:, on], {name: r[name][on] for name in (
        "pan_range", "tilt_range", "pan_fine", "tilt_fine")}


def finish(pan, tilt, r, planes):
    """The shape of a row on a plane is drawn around 127.5 with size 50."""
    on, plane, some = planes
    if len(on):
        pan, tilt = np.array(pan), np.array(tilt)
        pan[on], tilt[on] = aim(plane, (pan[on] - 127.5) / 50.0,
                                (tilt[on] - 127.5) / 50.0, some)
    return (np.maximum(r["pan_min"], np.minimum(r["pan_max"], pan)),
            np.maximum(r["tilt_min"], np.minimum(r["tilt_max"], tilt)))


def split(value):
    """Coarse and fine of a value in solver DMX units."""
    whole = np.trunc(np.clip(value, 0.0, 255.0) * 256.0)
    coarse = np.floor(whole / 256.0)
    return coarse, whole - 256.0 * coarse


# -- the real yoke ----------------------------------------------------------

def to_yoke(pan, tilt, flipped):
    """visualizer.renderer.gdtf_draw_plan.solver_to_gdtf_axes."""
    p, t = np.radians(pan), np.radians(tilt)
    dx, dy, dz = np.cos(t) * np.cos(p), np.cos(t) * np.sin(p), np.sin(t)
    way = np.where(flipped, 1.0, -1.0)
    return (-np.where(np.abs(np.abs(dz) - 1.0) > 1e-9,
                      np.degrees(np.arctan2(-dx, -dy * way)), 0.0),
            -np.degrees(np.arccos(np.clip(dz * way, -1.0, 1.0))))


def wire_pose(pan, tilt, r):
    """utils.yoke.solver_wire_pose."""
    degrees = []
    for value, fine, travel in ((pan, r["pan_fine"], r["pan_range"]),
                                (tilt, r["tilt_fine"], r["tilt_range"])):
        coarse, rest = split(value)
        degrees.append(((coarse * 256 + np.where(fine, rest, 0.0))
                        / 65535.0 - 0.5) * travel)
    return to_yoke(*degrees, r["flipped"])


_TURNS = np.array([[180.0 * flip + 360.0 * k]
                   for flip in (0, 1) for k in (-2, -1, 0, 1, 2)])
_FLIP = np.array([[1.0]] * 5 + [[-1.0]] * 5)
_LATER = np.array([[0.0]] * 5 + [[1e6]] * 5)


def alias(pan, tilt, ref_pan, ref_tilt, half_pan, half_tilt):
    """utils.pan_track.yoke_alias: of the poses with the same beam the one
    nearest to the reference."""
    pans, tilts = pan + _TURNS, tilt * _FLIP
    fits = np.abs(pans) <= half_pan + 1e-9
    inside = fits & (np.abs(tilts) <= half_tilt + 1e-9)
    pool = np.where(inside.any(axis=0), inside, fits)
    away = np.where(pool, (pans - ref_pan) ** 2 + (tilts - ref_tilt) ** 2,
                    np.inf)
    tie = np.where(away <= away.min(axis=0), _LATER + np.abs(pans), np.inf)
    best = tie.argmin(axis=0)
    rows = np.arange(len(pan))
    some = pool.any(axis=0)
    return (np.where(some, pans[best, rows], pan),
            np.where(some, tilts[best, rows], tilt))


def _share(degrees, travel):
    return (np.clip(degrees / (travel / 2), -1.0, 1.0) + 1.0) / 2.0


def to_the_lamps(row: np.ndarray, m, ref_pan, ref_tilt) -> np.ndarray:
    """The packets for the lamps from the ones for the 3D view.
    ``ref_pan`` is NaN for a head without a reference (utils.yoke.
    wire_pan_tilt)."""
    out = row.copy()
    if not m.count:
        return out
    raw = np.where(m.read >= 0, row[m.read], 0).astype(float)
    pan16, tilt16 = raw[0] * 256 + raw[1], raw[2] * 256 + raw[3]
    pan, tilt = to_yoke((pan16 / 65535.0 - 0.5) * m.pan_range,
                        (tilt16 / 65535.0 - 0.5) * m.tilt_range, m.flipped)
    known = np.flatnonzero(~np.isnan(ref_pan))
    if len(known):
        pan[known], tilt[known] = alias(
            pan[known], tilt[known], ref_pan[known], ref_tilt[known],
            m.pan_range[known] / 2.0, m.tilt_range[known] / 2.0)
    ends = []
    for old, degrees, travel, fine, turned in (
            (pan16, pan, m.pan_range, m.fine[0], m.invert_pan),
            (tilt16, tilt, m.tilt_range, m.fine[1], m.invert_tilt)):
        share = _share(degrees, travel) * 65535
        new = np.where(fine, np.rint(share), 256.0 * np.minimum(
            255.0, np.rint(share / 256.0)))
        new = np.where(m.convert, new, old)
        new = np.where(turned, 65535 - new, new).astype(np.int64)
        ends += [new >> 8, new & 255]
    out[m.channel] = np.concatenate(ends)[m.of]
    return out


# -- the track of a figure --------------------------------------------------

def tracks(shape: str, r: Dict[str, np.ndarray], plane, cycles: np.ndarray,
           wanted: np.ndarray):
    """utils.pan_track.build_pan_track for all rows in ``wanted``. The
    samples are worked out together, the choice is the original's."""
    from utils.pan_track import (
        TRACK_DEPTH, TRACK_SAMPLES, TRACK_STEP_DEGREES, build_pan_track)
    found = {}
    if not len(wanted):
        return found
    cyclic = cycles >= 1.0
    span = np.where(cyclic, 1.0, np.maximum(0.0, cycles))
    fixed = shape == "static"

    def poses(rows, x):
        some = {name: values[rows] for name, values in r.items()}
        pan, tilt = targets(shape, x, 1.0, some, plane[:, rows])
        return wire_pose(pan, tilt, some)

    table = {int(row): {} for row in wanted}
    if fixed:
        rows, x = wanted, np.zeros(len(wanted))
    else:
        rows = np.repeat(wanted, TRACK_SAMPLES + 1)
        steps = np.tile(np.arange(TRACK_SAMPLES + 1), len(wanted))
        x = span[rows] * steps / TRACK_SAMPLES
        # A block without any cycles is one sample at 0.
    pan, tilt = poses(rows, x)

    def keep(rows, x, pan, tilt):
        for row, at, *pose in zip(rows.tolist(), x.tolist(), pan.tolist(),
                                  tilt.tolist()):
            table[row][at] = pose
    keep(rows, x, pan, tilt)
    if not fixed:
        same = rows[1:] == rows[:-1]
        a, b = np.flatnonzero(same), np.flatnonzero(same) + 1
        left = (rows[a], x[a], pan[a])
        right = (rows[b], x[b], pan[b])
        for _depth in range(TRACK_DEPTH):
            far = np.abs((right[2] - left[2] + 180.0) % 360.0 - 180.0) \
                > TRACK_STEP_DEGREES
            if not far.any():
                break
            left = tuple(part[far] for part in left)
            right = tuple(part[far] for part in right)
            middle = (left[1] + right[1]) / 2.0
            pan, tilt = poses(left[0], middle)
            keep(left[0], middle, pan, tilt)
            centre = (left[0], middle, pan)
            left, right = (
                tuple(np.concatenate(p) for p in zip(left, centre)),
                tuple(np.concatenate(p) for p in zip(centre, right)))
    for row in wanted.tolist():
        found[row] = build_pan_track(
            table[row].__getitem__, float(cycles[row]),
            float(r["pan_range"][row]) / 2.0,
            samples=1 if fixed else TRACK_SAMPLES)
    return found


def cycle_key(cycles: float):
    return ("cycle", round(cycles % 1.0, 9)) if cycles >= 1.0 else cycles
