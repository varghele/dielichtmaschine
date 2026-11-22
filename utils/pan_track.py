# utils/pan_track.py
"""The pan alias of a yoke-converted mover, chosen per movement block
(docs/yoke-export-parity-plan.md, Stage 3).

A real yoke with more than 360 degrees of pan (540 on the Hero Spot 60)
reaches most beam directions at two pan values 360 degrees apart. The
conversion to the real yoke (utils/yoke.wire_pan_tilt) used to return
the principal value, -180 to 180, for every frame on its own: a figure
crossing that boundary swung the head a full turn mid-figure (244 times
in the reference project).

The fix keeps the alias continuous within one movement block, and the
choice is DETERMINISTIC FROM THE BLOCK, not from frame history, so the
.qxw export reproduces it per step:

1. A block's figure is periodic in its cycle position
   ``x = progress * total_cycles`` (every shape in
   effects.MOVEMENT_REGISTRY repeats once per cycle). The block's PAN
   TRACK samples the figure over one cycle (or over the part of a
   cycle a short block covers), converted to the real yoke, and
   unwraps the pan into one continuous curve.
2. Where the beam passes the pan axis the pan swings about 180 degrees
   almost at once (the "half turn"); its direction is a free choice.
   The track picks those directions, then the curve's placement among
   the 360 degree aliases, so that the curve closes over a cycle and
   stays inside the yoke's travel.
3. Each frame (and each export step) then takes the alias of its pan
   nearest the track at its own cycle position (:func:`pan_alias`,
   applied inside ``wire_pan_tilt``).

The beam direction never changes, only which of the equivalent pan
values carries it; a stale or approximate track can therefore only
cause a swing, never a wrong aim. Producers without a block (the Live
POSITION pool, the pause look, the preflight) pass no reference and
keep the principal value, as before.
"""

import bisect
import itertools
import math
from typing import Callable, Dict, NamedTuple, Optional, Tuple

#: Samples per cycle before refinement.
TRACK_SAMPLES = 32
#: A sample interval whose pan moves more than this (degrees) is
#: bisected, so the track follows fast pan swings.
TRACK_STEP_DEGREES = 30.0
#: Bisection depth limit (32 * 2**6 samples per cycle at most).
TRACK_DEPTH = 6
#: A pan jump still larger than this after refinement is the beam
#: passing (practically) through the pan axis: its direction is free.
FREE_JUMP_DEGREES = 90.0
#: At most this many free jumps are searched exhaustively (2**n
#: combinations); further ones keep the shorter way round.
MAX_FREE_JUMPS = 10
#: Tracks kept per cache before it is emptied.
CACHE_LIMIT = 4096


def _wrap(delta: float) -> float:
    """``delta`` folded into [-180, 180)."""
    return (delta + 180.0) % 360.0 - 180.0


def pan_alias(pan_deg: float, reference: float, half_range: float) -> float:
    """The alias of ``pan_deg`` (plus or minus whole turns) nearest
    ``reference`` among those inside the yoke's travel
    (``half_range`` either side of centre); ties go to the one nearer
    centre. ``pan_deg`` itself when no alias fits (a pan range under
    360 degrees), so the encoder clamps it as before."""
    candidates = [pan_deg + 360.0 * k for k in (-2, -1, 0, 1, 2)
                  if abs(pan_deg + 360.0 * k) <= half_range + 1e-9]
    if not candidates:
        return pan_deg
    return min(candidates, key=lambda v: (abs(v - reference), abs(v)))


class PanTrack(NamedTuple):
    """One block's unwrapped pan curve (degrees, already placed among
    the aliases) at cycle positions ``xs``. ``cyclic``: the figure
    completes a cycle, so positions are taken modulo 1."""
    xs: Tuple[float, ...]
    us: Tuple[float, ...]
    cyclic: bool


def _refined_samples(principal_at: Callable[[float], float],
                     span: float, samples: int):
    """(x, principal pan) pairs over [0, span], bisected where the pan
    moves more than TRACK_STEP_DEGREES between neighbours."""
    if samples <= 1 or span <= 0.0:
        return [(0.0, principal_at(0.0))]
    base = [(span * i / samples, None) for i in range(samples + 1)]
    base = [(x, principal_at(x)) for x, _ in base]
    out = [base[0]]

    def refine(a, ga, b, gb, depth):
        if abs(_wrap(gb - ga)) <= TRACK_STEP_DEGREES or depth >= TRACK_DEPTH:
            out.append((b, gb))
            return
        m = (a + b) / 2.0
        gm = principal_at(m)
        refine(a, ga, m, gm, depth + 1)
        refine(m, gm, b, gb, depth + 1)

    for (a, ga), (b, gb) in zip(base, base[1:]):
        refine(a, ga, b, gb, 0)
    return out


def build_pan_track(principal_at: Callable[[float], float],
                    total_cycles: float, half_range: float,
                    samples: int = TRACK_SAMPLES) -> PanTrack:
    """The pan track of one block's figure for one fixture.

    ``principal_at(x)`` is the principal wire pan (degrees) of the
    figure at cycle position ``x``; ``total_cycles`` the block's cycle
    count (at least 1: one cycle is sampled and the track is cyclic;
    less: the covered part, acyclic). ``samples`` 1 is a fixed aim.

    Choice order, deterministic: a closed curve over a cycle (no net
    turn), then the least travel outside the yoke, then the smallest
    span, then the placement whose middle is nearest the yoke's centre.
    (Preferring ends inside the principal window, or the least time
    outside it, put more full turns at block entries and exits across
    the demos; see the plan's Status log, Stage 3.)"""
    cyclic = total_cycles >= 1.0
    span = 1.0 if cyclic else max(0.0, total_cycles)
    points = _refined_samples(principal_at, span, samples)
    xs = tuple(x for x, _ in points)
    deltas = [_wrap(gb - ga) for (_, ga), (_, gb) in zip(points, points[1:])]
    free = [i for i, d in enumerate(deltas)
            if abs(d) > FREE_JUMP_DEGREES][:MAX_FREE_JUMPS]
    # The curve taking every jump the short way, cut into segments at
    # the free jumps: flipping jump i shifts every later segment by a
    # whole turn, so each combination needs only the segments' extremes.
    base = [points[0][1]]
    for step in deltas:
        base.append(base[-1] + step)
    cuts = [0] + [i + 1 for i in free] + [len(base)]
    segments = [(min(base[a:b]), max(base[a:b])) for a, b in zip(cuts, cuts[1:])]
    turns = [(-360.0 if deltas[i] > 0 else 360.0) for i in free]
    best = None
    for flips in itertools.product((False, True), repeat=len(free)):
        offsets = [0.0]
        for turn, flip in zip(turns, flips):
            offsets.append(offsets[-1] + (turn if flip else 0.0))
        lo = min(seg_lo + off for (seg_lo, _), off in zip(segments, offsets))
        hi = max(seg_hi + off for (_, seg_hi), off in zip(segments, offsets))
        mid = (lo + hi) / 2.0
        net_turns = (abs(round((base[-1] + offsets[-1] - base[0]) / 360.0))
                     if cyclic else 0)
        for k in (-2, -1, 0, 1, 2):
            shift = 360.0 * k
            outside = (max(0.0, -half_range - (lo + shift))
                       + max(0.0, hi + shift - half_range))
            key = (net_turns, round(outside, 6), round(hi - lo, 6),
                   round(abs(mid + shift), 6), flips, k)
            if best is None or key < best[0]:
                best = (key, offsets, shift)
    _, offsets, shift = best
    curve = []
    for j, (a, b) in enumerate(zip(cuts, cuts[1:])):
        curve.extend(u + offsets[j] + shift for u in base[a:b])
    return PanTrack(xs, tuple(curve), cyclic)


def track_reference(track: PanTrack, position: float) -> float:
    """The track's pan (degrees) at cycle position ``position``,
    interpolated between samples."""
    xs, us = track.xs, track.us
    if len(xs) == 1:
        return us[0]
    x = position % 1.0 if track.cyclic else min(max(position, 0.0), xs[-1])
    i = bisect.bisect_right(xs, x) - 1
    i = max(0, min(i, len(xs) - 2))
    a, b = xs[i], xs[i + 1]
    weight = (x - a) / (b - a) if b > a else 0.0
    return us[i] + weight * (us[i + 1] - us[i])


def figure_key(block, fixture, config, fixture_index: int,
               total_fixtures: int, total_cycles: float, plane,
               wire: tuple) -> tuple:
    """Everything a block's pan track depends on, as a cache key: the
    figure's fields, the fixture's place and orientation (from its
    primary group, as the aim reads them), the target's position, the
    cycle coverage and the wire parameters (``wire``: ranges, posture,
    which axes have a fine channel). Content, not identity, so equal
    figures share a track and an edit during playback builds a new
    one."""
    from config.models import primary_group
    group = primary_group(config, fixture) if config is not None else None
    spot = None
    name = getattr(block, "target_spot_name", None)
    if name and config is not None and hasattr(config, "spots"):
        found = config.spots.get(name)
        if found is not None:
            spot = (found.x, found.y, found.z)
    point = getattr(block, "target_point", None)
    plane_key = None
    if plane is not None:
        plane_key = tuple(tuple(float(v) for v in vec)
                          for vec in (plane.point, plane.u_axis,
                                      plane.v_axis))
    return (fixture.name, fixture.x, fixture.y,
            fixture.get_effective_z(group),
            tuple(fixture.get_effective_orientation(group)),
            fixture_index, total_fixtures,
            block.effect_type, block.pan, block.tilt,
            block.pan_min, block.pan_max, block.tilt_min, block.tilt_max,
            block.pan_amplitude, block.tilt_amplitude,
            block.lissajous_ratio, block.phase_offset_enabled,
            block.phase_offset_degrees, name, spot,
            getattr(block, "target_plane_name", None), plane_key,
            tuple(point) if point else None,
            "cycle" if total_cycles >= 1.0 else float(total_cycles),
            wire)


class PanTrackCache:
    """Pan tracks by :func:`figure_key`. Native playback keeps one per
    DMXManager, the export one per process; both build every track
    through :func:`build_pan_track`."""

    def __init__(self, limit: int = CACHE_LIMIT):
        self._tracks: Dict[tuple, PanTrack] = {}
        self._limit = limit

    def clear(self) -> None:
        self._tracks.clear()

    def __len__(self) -> int:
        return len(self._tracks)

    def reference(self, key: tuple,
                  principal_at: Callable[[float], float],
                  total_cycles: float, position: float, half_range: float,
                  static: bool = False) -> float:
        """The track reference (degrees) at cycle ``position``, building
        and caching the track on first use. ``static``: the figure is a
        fixed aim, one sample is enough."""
        track = self._tracks.get(key)
        if track is None:
            if len(self._tracks) >= self._limit:
                self._tracks.clear()
            track = build_pan_track(principal_at, total_cycles, half_range,
                                    samples=1 if static else TRACK_SAMPLES)
            self._tracks[key] = track
        return track_reference(track, position)


def blend_references(layers) -> Optional[float]:
    """A movement crossfade's reference: the layers' references
    ``[(reference, weight)]`` (bottom up) interpolated exactly like the
    solver pan they come with (DMXManager._apply_movement_layers,
    unified_sequence.build_blended_step). None when any layer has
    none."""
    out = None
    for reference, weight in layers:
        if reference is None:
            return None
        out = reference if out is None else (
            out * (1.0 - weight) + reference * weight)
    return out


def cycle_position(progress: float, total_cycles: float) -> float:
    """A frame's cycle position, the track's abscissa."""
    return progress * total_cycles if math.isfinite(total_cycles) else 0.0
