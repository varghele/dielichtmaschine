"""Sublane block edits on the Shows tab: snapshots for undo, the
automatic crossfade flag, and ramp-length clamping
(docs/timeline-ramps-plan.md D4, D7; v1.7 stage 4).

Qt-free, so the rules are unit-tested without widgets. The widget
(timeline_ui/light_block_widget.py) captures a snapshot when a drag
starts, mutates the blocks live under TIMELINE_EDIT_LOCK, and on release
diffs the snapshot into a list of SublaneChange for ONE undo command
(timeline_ui/undo_commands.SublaneEditCommand).

A snapshot keeps block FIELDS only (interval, ramps, crossfade flag),
never list membership or envelope bounds: undo touches exactly the
blocks the edit changed, so an unrelated edit made in between (a block
deleted, which has no undo) is never rolled back with it. Envelope
bounds are derived from the sublane blocks and re-derived on restore.

The block dialogs write through ``apply_fields`` (every field in one
assignment pass under TIMELINE_EDIT_LOCK) and return its change for the
dialog's undo step; ``dialog_fades`` is the Fade in / Fade out clamp of
those dialogs.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK
from utils.timeline_sampling import (
    CONTAINED, HARD_CUT, SUBLANE_ATTRS, block_ramps, clamp_ramps,
    crossfade_predecessor, find_overlaps,
)

#: Block fields an edit snapshot carries (absent fields are skipped:
#: movement has no ramps, special neither).
EDIT_FIELDS = ("start_time", "end_time", "ramp_in", "ramp_out", "crossfade")

#: Sublane lists that crossfade on overlap (D3: special never does).
CROSSFADE_ATTRS = ("dimmer_blocks", "colour_blocks", "movement_blocks")

#: Sublane lists whose blocks carry edge ramps (D3, D9).
RAMP_ATTRS = ("dimmer_blocks", "colour_blocks")

#: Sublane type name -> list attribute.
TYPE_ATTRS = {name: attr for attr, name in SUBLANE_ATTRS.items()}

_EPS = 1e-9


def _fields(block) -> Dict[str, object]:
    return {name: getattr(block, name) for name in EDIT_FIELDS
            if hasattr(block, name)}


def lane_envelopes(lane, envelope=None) -> List:
    """The envelopes of ``lane`` (a LightLane, or anything with
    ``light_blocks``), with ``envelope`` added when the lane does not
    list it (a block widget whose lane is a stub)."""
    envelopes = list(getattr(lane, "light_blocks", None) or [])
    if envelope is not None and not any(e is envelope for e in envelopes):
        envelopes.append(envelope)
    return envelopes


def sublane_blocks(envelopes: Iterable, attr: str) -> List:
    """One sublane type across ``envelopes``, in lane iteration order
    (the tie-break order of the sampler)."""
    return [sub for env in envelopes for sub in getattr(env, attr, [])]


# -- snapshots and undo -----------------------------------------------------

def capture(envelopes: Iterable) -> Dict[int, Tuple[object, object, Dict]]:
    """id(block) -> (block, owning envelope, fields) for every sublane
    block of ``envelopes``."""
    snap = {}
    for env in envelopes:
        for attr in SUBLANE_ATTRS:
            for sub in getattr(env, attr, []):
                snap[id(sub)] = (sub, env, _fields(sub))
    return snap


@dataclass
class SublaneChange:
    block: object
    envelope: object
    before: Dict[str, object]
    after: Dict[str, object]


def diff(before: Dict, after: Dict) -> List[SublaneChange]:
    """The blocks whose fields differ between two captures (a block
    only in one of them is not an edit of its fields and is skipped)."""
    changes = []
    for key, (block, env, fields_after) in after.items():
        entry = before.get(key)
        if entry is None or entry[0] is not block:
            continue
        if entry[2] != fields_after:
            changes.append(SublaneChange(block, env, entry[2], fields_after))
    return changes


def apply_fields(block, values: Dict[str, object],
                 envelope=None) -> Optional[SublaneChange]:
    """Assign ``values`` (field name -> new value, all computed by the
    caller first) to ``block`` in ONE pass under TIMELINE_EDIT_LOCK, so
    a playback frame sees either the old block or the new one, never a
    half-applied mix. Returns the fields that changed as a
    SublaneChange (deep copies, so later in-place edits of a value
    cannot reach the undo snapshot), or None when nothing changed."""
    with TIMELINE_EDIT_LOCK:
        before = {name: copy.deepcopy(getattr(block, name))
                  for name in values}
        for name, value in values.items():
            setattr(block, name, value)
    changed = [name for name in values if before[name] != values[name]]
    if not changed:
        return None
    return SublaneChange(block, envelope,
                         {name: before[name] for name in changed},
                         {name: copy.deepcopy(values[name])
                          for name in changed})


def apply_changes(changes: Sequence[SublaneChange], which: str) -> None:
    """Set every changed block to its ``which`` ("before"/"after")
    fields and re-derive the bounds of the envelopes whose blocks moved
    (a flag-only change leaves the bounds alone: it rides in one undo
    step with an envelope move that restores them itself). The caller
    holds TIMELINE_EDIT_LOCK."""
    envelopes = []
    for change in changes:
        fields = getattr(change, which)
        for name, value in fields.items():
            setattr(change.block, name, value)
        moved = "start_time" in fields or "end_time" in fields
        if moved and not any(e is change.envelope for e in envelopes):
            envelopes.append(change.envelope)
    for env in envelopes:
        if any(getattr(env, attr, None) for attr in SUBLANE_ATTRS):
            env.update_envelope_bounds()


# -- the automatic crossfade flag (D4) --------------------------------------

def overlap_kinds(envelopes: Sequence) -> Dict[Tuple[str, frozenset], str]:
    """(attr, {id(a), id(b)}) -> overlap kind, for every overlapping pair
    of the crossfading sublanes of ``envelopes``."""
    kinds = {}
    for attr in CROSSFADE_ATTRS:
        for overlap in find_overlaps(sublane_blocks(envelopes, attr)):
            key = (attr, frozenset((id(overlap.lower), id(overlap.upper))))
            kinds[key] = overlap.kind
    return kinds


def owning_envelope(envelopes: Iterable, block):
    """The envelope of ``envelopes`` whose sublane lists hold ``block``."""
    for env in envelopes:
        for attr in SUBLANE_ATTRS:
            if any(sub is block for sub in getattr(env, attr, [])):
                return env
    return None


def flag_changes(envelopes: Sequence, before: Dict) -> List[SublaneChange]:
    """flag_new_overlaps as undo entries carrying the crossfade field
    only (so they can ride in one undo step with an envelope move or
    trim whose own command restores the times)."""
    return [SublaneChange(block, owning_envelope(envelopes, block),
                          {"crossfade": False}, {"crossfade": True})
            for block in flag_new_overlaps(envelopes, before)]


def flag_new_overlaps(envelopes: Sequence, before: Dict) -> List:
    """Set ``crossfade`` on the later block of every head overlap the
    edit CREATED (an unflagged head overlap whose pair was not already a
    hard cut in ``before``, an overlap_kinds result taken when the edit
    started). A legacy hard cut that existed before stays a hard cut
    (D4: only the context menu converts it). Returns the blocks flagged.
    The caller holds TIMELINE_EDIT_LOCK."""
    flagged = []
    for attr in CROSSFADE_ATTRS:
        for overlap in find_overlaps(sublane_blocks(envelopes, attr)):
            if overlap.kind != HARD_CUT:
                continue
            key = (attr, frozenset((id(overlap.lower), id(overlap.upper))))
            if before.get(key) == HARD_CUT:
                continue
            if any(b is overlap.upper for b in flagged):
                continue
            overlap.upper.crossfade = True
            flagged.append(overlap.upper)
    return flagged


def head_overlap_partners(envelopes: Sequence, attr: str, block) -> List:
    """The LATER blocks of every head overlap (crossfade or hard cut)
    ``block`` takes part in: what the Crossfade / Hard cut menu entries
    act on. Containment is never listed (the flag is inert there)."""
    targets = []
    for overlap in find_overlaps(sublane_blocks(envelopes, attr)):
        if overlap.kind == CONTAINED:
            continue
        if overlap.lower is block or overlap.upper is block:
            if not any(t is overlap.upper for t in targets):
                targets.append(overlap.upper)
    return targets


# -- ramps ------------------------------------------------------------------

def displayed_ramps(block, blocks: Sequence) -> Tuple[float, float, bool, bool]:
    """(ramp_in, ramp_out, crossfading, out_hidden) as the timeline
    draws ``block`` among ``blocks`` (its lane sublane, or any subset
    holding every block that intersects it): the effective lengths the
    sampler uses. A crossfading block's ramp in is the overlap (drawn as
    the X, not a triangle); a block a crossfade covers has its ramp out
    disregarded (out_hidden)."""
    duration = block.end_time - block.start_time
    r_in, r_out = block_ramps(block)
    pred = crossfade_predecessor(blocks, block)
    out_hidden = any(crossfade_predecessor(blocks, other) is block
                     for other in blocks
                     if other is not block and getattr(other, "crossfade", False))
    if out_hidden:
        r_out = 0.0
    if pred is not None:
        overlap = pred.end_time - block.start_time
        return overlap, min(r_out, max(0.0, duration - overlap)), True, out_hidden
    r_in, r_out = clamp_ramps(r_in, r_out, duration)
    return r_in, r_out, False, out_hidden


def set_ramp(block, which: str, seconds: float) -> float:
    """Set ``block``'s ramp ``which`` ("in"/"out") to ``seconds``,
    clamped to [0, duration - the other ramp] (the editor clamps on
    edit, D3). Returns the value set. The caller holds
    TIMELINE_EDIT_LOCK."""
    duration = max(0.0, block.end_time - block.start_time)
    other = block.ramp_out if which == "in" else block.ramp_in
    other = max(0.0, min(float(other or 0.0), duration))
    value = max(0.0, min(float(seconds), duration - other))
    if value < _EPS:
        value = 0.0
    if which == "in":
        block.ramp_in = value
        block.ramp_out = other
    else:
        block.ramp_out = value
        block.ramp_in = other
    return value


def dialog_fades(block, fade_in: float, fade_out: float) -> Dict[str, float]:
    """The ``ramp_in`` / ``ramp_out`` a block dialog writes for the
    entered Fade in / Fade out: the fade in as entered (within the
    block), the fade out clamped to what the fade in leaves (set_ramp's
    rule, computed without touching the block)."""
    duration = max(0.0, block.end_time - block.start_time)
    ramp_in = max(0.0, min(float(fade_in), duration))
    ramp_out = max(0.0, min(float(fade_out), duration - ramp_in))
    if ramp_out < _EPS:
        ramp_out = 0.0
    return {"ramp_in": ramp_in, "ramp_out": ramp_out}


def ramp_summary(envelope) -> Optional[List[Tuple[str, float, float, bool]]]:
    """[(sublane caps, ramp_in, ramp_out, crossfade)] for every dimmer,
    colour and movement block of ``envelope`` with a ramp or a crossfade
    flag, in timeline order per sublane; empty when there is none (the
    inspector's FADE row stays hidden)."""
    caps = {"dimmer_blocks": "DIM", "colour_blocks": "COL",
            "movement_blocks": "MOV"}
    rows = []
    for attr in CROSSFADE_ATTRS:
        for sub in sorted(getattr(envelope, attr, []),
                          key=lambda b: (b.start_time, b.end_time)):
            r_in, r_out = block_ramps(sub)
            flag = bool(getattr(sub, "crossfade", False))
            if r_in > 0 or r_out > 0 or flag:
                rows.append((caps[attr], r_in, r_out, flag))
    return rows
