"""Lossless linear collapse of sampled QLC+ Sequence steps
(docs/timeline-ramps-plan.md D6, D11).

A ramped or crossfaded stretch of the timeline is exported as SAMPLED
steps (FadeIn 0, one hold each, values exactly what native playback
outputs at the step's start). Where every channel moves on a straight
line, QLC+ can play the same thing from ONE step with a FadeIn: a
step fades linearly from the output just before it to its own values
over FadeIn ms, then holds them for Hold ms (step duration = FadeIn +
Hold). This module replaces such runs by fades.

Rules, all checked on the actual sampled values, so a collapse never
changes what plays at a sample instant by more than ``tolerance``:

- Only PIECES are candidates: the stretch between two consecutive cut
  points (block starts and ends, ramp region edges) that lies inside a
  ramp region. Content outside ramp regions (strobe, pulse, shapes on
  the base grid) is never touched, and a piece collapses only as a
  WHOLE, so an animated effect under a ramp (not affine across the
  piece) keeps its samples. Consecutive pieces on one line merge.
- A run of steps ``r..j`` (at least three samples) becomes one step at
  ``S_r`` with ``FadeIn = S_j - S_r``, ``Hold = 0`` and step ``j``'s
  values; step ``j`` itself stays (merge_identical_steps folds it into
  the fade's hold afterwards). The fade starts from the output before
  ``S_r``: the previous emitted step's values. Every sample ``m`` in
  the run must lie within ``tolerance`` of that line, which includes
  continuity at ``S_r``.
- A channel listed in ``hold_keys`` must hold ONE value across the
  whole run, the output before it included. The export lists the fine
  pan/tilt channels there (docs/yoke-export-parity-plan.md): QLC+ fades
  coarse and fine as separate channels, so a fade in which a fine byte
  moves is not the 16-bit line it samples on, whatever the samples
  say. The fine byte stays sampled.
- At the very first step of a sequence the output before it is not
  known (QLC+ fades a starting sequence from whatever is on the wire).
  A run may start there only when ``allow_dark_start`` says every
  channel of the track starts from 0 in QLC+ (intensity channels only,
  no LTP channel), and the first sample is dark.

Absent channels are 0 (QLC+'s loader, see step_compaction), so the
collapse works on the compacted text and zero-skip does not interfere:
a fade from 0 whose first step dropped the zero is still a fade from 0.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Dict, List, Optional, Sequence, Set, Tuple

Values = Dict[Tuple[int, int], int]

#: Largest distance (DMX values) between a sample and the fade line.
TOLERANCE = 1.0


def parse_step_values(text: Optional[str]) -> Values:
    """Step text ``"fid:ch,v,ch,v:fid:..."`` -> {(fid, ch): v}. The
    first occurrence of a channel wins (the export never relies on a
    duplicate); absent channels are 0 by convention."""
    out: Values = {}
    tokens = text.split(":") if text else []
    for i in range(0, len(tokens) - 1, 2):
        fixture_id = int(tokens[i])
        pairs = tokens[i + 1].split(",") if tokens[i + 1] else []
        for j in range(0, len(pairs) - 1, 2):
            out.setdefault((fixture_id, int(pairs[j])), int(pairs[j + 1]))
    return out


def step_duration(step: ET.Element) -> int:
    return int(step.get("FadeIn", "0")) + int(step.get("Hold", "0"))


def playback_values_at(steps: Sequence[ET.Element], start_ms: int,
                       t_ms: float, before: Optional[Values] = None
                       ) -> Values:
    """What a QLC+ Sequence of ``steps`` started at ``start_ms`` outputs
    at ``t_ms``: inside a step's FadeIn a linear blend from the
    previous output to its values, then its values. ``before`` is the
    output before the sequence (default: dark). This is the playback
    model the collapse relies on; the parity tests use it."""
    previous: Values = dict(before or {})
    at = start_ms
    for step in steps:
        fade = int(step.get("FadeIn", "0"))
        hold = int(step.get("Hold", "0"))
        values = parse_step_values(step.text)
        if t_ms < at + fade + hold:
            if fade > 0 and t_ms < at + fade:
                frac = max(0.0, (t_ms - at) / fade)
                keys = set(previous) | set(values)
                return {k: previous.get(k, 0) * (1.0 - frac)
                        + values.get(k, 0) * frac for k in keys}
            return values
        previous = values
        at += fade + hold
    return previous


def _on_line(origin: Values, origin_ms: int, target: Values, target_ms: int,
             samples: Sequence[Tuple[int, Values]], tolerance: float) -> bool:
    span = target_ms - origin_ms
    if span <= 0:
        return False
    keys = set(origin) | set(target)
    for _, values in samples:
        keys.update(values)
    for at, values in samples:
        frac = (at - origin_ms) / span
        for key in keys:
            a = origin.get(key, 0)
            line = a + (target.get(key, 0) - a) * frac
            if abs(line - values.get(key, 0)) > tolerance + 1e-6:
                return False
    return True


def _holds(origin: Values, samples: Sequence[Tuple[int, Values]],
           hold_keys: Optional[Set[Tuple[int, int]]]) -> bool:
    """True when every key of ``hold_keys`` keeps the origin's value at
    every sample (absent = 0)."""
    for key in hold_keys or ():
        value = origin.get(key, 0)
        if any(values.get(key, 0) != value for _, values in samples):
            return False
    return True


def collapse_linear_runs(steps: Sequence[ET.Element], times_ms: Sequence[int],
                         cut_points_ms: Sequence[int],
                         regions_ms: Sequence[Tuple[int, int]],
                         allow_dark_start: bool = False,
                         tolerance: float = TOLERANCE,
                         hold_keys: Optional[Set[Tuple[int, int]]] = None
                         ) -> List[ET.Element]:
    """Collapse the linear pieces of a SAMPLED step list (all FadeIn 0,
    ``times_ms[i]`` the start of ``steps[i]``) into fade steps; see the
    module docstring. Returns a new list (Numbers are renumbered by
    merge_identical_steps, which runs next)."""
    n = len(steps)
    if n < 3 or not regions_ms:
        return list(steps)
    parsed: Dict[int, Values] = {}

    def values(index: int) -> Values:
        # Only what a fade might replace has to be read.
        if index not in parsed:
            parsed[index] = parse_step_values(steps[index].text)
        return parsed[index]

    index_of = {t: i for i, t in enumerate(times_ms)}
    end_ms = times_ms[-1] + step_duration(steps[-1])

    # Candidate pieces: consecutive cut points inside one ramp region,
    # as (start index, end index). A piece running to the sequence end
    # ends on the last sample.
    cuts = sorted({c for c in cut_points_ms if times_ms[0] <= c <= end_ms})
    regions = sorted(regions_ms)
    piece_end: Dict[int, int] = {}
    for a, b in zip(cuts, cuts[1:]):
        if not any(lo <= a and b <= hi for lo, hi in regions):
            continue
        r = index_of.get(a)
        if r is None:
            continue
        j = index_of.get(b)
        if j is None and b >= end_ms:
            j = n - 1
        if j is None or j - r < 2:
            continue
        piece_end[r] = j

    out: List[ET.Element] = []
    last = -1       # the step whose values the end of ``out`` has
    i = 0
    while i < n:
        j = piece_end.get(i)
        if j is not None:
            if out:
                origin: Optional[Values] = values(last)
            elif allow_dark_start:
                origin = {}
            else:
                origin = None
            best = None
            while origin is not None and j is not None:
                samples = [(times_ms[m], values(m)) for m in range(i, j + 1)]
                if not _holds(origin, samples, hold_keys):
                    break
                if not _on_line(origin, times_ms[i], values(j), times_ms[j],
                                samples, tolerance):
                    break
                best = j
                j = piece_end.get(j)        # extend along the same line
            if best is not None:
                fade = ET.Element("Step")
                fade.set("Number", str(len(out)))
                fade.set("FadeIn", str(times_ms[best] - times_ms[i]))
                fade.set("Hold", "0")
                fade.set("FadeOut", "0")
                fade.set("Values", steps[best].get("Values", "0"))
                fade.text = steps[best].text
                out.append(fade)
                last = best
                i = best                    # the run's last sample stays
                continue
        out.append(steps[i])
        last = i
        i += 1
    return out

