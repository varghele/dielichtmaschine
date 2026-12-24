"""Moving heads, many rows at once: the shapes (effects/movement_effects),
the aim (utils/orientation), the real yoke (utils/yoke) and the pose tracks
(utils/pan_track). A track that is not plain is chosen by the function there;
here the samples are taken for all heads together."""
from __future__ import annotations

import bisect
import math

import numpy as np

from effects.movement_effects import MOVEMENT_REGISTRY
from utils.yoke import solver_wire_pose
from utils.pan_track import (
    FREE_JUMP_DEGREES, TRACK_DEPTH, TRACK_SAMPLES, TRACK_STEP_DEGREES,
    build_pan_track)

SHAPES = tuple(MOVEMENT_REGISTRY)
_POLYGONS = {
    "diamond": ((0, 1, 0, -1), (-1, 0, 1, 0)),
    "square": ((-1, 1, 1, -1), (-1, -1, 1, 1)),
    "triangle": ((0, 0.866, -0.866), (-1, 0.5, 0.5))}

# -- shapes ------------------------------------------------------------------

def shape_at(name, c, turns):
    """(pan, tilt) of rows with the same shape, ``turns``: how many cycles
    they have run. ``shift``: degrees each lamp is ahead of the one before
    (0 switched off)."""
    pan, tilt, wide, high = c["pan"], c["tilt"], c["wide"], c["high"]
    if name == "static":
        return pan, tilt
    lead = c["nth"] * c["shift"]
    if name in _POLYGONS:
        across, up = _POLYGONS[name]
        count = len(across)
        phase = turns * count + lead / 360.0 * count
        whole = np.trunc(phase)
        part = phase - whole
        corner = whole.astype(int) % count
        after = (corner + 1) % count
        across, up = np.array(across, float), np.array(up, float)
        start = pan + wide * across[corner], tilt + high * up[corner]
        end = pan + wide * across[after], tilt + high * up[after]
        return tuple(s + part * (e - s) for s, e in zip(start, end))
    if name in ("bounce", "linear_sweep"):
        count = 4 if name == "bounce" else 2
        at = turns * count + lead / 360.0 * count
        across = pan - wide + 2 * wide * np.abs(at % 2 - 1)
        if name == "linear_sweep":
            return across, tilt
        return across, tilt - high + 2 * high * np.abs((at + 0.5) % 2 - 1)
    t = 2 * math.pi * turns + c["nth"] * (c["shift"] * math.pi / 180.0)
    if name == "circle":
        return pan + wide * np.cos(t), tilt + high * np.sin(t)
    if name == "figure_8":
        return pan + wide * np.sin(t), tilt + high * np.sin(2 * t)
    if name == "lissajous":
        return (pan + wide * np.sin(c["f1"] * t),
                tilt + high * np.sin(c["f2"] * t))
    if name == "random":
        return (pan + wide * (0.5 * np.sin(3 * t) + 0.3 * np.sin(7 * t)
                              + 0.2 * np.sin(11 * t)),
                tilt + high * (0.5 * np.sin(5 * t) + 0.3 * np.sin(11 * t)
                               + 0.2 * np.sin(13 * t)))
    if name == "fan":
        spread = (np.sin(t) + 1) / 2
        place = np.where(c["of"] > 1,
                         2 * c["nth"] / np.maximum(c["of"] - 1, 1) - 1, 0.0)
        return (pan + wide * place * spread,
                tilt + high * place * spread * 0.3)
    raise KeyError(name)


def frequencies(ratio: str):
    try:
        first, second = ratio.split(":")[:2]
        return int(first), int(second)
    except ValueError:
        return 1, 2


# -- aims --------------------------------------------------------------------

def aim_degrees(rig, lamps, targets):
    """calculate_pan_tilt for rows of lamps and points on the stage."""
    way = targets - rig.xyz[lamps]
    length = np.sqrt((way * way).sum(axis=1))
    near = length < 0.001
    way = way / np.where(near, 1.0, length)[:, None]
    # Stage x, y, z are x, depth, height; the scene has the height second.
    local = np.einsum("nij,nj->ni", rig.to_local[lamps], way[:, (0, 2, 1)])
    tilt = np.arcsin(np.clip(local[:, 2], -1.0, 1.0))
    pan = np.where(np.abs(np.cos(tilt)) < 0.001, 0.0,
                   np.degrees(np.arctan2(local[:, 1], local[:, 0])))
    aim = np.stack([np.where(near, 0.0, pan),
                    np.where(near, 0.0, np.degrees(tilt))], axis=1)
    half = rig.ranges[lamps] / 2
    return np.clip(aim, -half, half)


def _fraction(degrees, ranges):
    return (np.clip(degrees / (ranges / 2), -1.0, 1.0) + 1.0) / 2.0


def encode16(degrees, ranges):
    return np.rint(_fraction(degrees, ranges) * 65535)


def encode8(degrees, ranges):
    return np.minimum(255, np.rint(_fraction(degrees, ranges)
                                   * 65535 / 256.0))


def aim(rig, lamps, targets):
    """The same in solver DMX units (utils/yoke.solver_aim_dmx)."""
    degrees, ranges = aim_degrees(rig, lamps, targets), rig.ranges[lamps]
    return np.where(rig.fine[lamps], encode16(degrees, ranges) / 256.0,
                    encode8(degrees, ranges))


def movement_at(rig, c, turns, groups):
    """(rows, 2) pan and tilt in solver DMX units. ``groups``: which rows
    have which shape, as ``shape_groups`` made it."""
    found = np.empty((len(turns), 2))
    for name, rows, part in groups:
        found[rows] = np.stack(np.broadcast_arrays(
            *shape_at(name, part, turns[rows])), axis=1)
    on_plane = c["on_plane"]
    if len(on_plane):
        lamps = c["lamp"][on_plane]
        plane = c["plane"][on_plane]        # point, u, v
        offsets = (found[on_plane] - 127.5) / 50.0 \
            * c["metres"][on_plane][:, None]
        targets = plane[:, 0] + offsets[:, :1] * plane[:, 1] \
            + offsets[:, 1:] * plane[:, 2]
        found[on_plane] = aim(rig, lamps, targets)
    return np.maximum(c["low"], np.minimum(c["high_limit"], found))


def shape_groups(shapes, c):
    groups = []
    for number in np.unique(shapes):
        rows = np.flatnonzero(shapes == number)
        groups.append((SHAPES[number], rows, {
            k: c[k][rows] for k in ("nth", "of", "shift", "pan", "tilt",
                                    "wide", "high", "f1", "f2")}))
    return groups


# -- the real yoke -----------------------------------------------------------

def split16(value):
    """solver_dmx16: 0 to 65280."""
    return (np.clip(value, 0.0, 255.0) * 256.0).astype(int)


def decode16(value, ranges):
    return (value / 65535.0 - 0.5) * ranges


def to_yoke(degrees, flipped):
    """solver_to_gdtf_axes."""
    pan, tilt = np.radians(degrees[:, 0]), np.radians(degrees[:, 1])
    flat = np.cos(tilt)
    x, y, z = flat * np.cos(pan), flat * np.sin(pan), np.sin(tilt)
    turned = np.where(flipped, 1.0, -1.0)
    up = np.degrees(np.arccos(np.clip(turned * z, -1.0, 1.0)))
    round_ = np.where(np.abs(np.abs(z) - 1.0) > 1e-9,
                      np.degrees(np.arctan2(-x, -turned * y)), 0.0)
    return np.stack([-round_, -up], axis=1)


def wire_pose(rig, lamps, dmx):
    """utils/yoke.solver_wire_pose."""
    value = split16(dmx)
    value = np.where(rig.fine[lamps], value, value & ~255)
    return to_yoke(decode16(value, rig.ranges[lamps]), rig.flipped[lamps])


_TURNS = np.array([0.0, 180.0])[:, None] + 360.0 * np.arange(-2, 3)
_TURNS = _TURNS.reshape(-1)                  # unflipped first, then flipped
_MIRROR = np.repeat([1.0, -1.0], 5)
_FLIP = np.repeat([0.0, 1.0], 5)


def nearest_pose(pose, reference, half):
    """utils/pan_track.yoke_alias."""
    pan = pose[:, :1] + _TURNS
    tilt = pose[:, 1:] * _MIRROR
    fits = np.abs(pan) <= half[:, :1] + 1e-9
    inside = fits & (np.abs(tilt) <= half[:, 1:] + 1e-9)
    some = inside.any(axis=1)
    pool = np.where(some[:, None], inside, fits)
    far = np.where(pool, (pan - reference[:, :1]) ** 2
                   + (tilt - reference[:, 1:]) ** 2, np.inf)
    least = far.min(axis=1)
    # Ties: the unflipped pose, then the pan nearer to the centre.
    tied = far == least[:, None]
    rank = np.where(tied, _FLIP * 1e6 + np.abs(pan), np.inf)
    best = rank.argmin(axis=1)
    rows = np.arange(len(pose))
    found = np.stack([pan[rows, best], tilt[rows, best]], axis=1)
    return np.where(np.isfinite(least)[:, None], found, pose)


class Wire:
    """The hardware pass: the pan and tilt bytes of all heads."""

    def __init__(self, rig):
        self.rig = rig
        lamps = [rig.lamps[n] for n in rig.wire]

        def first(name):
            return np.array(
                [[rig.at(m, getattr(m, f"{axis}{name}_channels")[0])
                  if getattr(m, f"{axis}{name}_channels") else -1
                  for axis in ("pan", "tilt")] for m in lamps],
                int).reshape(len(lamps), 2)
        self.coarse, self.fine = first(""), first("_fine")
        self.pan_claim = self.coarse[:, 0]
        self.ranges = rig.ranges[rig.wire]
        self.flipped = rig.flipped[rig.wire]
        self.converts = rig.converts[rig.wire]
        targets = [[], [], []]          # address, head, axis and byte
        for head, lamp in enumerate(lamps):
            for part, name in enumerate(("pan", "pan_fine", "tilt",
                                         "tilt_fine")):
                for where in rig.all_at(lamp, getattr(lamp,
                                                      f"{name}_channels")):
                    for column, value in zip(targets, (where, head, part)):
                        column.append(value)
        self.where, self._head, part = (np.array(c, int) for c in targets)
        self.take = self._head * 4 + part
        # Heads on one address share the bytes.
        same = {}
        for head, where in enumerate(self.pan_claim.tolist()):
            same.setdefault(where, []).append(head)
        self._same = [heads for heads in same.values() if len(heads) > 1]

    def apply(self, frame, references, known):
        """``frame`` (uint8) with the bytes the lamps get. ``references``
        (one pose for each head) counts where ``known``."""
        if not len(self.where):
            return frame
        padded = np.append(frame, np.uint8(0)).astype(int)
        coarse, fine = padded[self.coarse], padded[self.fine]
        value = coarse * 256 + np.where(self.fine >= 0, fine, 0)
        degrees = np.where(self.coarse >= 0, decode16(value, self.ranges),
                           0.0)
        pose = to_yoke(degrees, self.flipped)
        rows = np.flatnonzero(known)
        if len(rows):
            pose[rows] = nearest_pose(pose[rows], references[rows],
                                      self.ranges[rows] / 2.0)
        sent = np.where(self.fine >= 0, encode16(pose, self.ranges),
                        encode8(pose, self.ranges) * 256).astype(int)
        sent = np.where(self.converts[:, None], sent,
                        np.where(self.coarse >= 0, value, value & 255))
        sent = np.where(self.rig.inverted, 65535 - sent, sent)
        parts = np.stack([sent[:, 0] >> 8, sent[:, 0] & 255,
                          sent[:, 1] >> 8, sent[:, 1] & 255], axis=1)
        out, where, take = frame.copy(), self.where, self.take
        if self._same:
            # One of them counts: the last that a movement drives.
            counts = np.ones(len(known), bool)
            for heads in self._same:
                driven = [h for h in heads if known[h]]
                counts[heads] = False
                counts[driven[-1] if driven else heads[0]] = True
            counts = counts[self._head]
            where, take = where[counts], take[counts]
        out[where] = parts.reshape(-1)[take]
        return out


# -- pose tracks -------------------------------------------------------------

def _wrap(delta):
    return (delta + 180.0) % 360.0 - 180.0


class Figure:
    """What a head does in one cycle, or in the part of it a short block
    covers: ``poses`` at the places ``xs``, pan and tilt of the yoke and then
    in solver DMX units."""

    def __init__(self, xs, poses, half, yoke, plain):
        self.xs, self.poses, self.half, self.yoke = xs, poses, half, yoke
        #: Its track whatever the number of cycles (_plain_tracks), or one
        #: for each sample the block may end on.
        self.plain, self._tracks = plain, {}

    def end_of(self, cycles) -> int:
        """The sample a block ends on. All that the number of cycles can
        change about the track, once it is a whole one."""
        if self.plain is not None or len(self.xs) == 1:
            return 0
        return bisect.bisect_right(self.xs, cycles % 1.0) - 1

    def track(self, cycles):
        """pan_track.build_pan_track: (places, poses, cyclic)."""
        if self.plain is not None:
            return (*self.plain, cycles >= 1.0)
        if cycles < 1.0:
            return self._build(cycles)
        end = self.end_of(cycles)
        if end not in self._tracks:
            self._tracks[end] = self._build(cycles)
        return self._tracks[end]

    def _build(self, cycles):
        # A jump of exactly 180 degrees goes one way or the other by the last
        # bit, and NumPy rounds its sines a little differently: ask the
        # original.
        known = {x: solver_wire_pose(pan, tilt, *self.yoke) for x, (
            _, _, pan, tilt) in zip(self.xs, self.poses.tolist())}
        track = build_pan_track(
            known.__getitem__, cycles, self.half,
            samples=1 if len(self.xs) == 1 else TRACK_SAMPLES)
        return (np.array(track.xs), np.stack([track.us, track.vs], axis=1),
                track.cyclic)


def _plain_tracks(xs, poses, ends, half):
    """(places, poses) of every row whose pan has no jump and stays inside
    the travel (None: it does not). There nothing but the placement in whole
    turns is left for build_pan_track to choose."""
    first, count = ends[:-1], np.diff(ends)
    steps = np.append(0.0, _wrap(np.diff(poses[:, 0])))
    steps[first] = 0.0
    curve = np.cumsum(steps)
    curve += np.repeat(poses[first, 0] - curve[first], count)
    low = np.minimum.reduceat(curve, first)
    high = np.maximum.reduceat(curve, first)
    plain = (count > 1) & (low >= -half) & (high <= half) & (
        np.maximum.reduceat(np.abs(steps), first) <= FREE_JUMP_DEGREES)
    turns = 360.0 * np.arange(-2, 3)
    fits = (low[:, None] + turns >= -half[:, None]) \
        & (high[:, None] + turns <= half[:, None])
    off = np.where(fits, np.round(np.abs(
        ((low + high) / 2.0)[:, None] + turns), 6), np.inf)
    curve += np.repeat(turns[off.argmin(axis=1)], count)
    placed = np.stack([curve, poses[:, 1]], axis=1)
    return [(xs[a:b], placed[a:b]) if good else None for a, b, good
            in zip(first.tolist(), ends[1:].tolist(), plain.tolist())]


def figures(rig, c, shapes, cycles):
    """The Figure of every row. ``cycles``: of its block."""
    count = len(cycles)
    span = np.minimum(np.maximum(0.0, cycles), 1.0)
    single = (shapes == SHAPES.index("static")) | (span <= 0.0)
    base = np.arange(TRACK_SAMPLES + 1)

    def sample(rows, xs):
        part = {k: v[rows] for k, v in c.items() if k != "on_plane"}
        part["on_plane"] = np.flatnonzero(part["flat"])
        dmx = movement_at(rig, part, xs,
                          shape_groups(shapes[rows], part))
        return np.concatenate([wire_pose(rig, part["lamp"], dmx), dmx],
                              axis=1)

    # The same places as _refined_samples, one depth after the other.
    owner = np.concatenate([np.repeat(np.flatnonzero(~single), len(base)),
                            np.flatnonzero(single)])
    xs = np.concatenate([
        (span[~single][:, None] * base / TRACK_SAMPLES).reshape(-1),
        np.zeros(single.sum())])
    poses = sample(owner, xs)
    order = np.lexsort((xs, owner))
    owner, xs, poses = owner[order], xs[order], poses[order]
    fresh = np.ones(max(len(xs) - 1, 0), bool)
    for _depth in range(TRACK_DEPTH):
        same = owner[1:] == owner[:-1]
        wide = np.abs(_wrap(poses[1:, 0] - poses[:-1, 0])) \
            > TRACK_STEP_DEGREES
        split = np.flatnonzero(same & wide & fresh)
        if not len(split):
            break
        middles = (xs[split] + xs[split + 1]) / 2.0
        new = sample(owner[split], middles)
        # Only halves of what was split may be split again.
        flags = np.zeros(len(xs), bool)
        flags[split] = True
        owner = np.insert(owner, split + 1, owner[split])
        xs = np.insert(xs, split + 1, middles)
        poses = np.insert(poses, split + 1, new, axis=0)
        left = np.insert(flags, split + 1, True)
        fresh = left[:-1]
    ends = np.searchsorted(owner, np.arange(count + 1))
    found = []
    tracks = _plain_tracks(xs, poses, ends, rig.ranges[c["lamp"], 0] / 2.0)
    for row, lamp in enumerate(c["lamp"].tolist()):
        a, b = ends[row], ends[row + 1]
        ranges = rig.ranges[lamp].tolist()
        found.append(Figure(
            xs[a:b].tolist(), poses[a:b], ranges[0] / 2.0,
            (tuple(rig.fine[lamp].tolist()), *ranges,
             bool(rig.flipped[lamp])), tracks[row]))
    return found
