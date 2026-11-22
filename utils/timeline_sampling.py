"""The one timeline sampler: which sublane blocks are active at a time,
with what weight, and how their channel values combine
(docs/timeline-ramps-plan.md D2-D5).

Native playback and the .qxw export both call this module (stages 2
and 3), so ramps, crossfades and overlaps resolve identically on both
sides by construction. Qt-free and pure: nothing here reads a clock,
the DMX buffers or the config beyond the blocks it is handed.

The model, in one paragraph: at time ``t`` the active blocks of one
LANE SUBLANE (one sublane type across every envelope of a lane) are
stacked by ``start_time``, ties broken by lane iteration order (later
wins). The fold starts EMPTY and each block, bottom up, replaces the
running result with ``blend(under, own, w)``, where ``w`` is the
block's ramp weight. With no ramps every weight is 1, so the latest
start wins while it is active and the block below resumes when it ends
(the legacy overlap rule, D5).

Crossfade (D4): a block flagged ``crossfade`` that overlaps the HEAD of
an earlier block (the predecessor starts before it and ends inside it)
uses the overlap length as its ramp in, and the predecessor's own ramp
out is disregarded, so the two never double dip. Containment (the
earlier block ends at or after the later one) is never a crossfade:
the inner block's own ramps fade it over the outer one and back.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

# Channel classes (D2). How a channel blends a block over the result
# beneath it at weight w.
SCALE = "scale"   # under*(1-w) + own*w; an empty under counts as 0
LERP = "lerp"     # under*(1-w) + own*w; an empty under means own
SNAP = "snap"     # own if w >= 0.5 else under; an empty under means own

#: Channel KIND -> class. Callers map their DMX channels to kinds (the
#: same kinds on the native and the export side) and pass the derived
#: per-channel table to blend_channels / fold_contributions. 16-bit
#: pan/tilt are blended as ONE combined value (coarse * 256 + fine) by
#: the caller, then split again. Unknown kinds fall back to SNAP: a
#: discrete channel must never be smeared.
CHANNEL_CLASSES: Dict[str, str] = {
    # intensity
    "dimmer": SCALE,
    "segment_dimmer": SCALE,
    "master": SCALE,            # the master on colour-segmented bars
    "segment_factor": SCALE,    # pixel-bar segment factors
    # additive emitters: a lone colour block fades in from black
    "red": SCALE, "green": SCALE, "blue": SCALE, "white": SCALE,
    "amber": SCALE, "uv": SCALE, "lime": SCALE,
    # continuous positions and optics
    "pan": LERP, "tilt": LERP,
    "focus": LERP, "zoom": LERP, "iris": LERP,
    # subtractive mixing: scaling CMY to 0 would fade to WHITE
    "cyan": LERP, "magenta": LERP, "yellow": LERP,
    # discrete
    "colour_wheel": SNAP, "gobo": SNAP, "gobo_rotation": SNAP,
    "prism": SNAP, "prism_rotation": SNAP,
    "shutter": SNAP, "strobe": SNAP, "pan_tilt_speed": SNAP,
}

DEFAULT_CLASS = SNAP

#: Sublane list attribute -> the sublane type name used in reports.
SUBLANE_ATTRS: Dict[str, str] = {
    "dimmer_blocks": "dimmer",
    "colour_blocks": "colour",
    "movement_blocks": "movement",
    "special_blocks": "special",
}

# Overlap kinds (find_overlaps).
CROSSFADE = "crossfade"   # flagged head overlap: fades by the overlap
CONTAINED = "contained"   # the later block lies inside the earlier one
HARD_CUT = "hard_cut"     # unflagged head overlap: the legacy rule cuts
LEGACY = "legacy"         # census key: overlaps that need_attention

_EPS = 1e-9


# -- numbers ----------------------------------------------------------------

def round_half_up(value: float) -> int:
    """Round to the nearest int, halves up (0.5 -> 1, 2.5 -> 3). The fold
    rounds ONCE at the end with this; an int comes back unchanged."""
    if isinstance(value, int):
        return value
    return int(math.floor(value + 0.5))


def clamp_ramps(ramp_in: float, ramp_out: float,
                duration: float) -> Tuple[float, float]:
    """Effective ramp lengths for a block of ``duration`` seconds:
    negatives count as 0, and when the two ramps together exceed the
    duration both scale down proportionally (the file keeps what was
    written, D3)."""
    ramp_in = max(0.0, float(ramp_in or 0.0))
    ramp_out = max(0.0, float(ramp_out or 0.0))
    if duration <= 0:
        return 0.0, 0.0
    total = ramp_in + ramp_out
    if total > duration:
        factor = duration / total
        ramp_in *= factor
        ramp_out *= factor
    return ramp_in, ramp_out


def block_ramps(block) -> Tuple[float, float]:
    """(ramp_in, ramp_out) as stored; 0 for block types without ramps
    (movement and special, D3)."""
    return (float(getattr(block, "ramp_in", 0.0) or 0.0),
            float(getattr(block, "ramp_out", 0.0) or 0.0))


def ramp_weight(block, t: float, ramp_in: Optional[float] = None,
                ramp_out: Optional[float] = None) -> float:
    """The block's weight at ``t``: 0 outside ``[start, end)``, 1 in its
    flat part, linear inside a ramp, the smaller of the two where ramp
    in and ramp out overlap. ``ramp_in`` / ``ramp_out`` override the
    stored ramps (the crossfade path); either way they are clamped to
    the block's duration first."""
    start, end = block.start_time, block.end_time
    if not (start <= t < end):
        return 0.0
    stored_in, stored_out = block_ramps(block)
    r_in, r_out = clamp_ramps(stored_in if ramp_in is None else ramp_in,
                              stored_out if ramp_out is None else ramp_out,
                              end - start)
    weight = 1.0
    if r_in > 0 and t - start < r_in:
        weight = min(weight, (t - start) / r_in)
    if r_out > 0 and end - t < r_out:
        weight = min(weight, (end - t) / r_out)
    return max(0.0, min(1.0, weight))


# -- stacking ---------------------------------------------------------------

def lane_sublane_blocks(lane, attr: str) -> List:
    """One sublane type across every envelope of a lane, in lane
    iteration order (envelope index, then sublane list index): the
    order the tie break uses."""
    return [sub for envelope in lane.light_blocks
            for sub in getattr(envelope, attr, [])]


def stack_order(blocks: Sequence) -> List[int]:
    """Indices of ``blocks`` bottom up: by start time, ties by list
    position (later is above)."""
    return sorted(range(len(blocks)),
                  key=lambda i: (blocks[i].start_time, i))


@dataclass
class _Entry:
    block: object
    ramp_in: float
    ramp_out: float


class LaneSublanePlan:
    """The time-independent half of the resolve for one lane sublane:
    the stack order and every block's effective ramps (crossfades
    applied). Build once per edit, resolve per frame; resolve_lane_sublane
    builds a throwaway one when none is given."""

    def __init__(self, blocks: Sequence):
        self.blocks = list(blocks)
        order = stack_order(self.blocks)
        ordered = [self.blocks[i] for i in order]
        entries = []
        for block in ordered:
            r_in, r_out = block_ramps(block)
            entries.append(_Entry(block, r_in, r_out))
        for pos, entry in enumerate(entries):
            block = entry.block
            if not getattr(block, "crossfade", False):
                continue
            pred_pos = _crossfade_predecessor_pos(ordered, pos)
            if pred_pos is None:
                continue                    # inert flag: own ramps apply
            pred = ordered[pred_pos]
            overlap = pred.end_time - block.start_time
            duration = block.end_time - block.start_time
            entry.ramp_in = overlap
            # The crossfade is fixed by the overlap; the own ramp out
            # gets what is left (never the proportional scale-down,
            # which would shorten the crossfade).
            entry.ramp_out = min(entry.ramp_out, max(0.0, duration - overlap))
            entries[pred_pos].ramp_out = 0.0    # no double dip
        self.entries = entries

    def resolve(self, t: float) -> List[Tuple[object, float]]:
        """[(block, weight)] of the blocks active at ``t``, bottom up."""
        result = []
        for entry in self.entries:
            block = entry.block
            if block.start_time > t:
                break                       # sorted by start: none later
            if t < block.end_time:
                result.append((block, ramp_weight(block, t, entry.ramp_in,
                                                  entry.ramp_out)))
        return result


def _crossfade_predecessor_pos(ordered: Sequence, pos: int) -> Optional[int]:
    """Stack position of the block the crossfade block at ``pos`` fades
    over: the topmost block below it whose end is after its start, if
    that block starts strictly earlier and ends strictly inside it (a
    head overlap). Containment or a shared start is no crossfade."""
    block = ordered[pos]
    for below in range(pos - 1, -1, -1):
        candidate = ordered[below]
        if candidate.end_time > block.start_time + _EPS:
            if (candidate.start_time < block.start_time - _EPS
                    and candidate.end_time < block.end_time - _EPS):
                return below
            return None
    return None


def crossfade_predecessor(blocks: Sequence, block) -> Optional[object]:
    """The block ``block`` crossfades over (None when its flag is inert
    or unset): see _crossfade_predecessor_pos."""
    if not getattr(block, "crossfade", False):
        return None
    ordered = [blocks[i] for i in stack_order(blocks)]
    for pos, candidate in enumerate(ordered):
        if candidate is block:
            pred = _crossfade_predecessor_pos(ordered, pos)
            return None if pred is None else ordered[pred]
    return None


def resolve_lane_sublane(blocks: Sequence, t: float,
                         plan: Optional[LaneSublanePlan] = None
                         ) -> List[Tuple[object, float]]:
    """The active blocks of one lane sublane at ``t`` with their
    weights, bottom up (fold order). ``blocks`` in lane iteration order
    (lane_sublane_blocks); ``plan`` reuses a prebuilt LaneSublanePlan."""
    if plan is None:
        plan = LaneSublanePlan(blocks)
    return plan.resolve(t)


def visible_layers(resolved: Sequence[Tuple[object, float]]
                   ) -> List[Tuple[object, float]]:
    """``resolved`` (bottom up) without the layers a full-weight layer
    hides: everything below the topmost layer at weight 1 is dropped.
    The fold over the full stack gives that layer's own values on every
    channel it writes; the trim leaves the channels only the hidden
    layers write UNWRITTEN instead of the fold's SCALE zero, so the
    legacy overlap rule reproduces the single-block frame exactly,
    claim mask included (D10)."""
    for pos in range(len(resolved) - 1, -1, -1):
        if resolved[pos][1] >= 1.0:
            return list(resolved[pos:])
    return list(resolved)


def active_layers(blocks: Sequence, t: float,
                  plan: Optional[LaneSublanePlan] = None
                  ) -> List[Tuple[object, float]]:
    """The layers a renderer applies at ``t`` for one lane sublane
    (``blocks`` in lane iteration order): resolve_lane_sublane followed
    by visible_layers. FAST PATH, the common case: when exactly one
    block is active and it has no ramps and no crossfade flag, the
    answer is that block at weight 1 without sorting the lane (a lone
    unramped block can neither crossfade nor be a crossfade's
    predecessor that matters, so the plan would say the same)."""
    active = [b for b in blocks if b.start_time <= t < b.end_time]
    if not active:
        return []
    if len(active) == 1:
        only = active[0]
        if (not getattr(only, "crossfade", False)
                and block_ramps(only) == (0.0, 0.0)):
            return [(only, 1.0)]
    return visible_layers(resolve_lane_sublane(blocks, t, plan))


# -- blending ---------------------------------------------------------------

def blend_channels(under: Optional[Mapping], own: Mapping, w: float,
                   classes: Optional[Mapping] = None,
                   default: str = DEFAULT_CLASS) -> Dict:
    """One fold step: ``own`` (one block's channel values) over
    ``under`` (the running result, None or empty when nothing is
    beneath) at weight ``w``. ``classes`` maps a channel key to SCALE /
    LERP / SNAP (missing keys get ``default``). Returns floats; round
    once at the end (fold_contributions).

    A channel only ``under`` has is treated as the block writing
    nothing there: SCALE fades it toward 0 (own counts as 0), LERP and
    SNAP keep ``under`` below the halfway weight and drop the channel
    from there on (there is no endpoint to interpolate to)."""
    classes = classes or {}
    under = under or {}
    out: Dict = {}
    for key, value in own.items():
        cls = classes.get(key, default)
        below = under.get(key)
        if cls == SNAP:
            out[key] = value if (below is None or w >= 0.5) else below
        elif below is None:
            out[key] = value * w if cls == SCALE else value
        else:
            out[key] = below * (1.0 - w) + value * w
    for key, below in under.items():
        if key in own:
            continue
        cls = classes.get(key, default)
        if cls == SCALE:
            out[key] = below * (1.0 - w)
        elif w < 0.5:
            out[key] = below
    return out


def fold_contributions(contributions: Iterable[Tuple[Mapping, float]],
                       classes: Optional[Mapping] = None,
                       default: str = DEFAULT_CLASS) -> Dict:
    """Fold ``[(channel values, weight)]`` bottom up from EMPTY and round
    once, half up. A single block at weight 1 returns its ints
    unchanged (the byte-identity argument for shows without ramps)."""
    result: Optional[Dict] = None
    for values, w in contributions:
        result = blend_channels(result, values, w, classes, default)
    return {key: round_half_up(value) for key, value in (result or {}).items()}


def class_table(channel_kinds: Mapping) -> Dict:
    """Channel key -> class, from a channel key -> kind mapping."""
    return {key: CHANNEL_CLASSES.get(kind, DEFAULT_CLASS)
            for key, kind in channel_kinds.items()}


# -- overlap detection ------------------------------------------------------

@dataclass
class Overlap:
    lower: object         # the earlier-starting (or tie-earlier) block
    upper: object         # the block stacked above it
    start: float
    end: float
    kind: str             # CROSSFADE / CONTAINED / HARD_CUT


def find_overlaps(blocks: Sequence) -> List[Overlap]:
    """Every pair of blocks of one lane sublane whose intervals overlap
    by a positive length (touching blocks never overlap), classified:
    CONTAINED when the lower block ends at or after the upper one,
    CROSSFADE for a flagged head overlap, HARD_CUT for an unflagged
    one. O(n log n + overlaps)."""
    ordered = [blocks[i] for i in stack_order(blocks)]
    found = []
    for i, lower in enumerate(ordered):
        for upper in ordered[i + 1:]:
            if upper.start_time >= lower.end_time - _EPS:
                break
            end = min(lower.end_time, upper.end_time)
            if end - upper.start_time <= _EPS:
                continue
            if lower.end_time >= upper.end_time - _EPS:
                kind = CONTAINED
            elif getattr(upper, "crossfade", False):
                kind = CROSSFADE
            else:
                kind = HARD_CUT
            found.append(Overlap(lower, upper, upper.start_time, end, kind))
    return found


def is_faded_insert(overlap: Overlap) -> bool:
    """A block inside another that fades in or out (D4's hit over a
    wash): v1.7 authoring, shown by its fade triangles."""
    return (overlap.kind == CONTAINED
            and block_ramps(overlap.upper) != (0.0, 0.0))


def needs_attention(overlap: Overlap) -> bool:
    """The ONE rule for an overlap that no v1.7 authoring covers (a hard
    cut, or an unramped block inside another): the load warning, the
    census and the timeline's red hatch all follow it."""
    return overlap.kind != CROSSFADE and not is_faded_insert(overlap)


def legacy_overlaps(blocks: Sequence) -> List[Overlap]:
    """The overlaps no crossfade flag or fade covers (D5: they follow
    the latest-start-wins rule and changed meaning in v1.7)."""
    return [o for o in find_overlaps(blocks) if needs_attention(o)]


def song_overlap_census(song) -> Dict[str, int]:
    """Counts over one song's timeline: overlap kinds across every lane
    sublane, plus ``envelopes`` (overlapping envelope pairs in a lane)
    and ``touching`` (blocks that end exactly where another starts);
    ``legacy`` counts the overlaps that need_attention (a faded insert
    is CONTAINED but not legacy)."""
    counts = {CROSSFADE: 0, CONTAINED: 0, HARD_CUT: 0, LEGACY: 0,
              "envelopes": 0, "touching": 0, "blocks": 0}
    timeline = getattr(song, "timeline_data", None)
    for lane in (timeline.lanes if timeline else []):
        envelopes = sorted(lane.light_blocks, key=lambda e: e.start_time)
        for i, env in enumerate(envelopes):
            for other in envelopes[i + 1:]:
                if other.start_time >= env.end_time - _EPS:
                    break
                if min(env.end_time, other.end_time) - other.start_time > _EPS:
                    counts["envelopes"] += 1
        for attr in SUBLANE_ATTRS:
            blocks = lane_sublane_blocks(lane, attr)
            counts["blocks"] += len(blocks)
            for overlap in find_overlaps(blocks):
                counts[overlap.kind] += 1
                if needs_attention(overlap):
                    counts[LEGACY] += 1
            ends: Dict[float, int] = {}
            for block in blocks:
                key = round(block.end_time, 6)
                ends[key] = ends.get(key, 0) + 1
            for block in blocks:
                start = round(block.start_time, 6)
                touching = ends.get(start, 0)
                if round(block.end_time, 6) == start:
                    touching -= 1           # a zero-length block
                counts["touching"] += touching
    return counts


def legacy_overlap_count(song) -> int:
    """Same-sublane overlaps of a song that no crossfade flag or fade
    covers (needs_attention)."""
    return song_overlap_census(song)[LEGACY]
