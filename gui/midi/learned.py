"""Boards without a drawing: every control that was used becomes a tile.

The id of such a control says it all: "note.1.36", "cc.1.7" (a fader) or
"key.1.20" (a key that sends a controller message).
"""

from typing import Iterable

from gui.midi.functions import WHITE
from utils.midi.boards import Address, Board, Control, Led

COLUMNS = 8


def control_id(address: Address, value: int) -> str:
    """The id for a control seen for the first time. A controller number
    that starts with full or nothing is a key: a fader passes through the
    values between."""
    msg, channel, number = address
    if msg == "cc" and value in (0, 127):
        msg = "key"
    return f"{msg}.{channel}.{number}"


def learned_board(name: str, ids: Iterable[str]) -> Board:
    keys, levels = [], []
    for text in dict.fromkeys(ids):
        msg, _dot, rest = text.partition(".")
        try:
            channel, number = map(int, rest.split("."))
        except ValueError:
            continue
        if (msg not in ("note", "cc", "key", "pitch")
                or not 1 <= channel <= 16 or not 0 <= number <= 127):
            continue
        (levels if msg in ("cc", "pitch") else keys).append(
            (text, "cc" if msg == "key" else msg, channel, number))
    controls = []
    for index, (text, msg, channel, number) in enumerate(keys):
        controls.append(Control(
            id=text, kind="pad", address=(msg, channel, number),
            x=index % COLUMNS, y=index // COLUMNS, w=0.9, h=0.8,
            label=f"{msg.upper()} {number}",
            led_number=number, led=Led(colours=((WHITE, 127),))))
    top = -(-len(keys) // COLUMNS)
    for index, (text, msg, channel, number) in enumerate(levels):
        controls.append(Control(
            id=text, kind="fader", address=(msg, channel, number),
            x=index % COLUMNS, y=top + index // COLUMNS * 3.2, w=0.9, h=3,
            label=f"CC {number}" if msg == "cc" else f"PITCH {channel}"))
    height = top + -(-len(levels) // COLUMNS) * 3.2
    return Board(
        id="", maker="", model=name, size=(COLUMNS, max(height, 1)),
        controls=tuple(controls), by_id={c.id: c for c in controls},
        by_address={c.address: c for c in controls})
