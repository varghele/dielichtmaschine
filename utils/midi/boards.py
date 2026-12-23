"""The MIDI boards the app can draw: resources/midi_boards/*.json.

The format is described in resources/midi_boards/README.md. Without Qt.
"""

import json
import logging
import os
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, List, Optional, Tuple

from utils.paths import get_project_root

logger = logging.getLogger(__name__)

KINDS = ("pad", "button", "fader", "knob", "encoder", "crossfader")
#: Kinds that send a level instead of a press.
LEVEL_KINDS = ("fader", "knob", "encoder", "crossfader")
MESSAGES = ("note", "cc", "pitch")
RELATIVE = ("twos", "offset", "sign", "updown")
VERIFIED = ("document", "profile", "hardware")

#: A control's MIDI address: (message, channel 1-16, number).
Address = Tuple[str, int, int]


class BoardError(ValueError):
    """A board file that cannot be used."""


@dataclass(frozen=True)
class Led:
    """How the light of a control is switched."""
    msg: Optional[str] = None
    ch: Optional[int] = None
    off: int = 0
    colours: Tuple[Tuple[str, int], ...] = ()
    dim_ch: Optional[int] = None
    dim: Tuple[Tuple[str, int], ...] = ()
    blink_ch: Optional[int] = None
    blink: Tuple[Tuple[str, int], ...] = ()
    rgb: str = ""
    rgb_max: int = 127
    numbers: Tuple[int, ...] = ()

    @property
    def any_colour(self) -> bool:
        """Can it show (about) the colour asked for?"""
        return bool(self.rgb) or len(self.colours) > 1


@dataclass(frozen=True)
class Control:
    id: str
    kind: str
    address: Address
    x: float
    y: float
    w: float
    h: float
    label: str = ""
    led: Optional[Led] = None
    motor: bool = False
    relative: str = ""
    fixed: bool = False
    led_number: int = 0

    @property
    def is_level(self) -> bool:
        return self.kind in LEVEL_KINDS


@dataclass(frozen=True)
class Board:
    id: str
    maker: str
    model: str
    size: Tuple[float, float]
    controls: Tuple[Control, ...]
    ports: Tuple[str, ...] = ()
    avoid_ports: Tuple[str, ...] = ()
    setup: str = ""
    init: Tuple[bytes, ...] = ()
    exit: Tuple[bytes, ...] = ()
    redraw_on: bytes = b""
    ask_positions: bytes = b""
    positions: bytes = b""
    position_controls: Tuple[str, ...] = ()
    verified: str = "profile"
    by_id: Dict[str, Control] = field(default_factory=dict, compare=False)
    by_address: Dict[Address, Control] = field(
        default_factory=dict, compare=False)

    @property
    def name(self) -> str:
        return f"{self.maker} {self.model}"

    def port_rank(self, port_name: str) -> int:
        """How well a port fits: 0 not at all, more is better (a longer
        text says more: "APC mini mk2" before "APC mini")."""
        low = port_name.lower()
        if any(text.lower() in low for text in self.avoid_ports):
            return 0
        return max((len(text) for text in self.ports if text.lower() in low),
                   default=0)


def boards_dir() -> str:
    return os.path.join(get_project_root(), "resources", "midi_boards")


@lru_cache(maxsize=1)
def _palettes() -> Dict[str, list]:
    with open(os.path.join(boards_dir(), "_palettes.json"),
              encoding="utf-8") as f:
        return json.load(f)


def _need(condition, text):
    if not condition:
        raise BoardError(text)


def _channel(value, where):
    _need(isinstance(value, int) and 1 <= value <= 16,
          f"{where}: channel {value!r} is not 1 to 16")
    return value


def _colours(value, where):
    if isinstance(value, str):
        _need(value in _palettes(), f"{where}: no palette {value!r}")
        value = _palettes()[value]
    result = []
    for colour, number in value or ():
        _need(isinstance(colour, str) and len(colour) == 7
              and colour[0] == "#", f"{where}: colour {colour!r}")
        int(colour[1:], 16)
        _need(isinstance(number, int) and 0 <= number <= 127,
              f"{where}: value {number!r} is not 0 to 127")
        result.append((colour.lower(), number))
    return tuple(result)


def midi_bytes(text: str) -> bytes:
    """A message of the init or exit list: SysEx or a short one, in hex."""
    data = bytes(int(part, 16) for part in text.split())
    if data[:1] == b"\xf0":
        return fill_sysex(text)
    _need(len(data) == 3 and 0x80 <= data[0] < 0xf0 and max(data[1:]) < 128,
          f"no MIDI message: {text}")
    return data


def fill_sysex(template: str, **values) -> bytes:
    """The bytes of a SysEx template: hex pairs and {names}."""
    data = bytes(values[part[1:-1]] if part.startswith("{")
                 else int(part, 16) for part in template.split())
    _need(data[:1] == b"\xf0" and data[-1:] == b"\xf7"
          and max(data[1:-1], default=0) < 128, f"no SysEx: {template}")
    return data


_LED_KEYS = {"msg", "ch", "off", "colours", "dim_ch", "dim", "blink_ch",
             "blink", "rgb", "rgb_max", "numbers"}


def _led(name, raw):
    where = f"led {name}"
    _need(not set(raw) - _LED_KEYS, f"{where}: {set(raw) - _LED_KEYS}")
    led = Led(
        msg=raw.get("msg"), ch=raw.get("ch"), off=raw.get("off", 0),
        colours=_colours(raw.get("colours"), where),
        dim_ch=raw.get("dim_ch"), dim=_colours(raw.get("dim"), where),
        blink_ch=raw.get("blink_ch"), blink=_colours(raw.get("blink"), where),
        rgb=raw.get("rgb", ""), rgb_max=raw.get("rgb_max", 127),
        numbers=tuple(raw.get("numbers") or ()))
    _need(led.msg in (None, "note", "cc"), f"{where}: msg {led.msg!r}")
    for channel in (led.ch, led.dim_ch, led.blink_ch):
        if channel is not None:
            _channel(channel, where)
    _need(led.colours or led.rgb, f"{where}: neither colours nor rgb")
    _need(led.rgb_max in (63, 127, 255), f"{where}: rgb_max")
    if led.rgb:
        fill_sysex(led.rgb, n=0, **{c + s: 0 for c in "rgb"
                                    for s in ("", "0", "1")})
    return led


_GROUP_KEYS = {"id", "kind", "x", "y", "w", "h", "dx", "dy", "cols", "rows",
               "msg", "ch", "ch_step", "numbers", "labels", "led", "motor",
               "relative", "fixed"}


def _controls(raw, leds):
    where = f"group {raw.get('id')}"
    _need(not set(raw) - _GROUP_KEYS, f"{where}: {set(raw) - _GROUP_KEYS}")
    _need(raw.get("id") and raw.get("kind") in KINDS,
          f"{where}: kind {raw.get('kind')!r}")
    _need(raw.get("msg") in MESSAGES, f"{where}: msg {raw.get('msg')!r}")
    cols, rows = raw.get("cols", 1), raw.get("rows", 1)
    count = cols * rows
    numbers = raw.get("numbers")
    if raw["msg"] == "pitch":
        numbers = [0] * count
    _need(numbers and len(numbers) == count,
          f"{where}: {len(numbers or ())} numbers for {count} controls")
    labels = raw.get("labels") or [""] * count
    _need(len(labels) == count,
          f"{where}: {len(labels)} labels for {count} controls")
    relative = raw.get("relative", "")
    _need((raw["kind"] == "encoder") == bool(relative)
          and (not relative or relative in RELATIVE),
          f"{where}: relative {relative!r} with kind {raw['kind']}")
    _need(not raw.get("led") or raw["led"] in leds,
          f"{where}: no led {raw.get('led')!r}")
    led = leds.get(raw.get("led"))
    lights = led.numbers if led and led.numbers else numbers
    _need(len(lights) == count and all(
        isinstance(n, int) and 0 <= n <= 127 for n in lights),
        f"{where}: the numbers of led {raw.get('led')}")
    for index in range(count):
        number = numbers[index]
        _need(isinstance(number, int) and 0 <= number <= 127,
              f"{where}: number {number!r} is not 0 to 127")
        yield Control(
            id=raw["id"] if count == 1 else f"{raw['id']}.{index + 1}",
            kind=raw["kind"],
            address=(raw["msg"], _channel(
                raw.get("ch", 1) + index * raw.get("ch_step", 0), where),
                number),
            x=raw["x"] + index % cols * raw.get("dx", 1),
            y=raw["y"] + index // cols * raw.get("dy", 1),
            w=raw["w"], h=raw["h"], label=labels[index],
            led=led, led_number=lights[index], motor=raw.get("motor", False),
            relative=relative, fixed=raw.get("fixed", False))


_BOARD_KEYS = {"id", "maker", "model", "size", "groups", "sources", "verified",
               "leds", "ports", "avoid_ports", "setup", "init", "exit",
               "notes", "positions", "redraw_on"}


def _positions(raw, by_id):
    """The question and the start of the answer about where the faders
    are, and the controls in the order of the answer."""
    if not raw:
        return b"", b"", ()
    controls = tuple(name for name in by_id
                     if name.split(".")[0] == raw["controls"])
    _need(controls, f"positions: no group {raw['controls']!r}")
    return (fill_sysex(raw["ask"]),
            bytes(int(part, 16) for part in raw["answer"].split()), controls)


def parse_board(raw: dict) -> Board:
    """The board of a file's content; BoardError says what is wrong."""
    for key in ("id", "maker", "model", "size", "groups", "sources"):
        _need(raw.get(key), f"{key} is missing")
    _need(not set(raw) - _BOARD_KEYS, f"unknown: {set(raw) - _BOARD_KEYS}")
    _need(raw.get("verified") in VERIFIED, f"verified: one of {VERIFIED}")
    leds = {name: _led(name, led)
            for name, led in (raw.get("leds") or {}).items()}
    controls = [c for group in raw["groups"] for c in _controls(group, leds)]
    width, height = raw["size"]
    by_id, by_address = {}, {}
    for control in controls:
        _need(control.id not in by_id, f"{control.id} exists twice")
        by_id[control.id] = control
        other = by_address.setdefault(control.address, control)
        _need(other is control, f"{control.id} and {other.id} share "
                                f"{control.address}")
        _need(control.w > 0 and control.h > 0 and control.x >= 0
              and control.y >= 0 and control.x + control.w <= width + 1e-6
              and control.y + control.h <= height + 1e-6,
              f"{control.id} is outside the drawing")
    for index, a in enumerate(controls):
        for b in controls[index + 1:]:
            _need(a.x + a.w <= b.x + 1e-6 or b.x + b.w <= a.x + 1e-6
                  or a.y + a.h <= b.y + 1e-6 or b.y + b.h <= a.y + 1e-6,
                  f"{a.id} and {b.id} overlap")
    ask, answer, answered = _positions(raw.get("positions"), by_id)
    return Board(
        redraw_on=midi_bytes(raw["redraw_on"]) if "redraw_on" in raw else b"",
        ask_positions=ask, positions=answer, position_controls=answered,
        id=raw["id"], maker=raw["maker"], model=raw["model"],
        size=(width, height), controls=tuple(controls),
        ports=tuple(raw.get("ports") or ()),
        avoid_ports=tuple(raw.get("avoid_ports") or ()),
        setup=raw.get("setup", ""),
        init=tuple(midi_bytes(text) for text in raw.get("init") or ()),
        exit=tuple(midi_bytes(text) for text in raw.get("exit") or ()),
        verified=raw["verified"], by_id=by_id, by_address=by_address)


def load_board(path: str) -> Board:
    with open(path, encoding="utf-8") as f:
        board = parse_board(json.load(f))
    _need(board.id == os.path.splitext(os.path.basename(path))[0],
          "id and file name differ")
    return board


@lru_cache(maxsize=1)
def all_boards() -> Dict[str, Board]:
    """{id: board}, by maker and model. A broken file is left out."""
    boards = []
    for name in sorted(os.listdir(boards_dir())):
        if name.endswith(".json") and not name.startswith("_"):
            try:
                boards.append(load_board(os.path.join(boards_dir(), name)))
            except (ValueError, KeyError, TypeError, OSError):
                logger.exception("MIDI board %s cannot be used", name)
    boards.sort(key=lambda b: b.name.lower())
    return {board.id: board for board in boards}


def board_for_port(port_name: str) -> Optional[Board]:
    """The board a MIDI port belongs to, or None for an unknown one."""
    best = max(all_boards().values(), default=None,
               key=lambda board: board.port_rank(port_name))
    return best if best and best.port_rank(port_name) else None


if __name__ == "__main__":
    failed = False
    for file_name in sys.argv[1:]:
        try:
            checked = load_board(file_name)
            print(f"{file_name}: ok, {len(checked.controls)} controls")
        except (ValueError, KeyError, TypeError) as error:
            failed = True
            print(f"{file_name}: {type(error).__name__}: {error}")
    sys.exit(failed)
