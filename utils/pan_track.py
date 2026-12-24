# utils/pan_track.py
"""The yoke alias of a yoke-converted mover, chosen per movement block
(docs/yoke-export-parity-plan.md, Stage 3 and the tilt-flip alias of
2026-11-23).

A real yoke reaches most beam directions in more than one pose. With
more than 360 degrees of pan (540 on the Hero Spot 60) the pan has a
second value a full turn away; and every yoke reaches the same beam with
the pan turned half round and the tilt mirrored (pan +- 180, -tilt on
the real yoke's axes). The conversion to the real yoke
(utils/yoke.wire_pan_tilt) returns the principal pose, pan -180 to 180
with the tilt on one side, for every frame on its own: a figure crossing
the pan boundary swung the head a full turn mid-figure (244 times in the
reference project), and a figure passing near the pan axis swung the pan
half round with the tilt unchanged.

The fix keeps the pose continuous within one movement block, and the
choice is DETERMINISTIC FROM THE BLOCK, not from frame history, so the
.qxw export reproduces it per step:

1. A block's figure is periodic in its cycle position
   ``x = progress * total_cycles`` (every shape in
   effects.MOVEMENT_REGISTRY repeats once per cycle). The block's TRACK
   samples the figure over one cycle (or over the part of a cycle a
   short block covers), converted to the real yoke, and unwraps the
   pan into one continuous curve.
2. Where the beam passes the pan axis the principal pan jumps about 180
   degrees almost at once (the "half turn"). The track either takes the
   jump one way or the other round, or flips the tilt there (the pan
   carries on, the tilt crosses zero). It picks those choices, then the
   curve's placement among the aliases (steps of 180 degrees, an odd
   step being the flipped pose), so that the curve closes over a cycle,
   stays inside the yoke's pan travel and keeps no half turn it can
   avoid; a figure that needs none of that keeps the unflipped Stage 3
   track. Only where the beam passes the axis on the tilt-0 side can
   the tilt flip (FLIP_TILT_DEGREES).
3. Each frame (and each export step) then takes the pose nearest the
   track (pan and tilt) at its own cycle position (:func:`yoke_alias`,
   applied inside ``wire_pan_tilt``).

The beam direction never changes, only which of the equivalent poses
carries it; a stale or approximate track can therefore only cause a
swing, never a wrong aim. Producers without a block (the Live POSITION
pool, the pause look, the preflight) pass no reference and keep the
principal pose, as before.
"""

import bisect
import itertools
import math
from typing import Callable, Dict, NamedTuple, Optional, Tuple

import numpy as np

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
#: A free jump may flip the tilt only where the beam passes the pan
#: axis on the tilt-0 side: the two samples' tilts together at most
#: this far from 0 (degrees), so the flipped tilt crosses zero in one
#: small step. Near tilt 180 (the far end of the axis, inside the travel
#: of a head with more than 360 degrees of tilt) the mirrored tilt would
#: swing almost a full turn instead; there the jump stays a half turn.
FLIP_TILT_DEGREES = 90.0
#: At most this many free jumps are searched exhaustively (3**n
#: combinations: either way round, or the tilt flip); further ones keep
#: the shorter way round.
MAX_FREE_JUMPS = 7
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


class YokeReference(NamedTuple):
    """A movement block's pose at one instant on the real yoke's axes
    (degrees): what a frame's alias is chosen against."""
    pan: float
    tilt: float


def yoke_alias(pan_deg: float, tilt_deg: float, reference,
               half_pan: float, half_tilt: float) -> Tuple[float, float]:
    """The pose (pan, tilt) of the beam ``(pan_deg, tilt_deg)`` nearest
    ``reference`` (a :class:`YokeReference`), among its aliases inside
    the yoke's travel: the pan plus or minus whole turns with the same
    tilt, and the pan turned half round (plus or minus whole turns)
    with the tilt mirrored, all the same beam. Nearest by the distance
    in degrees over both axes; ties go to the unflipped pose, then to
    the pan nearer centre. A pose outside the tilt travel counts only
    when no pose fits it (the encoder then clamps, as before); the
    principal pose itself when no pan fits."""
    ref_pan, ref_tilt = reference
    candidates = []
    for flip in (False, True):
        tilt = -tilt_deg if flip else tilt_deg
        base = pan_deg + (180.0 if flip else 0.0)
        for k in (-2, -1, 0, 1, 2):
            pan = base + 360.0 * k
            if abs(pan) <= half_pan + 1e-9:
                candidates.append((pan, tilt, flip))
    inside = [c for c in candidates if abs(c[1]) <= half_tilt + 1e-9]
    pool = inside or candidates
    if not pool:
        return pan_deg, tilt_deg
    pan, tilt, _ = min(pool, key=lambda c: (
        (c[0] - ref_pan) ** 2 + (c[1] - ref_tilt) ** 2, c[2], abs(c[0])))
    return pan, tilt


class PanTrack(NamedTuple):
    """One block's unwrapped pose curve (degrees, already placed among
    the aliases) at cycle positions ``xs``: the pan ``us`` and the tilt
    ``vs`` (mirrored where the curve runs in the flipped pose).
    ``cyclic``: the figure completes a cycle, so positions are taken
    modulo 1."""
    xs: Tuple[float, ...]
    us: Tuple[float, ...]
    vs: Tuple[float, ...]
    cyclic: bool


def _refined_samples(principal_at: Callable[[float], Tuple[float, float]],
                     span: float, samples: int):
    """(x, (principal pan, tilt)) pairs over [0, span], bisected where
    the pan moves more than TRACK_STEP_DEGREES between neighbours."""
    if samples <= 1 or span <= 0.0:
        return [(0.0, tuple(principal_at(0.0)))]
    base = [(span * i / samples, None) for i in range(samples + 1)]
    base = [(x, tuple(principal_at(x))) for x, _ in base]
    out = [base[0]]

    def refine(a, ga, b, gb, depth):
        if (abs(_wrap(gb[0] - ga[0])) <= TRACK_STEP_DEGREES
                or depth >= TRACK_DEPTH):
            out.append((b, gb))
            return
        m = (a + b) / 2.0
        gm = tuple(principal_at(m))
        refine(a, ga, m, gm, depth + 1)
        refine(m, gm, b, gb, depth + 1)

    for (a, ga), (b, gb) in zip(base, base[1:]):
        refine(a, ga, b, gb, 0)
    return out


def _promising(options, segments, first: float, last: float, cyclic: bool,
               half_range: float) -> dict:
    """{choice: its ks} that build_pan_track has to rank: all that share the
    best of its first three criteria (net turns, travel outside the yoke, half
    turns kept). With seven jumps it would have 19683 to go through. The
    same operations as there, so the same numbers to the last bit.
    ``first``, ``last``: the ends of the curve."""
    counts = [len(o) for o in options]
    choices = np.indices(counts).reshape(len(counts), -1).T
    turns = np.zeros((len(choices), len(options) + 1))
    halves = np.zeros(len(choices), int)
    for n, opts in enumerate(options):
        turns[:, n + 1] = np.array([o for o, _ in opts])[choices[:, n]]
        halves += np.array([h for _, h in opts], int)[choices[:, n]]
    offsets = np.cumsum(turns, axis=1)      # multiples of 180: exact
    lows, highs = np.array(segments).T
    lo = (lows + offsets).min(axis=1)
    hi = (highs + offsets).max(axis=1)
    keep = np.arange(len(choices))
    if cyclic:
        net = np.abs(np.rint((last + offsets[:, -1] - first) / 180.0))
        keep = np.flatnonzero(net == net.min())
    shifts = 180.0 * np.arange(-4, 5)
    outside = (np.maximum(0.0, -half_range - (lo[keep, None] + shifts))
               + np.maximum(0.0, hi[keep, None] + shifts - half_range))
    least = round(float(outside.min()), 6)
    near, which = np.nonzero(outside <= outside.min() + 2e-6)
    same = np.array([round(v, 6) == least
                     for v in outside[near, which].tolist()])
    near, which = keep[near[same]], which[same]
    best = halves[near] == halves[near].min()
    found = {}
    for number, k in zip(near[best].tolist(), which[best].tolist()):
        found.setdefault(tuple(choices[number].tolist()), []).append(k - 4)
    return found


def build_pan_track(principal_at: Callable[[float], Tuple[float, float]],
                    total_cycles: float, half_range: float,
                    samples: int = TRACK_SAMPLES) -> PanTrack:
    """The pose track of one block's figure for one fixture.

    ``principal_at(x)`` is the principal wire pose (pan, tilt; degrees
    on the real yoke's axes) of the figure at cycle position ``x``;
    ``total_cycles`` the block's cycle count (at least 1: one cycle is
    sampled and the track is cyclic; less: the covered part, acyclic);
    ``half_range`` half the pan travel. ``samples`` 1 is a fixed aim.

    Each free jump (the beam passing the pan axis) is taken the short
    way, the long way, or with the tilt flipped (the pan carries on);
    the curve is then placed in steps of 180 degrees (an odd step is
    the flipped pose of the whole curve). Choice order, deterministic:
    a closed curve over a cycle (no net turn, half or full), the least
    pan travel outside the yoke, the fewest half turns kept; then a
    curve that never uses the flipped pose beats one that does, and
    among those the Stage 3 order holds (the smallest span, the middle
    nearest the yoke's centre), so a figure that fits unflipped keeps
    its Stage 3 track. Among curves that need the flipped pose: the
    fewest block ends (the start, and where the block stops: the end of
    the covered part, or ``total_cycles`` modulo 1) whose pan lies
    beyond the principal -180..180, then the fewest ends in a pose other
    than the principal one, then the middle nearest the centre, then the
    least of the cycle flipped. (The ends matter at the hand-over to the
    neighbour, the idle state or another block, which keeps the
    principal pose more often than not; the measured alternatives are
    in the plan's Status log, tilt-flip alias, 2026-11-23.)"""
    cyclic = total_cycles >= 1.0
    span = 1.0 if cyclic else max(0.0, total_cycles)
    points = _refined_samples(principal_at, span, samples)
    xs = tuple(x for x, _ in points)
    pans = [g[0] for _, g in points]
    tilts = [g[1] for _, g in points]
    deltas = [_wrap(b - a) for a, b in zip(pans, pans[1:])]
    free = [i for i, d in enumerate(deltas)
            if abs(d) > FREE_JUMP_DEGREES][:MAX_FREE_JUMPS]
    # The curve taking every jump the short way, cut into segments at
    # the free jumps: a choice at jump i shifts every later segment by
    # a multiple of 180 degrees, so each combination needs only the
    # segments' extremes and lengths.
    base = [pans[0]]
    for step in deltas:
        base.append(base[-1] + step)
    cuts = [0] + [i + 1 for i in free] + [len(base)]
    segments = [(min(base[a:b]), max(base[a:b])) for a, b in zip(cuts, cuts[1:])]
    # How much of the cycle each segment covers (half the interval to
    # each neighbour, so the lengths add up to the span).
    if len(xs) > 1:
        weights = [((xs[min(i + 1, len(xs) - 1)] - xs[max(i - 1, 0)]) / 2.0)
                   for i in range(len(xs))]
    else:
        weights = [1.0]
    seg_weight = [sum(weights[a:b]) for a, b in zip(cuts, cuts[1:])]
    # Per free jump: (offset of the later segments, half turn kept);
    # the tilt flip only where the tilt crosses zero there.
    options = []
    for i in free:
        turn = -360.0 if deltas[i] > 0 else 360.0
        opts = [(0.0, True), (turn, True)]
        if abs(tilts[i]) + abs(tilts[i + 1]) <= FLIP_TILT_DEGREES:
            opts.append((turn / 2.0, False))
        options.append(tuple(opts))
    # The block's last instant: the end of the covered part, or (a whole
    # number of cycles and more) where the last cycle stops.
    end_x = (total_cycles % 1.0) if cyclic else xs[-1]
    end_i = max(0, min(bisect.bisect_right(xs, end_x) - 1, len(xs) - 1))
    end_seg = bisect.bisect_right(cuts, end_i) - 1
    end_base = base[end_i]
    best = None
    if len(free) > 2:
        tries = _promising(options, segments, base[0], base[-1], cyclic,
                           half_range)
    else:
        tries = dict.fromkeys(itertools.product(
            *(range(len(o)) for o in options)), range(-4, 5))
    for choice, ks in tries.items():
        offsets = [0.0]
        halves = 0
        for opts, c in zip(options, choice):
            offset, half = opts[c]
            offsets.append(offsets[-1] + offset)
            halves += half
        lo = min(seg_lo + off for (seg_lo, _), off in zip(segments, offsets))
        hi = max(seg_hi + off for (_, seg_hi), off in zip(segments, offsets))
        mid = (lo + hi) / 2.0
        net_turns = (abs(round((base[-1] + offsets[-1] - base[0]) / 180.0))
                     if cyclic else 0)
        for k in ks:
            shift = 180.0 * k
            outside = (max(0.0, -half_range - (lo + shift))
                       + max(0.0, hi + shift - half_range))
            flipped = sum(w for w, off in zip(seg_weight, offsets)
                          if round((off + shift) / 180.0) % 2)
            if flipped > 0:
                # Only an option that uses the flipped pose is ranked by
                # its ends and centring here; one without it keeps the
                # Stage 3 ranking (all zero), so a figure that fits
                # unflipped keeps its Stage 3 track.
                u0 = base[0] + offsets[0] + shift
                u1 = end_base + offsets[end_seg] + shift
                start_flip = round((offsets[0] + shift) / 180.0) % 2
                end_flip = round((offsets[end_seg] + shift) / 180.0) % 2
                ends_off = int(abs(u0) > 180.0) + int(abs(u1) > 180.0)
                ends_other = (int(abs(u0) > 180.0 or start_flip)
                              + int(abs(u1) > 180.0 or end_flip))
                centring = round(abs(mid + shift), 6)
            else:
                ends_off = ends_other = 0
                centring = 0.0
            key = (net_turns, round(outside, 6), halves, ends_off,
                   ends_other, centring, round(flipped, 6),
                   round(hi - lo, 6), round(abs(mid + shift), 6), choice, k)
            if best is None or key < best[0]:
                best = (key, offsets, shift)
    _, offsets, shift = best
    curve, mirrored = [], []
    for j, (a, b) in enumerate(zip(cuts, cuts[1:])):
        sign = -1.0 if round((offsets[j] + shift) / 180.0) % 2 else 1.0
        curve.extend(u + offsets[j] + shift for u in base[a:b])
        mirrored.extend(sign * t for t in tilts[a:b])
    return PanTrack(xs, tuple(curve), tuple(mirrored), cyclic)


def track_reference(track: PanTrack, position: float) -> YokeReference:
    """The track's pose (degrees) at cycle position ``position``,
    interpolated between samples."""
    xs, us, vs = track.xs, track.us, track.vs
    if len(xs) == 1:
        return YokeReference(us[0], vs[0])
    x = position % 1.0 if track.cyclic else min(max(position, 0.0), xs[-1])
    i = bisect.bisect_right(xs, x) - 1
    i = max(0, min(i, len(xs) - 2))
    a, b = xs[i], xs[i + 1]
    weight = (x - a) / (b - a) if b > a else 0.0
    return YokeReference(us[i] + weight * (us[i + 1] - us[i]),
                         vs[i] + weight * (vs[i + 1] - vs[i]))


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
            (("cycle", round(total_cycles % 1.0, 9)) if total_cycles >= 1.0
             else float(total_cycles)),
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
                  principal_at: Callable[[float], Tuple[float, float]],
                  total_cycles: float, position: float, half_range: float,
                  static: bool = False) -> YokeReference:
        """The track's pose (degrees) at cycle ``position``, building
        and caching the track on first use. ``static``: the figure is a
        fixed aim, one sample is enough."""
        return track_reference(self.track(
            key, principal_at, total_cycles, half_range, static), position)

    def track(self, key: tuple,
              principal_at: Callable[[float], Tuple[float, float]],
              total_cycles: float, half_range: float,
              static: bool = False) -> PanTrack:
        """The track itself, for a caller that asks for many positions."""
        track = self._tracks.get(key)
        if track is None:
            if len(self._tracks) >= self._limit:
                self._tracks.clear()
            track = build_pan_track(principal_at, total_cycles, half_range,
                                    samples=1 if static else TRACK_SAMPLES)
            self._tracks[key] = track
        return track


def blend_references(layers) -> Optional[YokeReference]:
    """A movement crossfade's reference: the layers' references
    ``[(reference, weight)]`` (bottom up, :class:`YokeReference`)
    interpolated, pan and tilt alike, exactly like the solver pan and
    tilt they come with (DMXManager._apply_movement_layers,
    unified_sequence.build_blended_step). None when any layer has
    none."""
    out = None
    for reference, weight in layers:
        if reference is None:
            return None
        out = YokeReference(*reference) if out is None else YokeReference(
            out[0] * (1.0 - weight) + reference[0] * weight,
            out[1] * (1.0 - weight) + reference[1] * weight)
    return out


def cycle_position(progress: float, total_cycles: float) -> float:
    """A frame's cycle position, the track's abscissa."""
    return progress * total_cycles if math.isfinite(total_cycles) else 0.0
