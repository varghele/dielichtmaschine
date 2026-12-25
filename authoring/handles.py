"""Short names for what is on the timeline: L3 is the third lane, L3.B12
the twelfth effect block in it, L3.B12.D1 the first dimmer block of that.

They are positions, so they are good for ONE state of the project only.
Whoever takes one back checks first that the project has not changed
(docs/mcp-plan.md, "Versions, handles, undo")."""

import re
from typing import Iterator, NamedTuple, Optional, Tuple

from authoring.errors import AuthoringError

#: Letter of a sublane -> (attribute of the effect block, its name).
SUBLANES = {"D": ("dimmer_blocks", "dimmer"),
            "C": ("colour_blocks", "colour"),
            "M": ("movement_blocks", "movement"),
            "S": ("special_blocks", "special")}

_HANDLE = re.compile(r"L(\d+)(?:\.B(\d+)(?:\.([DCMS])(\d+))?)?")


class Found(NamedTuple):
    lane: object
    envelope: Optional[object] = None
    block: Optional[object] = None
    kind: Optional[str] = None      # "dimmer", ... when block is set


def lanes_of(song) -> Iterator[Tuple[str, object]]:
    lanes = song.timeline_data.lanes if song.timeline_data else []
    for number, lane in enumerate(lanes, 1):
        yield f"L{number}", lane


def envelopes_of(lane_handle: str, lane) -> Iterator[Tuple[str, object]]:
    for number, envelope in enumerate(lane.light_blocks, 1):
        yield f"{lane_handle}.B{number}", envelope


def blocks_of(handle: str, envelope) -> Iterator[Tuple[str, str, object]]:
    """(handle, kind, block) of every sublane block."""
    for letter, (attr, kind) in SUBLANES.items():
        for number, block in enumerate(getattr(envelope, attr), 1):
            yield f"{handle}.{letter}{number}", kind, block


def resolve(song, handle: str) -> Found:
    match = _HANDLE.fullmatch(handle) if isinstance(handle, str) else None
    if match is None:
        raise AuthoringError(
            "bad_handle", f"'{handle}' is no handle. They look like L3, "
            f"L3.B12 or L3.B12.D1; the outline of the song lists them")
    lane_no, block_no, letter, number = match.groups()
    lane = _nth(dict(lanes_of(song)), f"L{lane_no}", "The song")
    if block_no is None:
        return Found(lane)
    name = f"L{lane_no}.B{block_no}"
    envelope = _nth(dict(envelopes_of(f"L{lane_no}", lane)), name,
                    f"L{lane_no}")
    if letter is None:
        return Found(lane, envelope)
    kind = SUBLANES[letter][1]
    block = _nth({h: b for h, _k, b in blocks_of(name, envelope)},
                 f"{name}.{letter}{number}", name)
    return Found(lane, envelope, block, kind)


def _nth(items: dict, handle: str, where: str):
    if handle in items:
        return items[handle]
    # After "L3" or "L3.B1" the rest of the list can be long.
    names = list(items)
    has = ", ".join(names[:8]) + (", ..." if len(names) > 8 else "")
    raise AuthoringError(
        "unknown_handle",
        f"There is no {handle}. {where} has {has or 'nothing in it'}",
        names[:8])
