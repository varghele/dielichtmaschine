"""MIDI messages to levels and presses, and faders that take over.

Without Qt and without a MIDI library.
"""

from dataclasses import dataclass
from typing import Optional, Tuple

from utils.midi.boards import Address, Control

#: How far a fader may be from the level on screen and still move it.
CATCH = 2.0
#: Percent per click of an endless encoder.
ENCODER_STEP = 2


def parse_message(data) -> Optional[Tuple[Address, int]]:
    """(address, value) of a note, controller or pitch message, else None.
    A released key has the value 0; pitch runs from 0 to 16383."""
    if len(data) < 3:
        return None
    kind, channel = data[0] & 0xF0, (data[0] & 0x0F) + 1
    if kind == 0x90:
        return ("note", channel, data[1]), data[2]
    if kind == 0x80:
        return ("note", channel, data[1]), 0
    if kind == 0xB0:
        return ("cc", channel, data[1]), data[2]
    if kind == 0xE0:
        return ("pitch", channel, 0), data[1] | data[2] << 7
    return None


def build_message(address: Address, value: int) -> bytes:
    msg, channel, number = address
    if msg == "pitch":
        return bytes((0xE0 | channel - 1, value & 127, value >> 7))
    return bytes(((0x90 if msg == "note" else 0xB0) | channel - 1,
                  number, value))


def full_scale(control: Control) -> int:
    return 16383 if control.address[0] == "pitch" else 127


def percent(control: Control, value: int) -> float:
    return value * 100 / full_scale(control)


def encoder_step(control: Control, value: int) -> int:
    """The clicks of an endless encoder, negative to the left."""
    if control.relative == "twos":
        return value - 128 if value > 64 else value
    if control.relative == "updown":
        return 1 if value else -1
    if control.relative == "offset":
        return value - 64
    return 64 - value if value > 64 else value       # sign


@dataclass
class Takeover:
    """A fader without a motor must not make the light jump: it moves a
    level only after it was where the level is, or has passed it."""
    position: Optional[float] = None    # of the fader, 0 to 100
    level: Optional[float] = None       # the last level it has set

    def move(self, position: float, current: float) -> Optional[int]:
        """The fader is at ``position``, the level at ``current``: the
        level to set, or None while the fader has not caught it."""
        before, self.position = self.position, position
        caught = (self.level is not None
                  and abs(self.level - current) < 0.5
                  or abs(position - current) <= CATCH
                  or before is not None
                  and (before - current) * (position - current) <= 0)
        self.level = round(position) if caught else None
        return self.level

    def caught(self, current: float) -> bool:
        return self.position is None or (
            self.level is not None and abs(self.level - current) < 0.5
            or abs(self.position - current) <= CATCH)
