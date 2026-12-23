"""The lights of a MIDI board: what a control shows, as MIDI messages.

Without Qt. The same ``Look`` is drawn on the MIDI tab, so the drawing
and the board cannot disagree.
"""

from typing import Callable, Dict, List, NamedTuple, Tuple

from utils.midi.boards import Board, Control, Led, fill_sysex
from utils.midi.messages import build_message, full_scale

OFF, DIM, ON, BLINK = "off", "dim", "on", "blink"
#: Brightness of an assigned pad that is not active.
DIM_LEVEL = 0.15
#: The same for the dark shades of a colour table: brighter, because the
#: shades below it can hardly be told apart.
TABLE_DIM_LEVEL = 0.35
#: A table with this many colours has dark shades.
FULL_TABLE = 64


class Look(NamedTuple):
    state: str = OFF
    colour: str = "#ffffff"


DARK = Look()


def rgb_of(colour: str) -> Tuple[int, int, int]:
    return tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))


def nearest(colours, wanted: str) -> int:
    """The value of the colour most like ``wanted``."""
    return nearest_entry(colours, wanted)[1]


def nearest_entry(colours, wanted: str) -> Tuple[str, int]:
    """(colour, value) that looks most like ``wanted`` (weighted by how
    the eye sees red, green and blue). Black never stands for a colour."""
    r, g, b = rgb_of(wanted)

    def distance(entry):
        r2, g2, b2 = rgb_of(entry[0])
        mean = (r + r2) / 2
        return ((2 + mean / 256) * (r - r2) ** 2 + 4 * (g - g2) ** 2
                + (2 + (255 - mean) / 256) * (b - b2) ** 2)

    lit = [c for c in colours if max(rgb_of(c[0])) > 24] or list(colours)
    return min(lit, key=distance)


def _dark(colour: str) -> str:
    return "#" + "".join(f"{round(c * TABLE_DIM_LEVEL):02x}"
                         for c in rgb_of(colour))


def _rgb_message(led: Led, number: int, colour: str, scale: float) -> bytes:
    values = {"n": number}
    for name, value in zip("rgb", rgb_of(colour)):
        value = round(value * scale * led.rgb_max / 255)
        values.update({name: min(value, 127), name + "1": value >> 7,
                       name + "0": value & 127})
    return fill_sysex(led.rgb, **values)


def light_messages(control: Control, look: Look,
                   blink_on: bool = True) -> List[bytes]:
    """What to send so that the control shows ``look``."""
    led = control.led
    if led is None:
        return []
    msg = led.msg or control.address[0]
    number = control.led_number
    channel = led.ch or control.address[1]

    def plain(value, ch=None):
        return [build_message((msg, ch or channel, number), value)]

    state = look.state
    if state == BLINK:
        if led.blink:
            return plain(nearest(led.blink, look.colour), led.blink_ch)
        if led.blink_ch and led.colours:
            return plain(nearest(led.colours, look.colour), led.blink_ch)
        state = ON if blink_on else OFF
    if state == DIM:
        if led.rgb:
            return [_rgb_message(led, number, look.colour, DIM_LEVEL)]
        if led.dim:
            return plain(nearest(led.dim, look.colour), led.dim_ch)
        if led.dim_ch and led.colours:
            return plain(nearest(led.colours, look.colour), led.dim_ch)
        if len(led.colours) >= FULL_TABLE:
            return plain(nearest(led.colours, _dark(look.colour)))
        state = OFF
    if state == ON:
        if led.rgb:
            return [_rgb_message(led, number, look.colour, 1)]
        return plain(nearest(led.colours, look.colour))
    if led.rgb and not led.colours:
        return [_rgb_message(led, number, "#000000", 1)]
    return plain(led.off)


def shown(control: Control, look: Look) -> Look:
    """``look`` as the light can show it, for the drawing: the nearest
    colour it has, and off where it cannot be dim. A control without a
    light is drawn in the colour asked for."""
    led = control.led
    if led is None or look.state == OFF:
        return look
    if look.state == DIM and not (led.rgb or led.dim or led.dim_ch
                                  or len(led.colours) >= FULL_TABLE):
        return Look(OFF, look.colour)
    if led.rgb:
        return look
    return Look(look.state, nearest_entry(led.colours, look.colour)[0])


def blinks_itself(control: Control) -> bool:
    return control.led is None or bool(control.led.blink
                                       or control.led.blink_ch)


class BoardLights:
    """Keeps a board's lights as asked and sends only what changed."""

    def __init__(self, board: Board, send: Callable[[bytes], None]):
        self._board = board
        self._send = send
        self._sent: Dict[str, tuple] = {}

    def forget(self) -> None:
        """The board was plugged in again: it shows nothing of this."""
        self._sent.clear()

    def show(self, looks: Dict[str, Look], blink_on: bool = True) -> None:
        for control in self._board.controls:
            look = looks.get(control.id, DARK)
            messages = light_messages(control, look, blink_on)
            before = self._sent.get(control.id)
            if before == (messages, look.state == BLINK):
                continue
            # RGB says nothing about the blinking of the note before it.
            if before and before[1] and control.led.rgb and look.state in (
                    ON, DIM) and control.led.colours:
                self._send(build_message(
                    (control.led.msg or control.address[0],
                     control.led.ch or control.address[1],
                     control.led_number), control.led.off))
            for message in messages:
                self._send(message)
            self._sent[control.id] = (messages, look.state == BLINK)

    def set_level(self, control: Control, level: float) -> None:
        """Move a motor fader or a light ring to ``level`` percent."""
        value = round(level * full_scale(control) / 100)
        self._level(control, value, send=True)

    def level_came_in(self, control: Control, value: int) -> None:
        """The hand put it there: do not send it back."""
        self._level(control, value, send=False)

    def _level(self, control, value, send):
        key = control.id + " level"
        # One step of rounding is no change: 64/127 is 50 %, as is 63.
        known = self._sent.get(key)
        if known is not None and abs(known - value) <= full_scale(
                control) / 100:
            return
        self._sent[key] = value
        if send:
            self._send(build_message(control.address, value))

    def dark(self) -> None:
        self.show({})
