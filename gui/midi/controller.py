"""MIDI boards on the Live tab: from the key to the function, and from the
Live state back to the lights.

The MIDI tab draws what this object knows and works it with the mouse; it
runs without the tab. ``Functions`` does the acting, ``MidiRuntime`` the
ports, ``BoardLights`` the messages.
"""

from typing import Dict, List, Optional, Tuple

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from config.models import MIDI_PAGES, MidiBoardMap
from gui.midi.functions import HOLD, LEVEL, Functions
from gui.midi.layouts import default_layout, paged
from gui.midi.learned import control_id, learned_board
from utils.app_settings import app_settings
from utils.midi.boards import Board, Control, all_boards
from utils.midi.lights import BLINK, BoardLights, Look, blinks_itself
from utils.midi.messages import (ENCODER_STEP, Takeover, encoder_step,
                                 parse_message, percent)
from utils.midi.runtime import PORT_PREFIX, MidiRuntime, board_id_of

#: Faders send faster than the screen can follow: their levels are set at
#: this rate, always the newest one.
LEVEL_MS = 15
BLINK_MS = 250
PORTS_KEY = "midi/ports"


class MidiController(QObject):
    #: Something on this board looks different (device key).
    changed = pyqtSignal(str)
    #: A control was used on the board while assigning: (key, control id).
    picked = pyqtSignal(str, str)
    #: Boards came or went, or the ports of the computer changed.
    boards_changed = pyqtSignal()

    def __init__(self, live_tab, parent=None, runtime=None):
        super().__init__(parent)
        self._live = live_tab
        self.functions = Functions(live_tab)
        self.runtime = runtime or MidiRuntime(self)
        self._lights: Dict[str, BoardLights] = {}
        self._pages: Dict[str, int] = {}
        self._defaults: Dict[str, MidiBoardMap] = {}
        self._learned_boards: Dict[str, Tuple[tuple, Board]] = {}
        self._takeovers: Dict[Tuple[str, str], Takeover] = {}
        self._held: Dict[Tuple[str, str], str] = {}
        self._pending: Dict[Tuple[str, str], int] = {}
        #: The device whose keys pick a control instead of working it.
        self.assigning: Optional[str] = None
        self.blink_on = True

        self._level_timer = QTimer(self)
        self._level_timer.setSingleShot(True)
        self._level_timer.setInterval(LEVEL_MS)
        self._level_timer.timeout.connect(self._apply_levels)
        self._show_timer = QTimer(self)
        self._show_timer.setSingleShot(True)
        self._show_timer.setInterval(0)
        self._show_timer.timeout.connect(self.show_all)
        self._blink_timer = QTimer(self)
        self._blink_timer.setInterval(BLINK_MS)
        self._blink_timer.timeout.connect(self._blink)

        self.runtime.received.connect(self._on_message)
        self.runtime.connected.connect(self._on_connected)
        self.runtime.disconnected.connect(self._on_disconnected)
        self.runtime.ports_changed.connect(self.boards_changed)
        live_tab.state.state_changed.connect(self._show_timer.start)

    # -- running ----------------------------------------------------------
    def start(self) -> None:
        self.runtime.chosen = dict(app_settings().value(PORTS_KEY) or {})
        self._want_ports()
        self.runtime.start()

    def stop(self) -> None:
        """Let go of what is held, lights off, ports closed."""
        for key in list(self.runtime.devices):
            self._release_held(key)
            lights = self._lights.pop(key, None)
            if lights is not None:
                lights.dark()
            for message in self.board(key).exit:
                self.runtime.send(key, message)
        for timer in (self._level_timer, self._show_timer,
                      self._blink_timer):
            timer.stop()
        self.runtime.stop()

    def follow_project(self) -> None:
        """Another project, or its groups, marks or scenes changed."""
        self.functions.rebuild()
        self._defaults.clear()
        self._want_ports()
        self.show_all()

    def _want_ports(self, extra: str = "") -> None:
        wanted = {key for key in (*self._live.config.midi_boards, extra)
                  if key.startswith(PORT_PREFIX)}
        self.runtime.wanted = tuple(sorted(wanted))

    # -- boards -----------------------------------------------------------
    def board(self, key: str) -> Optional[Board]:
        """The drawing of a device, None for an unknown id."""
        known = all_boards().get(board_id_of(key))
        if known is not None or not key.startswith(PORT_PREFIX):
            return known
        ids = tuple(self.map(key).learned)
        cached = self._learned_boards.get(key)
        if cached is None or cached[0] != ids:
            cached = ids, learned_board(board_id_of(key)[len(PORT_PREFIX):],
                                        ids)
            self._learned_boards[key] = cached
        return cached[1]

    def connected(self, key: str) -> bool:
        return key in self.runtime.devices

    def use_port(self, board_id: str, base: str) -> None:
        """Take this port for the board, "" to find it by its name. Kept
        on this computer, not in the project."""
        chosen = {k: v for k, v in self.runtime.chosen.items()
                  if k != board_id and v != base}
        if base:
            chosen[board_id] = base
        self.runtime.chosen = chosen
        app_settings().setValue(PORTS_KEY, chosen)
        self.runtime.scan()
        self.boards_changed.emit()

    def open_port(self, key: str) -> None:
        """Listen to a board without a drawing (key "port:...")."""
        self._want_ports(key)
        self.runtime.scan()

    # -- assignments --------------------------------------------------------
    def map(self, key: str) -> MidiBoardMap:
        """The assignments of a device: the project's, else the default
        layout, which is not saved until something in it changes."""
        saved = self._live.config.midi_boards.get(key)
        if saved is not None:
            return saved
        if key not in self._defaults:
            board = all_boards().get(board_id_of(key))
            self._defaults[key] = (default_layout(board, self.functions)
                                   if board else MidiBoardMap())
        return self._defaults[key]

    def set_map(self, key: str, new: Optional[MidiBoardMap]) -> None:
        """Save assignments in the project, None for the default layout."""
        if new is None:
            self._live.config.midi_boards.pop(key, None)
        else:
            self._live.config.midi_boards[key] = new
        self.show(key)

    def page(self, key: str) -> int:
        return self._pages.get(key, 0)

    def set_page(self, key: str, page: int) -> None:
        self._pages[key] = max(0, min(MIDI_PAGES - 1, page))
        self.show(key)

    def table(self, key: str, control: Control) -> Dict[str, str]:
        """Where the assignment of this control is kept."""
        assigned = self.map(key)
        return (assigned.pages[self.page(key)] if paged(control)
                else assigned.shared)

    def function_of(self, key: str, control: Control) -> str:
        if control.fixed:
            return ""
        return self.table(key, control).get(control.id, "")

    # -- what a board shows ---------------------------------------------------
    def looks(self, key: str) -> Dict[str, Look]:
        board, page = self.board(key), self.page(key)
        return {c.id: self.functions.look(self.function_of(key, c), page)
                for c in board.controls}

    def level_of(self, key: str, control: Control) -> Optional[float]:
        return self.functions.level(self.function_of(key, control))

    def waiting_position(self, key: str,
                         control: Control) -> Optional[float]:
        """Where a fader stands that has not taken over yet."""
        takeover = self._takeovers.get((key, control.id))
        level = self.level_of(key, control)
        if takeover is None or level is None or takeover.caught(level):
            return None
        return takeover.position

    def show_all(self) -> None:
        for key in list(self.runtime.devices):
            self.show(key, tell=False)
        self.changed.emit("")

    def show(self, key: str, tell: bool = True) -> None:
        lights = self._lights.get(key)
        if lights is not None:
            looks = self.looks(key)
            lights.show(looks, self.blink_on)
            for control in self.board(key).controls:
                level = self.level_of(key, control)
                if control.motor and level is not None:
                    lights.set_level(control, level)
            board = self.board(key)
            if any(look.state == BLINK and not blinks_itself(board.by_id[c])
                   for c, look in looks.items()):
                self._blink_timer.start()
        if tell:
            self.changed.emit(key)

    def _blink(self) -> None:
        self.blink_on = not self.blink_on
        blinking = False
        for key, lights in self._lights.items():
            looks = self.looks(key)
            blinking |= any(look.state == BLINK for look in looks.values())
            lights.show(looks, self.blink_on)
        if not blinking:
            self._blink_timer.stop()
            self.blink_on = True

    # -- using a control ------------------------------------------------------
    def press(self, key: str, control: Control) -> None:
        function = self.functions.by_id.get(self.function_of(key, control))
        if function is None or function.mode == LEVEL:
            return
        if function.kind == "page":
            self.set_page(key, int(function.key) - 1)
            return
        if function.mode == HOLD:
            self._held[key, control.id] = function.id
        if self._pending:
            self._apply_levels()
        self.functions.press(function.id)

    def release(self, key: str, control: Control) -> None:
        # The page or the assignment may be another one by now.
        held = self._held.pop((key, control.id), None)
        if held is not None and held not in self._held.values():
            self.functions.release(held)

    def _release_held(self, key: str) -> None:
        for device, name in list(self._held):
            if device == key:
                held = self._held.pop((device, name))
                if held not in self._held.values():
                    self.functions.release(held)

    def set_level(self, key: str, control: Control, level: float) -> None:
        """A fader of the drawing was moved with the mouse."""
        self.functions.set_level(self.function_of(key, control), level)

    def _fader_moved(self, key: str, control: Control, value: int) -> None:
        """Every message counts for taking over: a fast fader is past the
        level before the next change of the Live state."""
        position, entry = percent(control, value), (key, control.id)
        if control.motor and key in self._lights:
            self._lights[key].level_came_in(control, value)
        level = self._pending.get(entry, self.level_of(key, control))
        if level is None:
            return
        new = (round(position) if control.motor else
               self._takeovers.setdefault(entry, Takeover()).move(
                   position, level))
        if new is not None:
            self._pending[entry] = new
        if not self._level_timer.isActive():
            self._level_timer.start()

    def _apply_levels(self) -> None:
        self._level_timer.stop()
        pending, self._pending = self._pending, {}
        for (key, name), level in pending.items():
            board = self.board(key)
            control = board.by_id.get(name) if board else None
            if control is not None and level != self.level_of(key, control):
                self.set_level(key, control, level)
        self.changed.emit("")       # also a fader that waits has moved

    # -- the board ------------------------------------------------------------
    def _on_connected(self, key: str) -> None:
        board = self.board(key)
        for message in board.init:
            self.runtime.send(key, message)
        self._lights[key] = BoardLights(
            board, lambda data: self.runtime.send(key, data))
        if board.ask_positions:
            self.runtime.send(key, board.ask_positions)
        self.show(key)
        self.boards_changed.emit()

    def _on_disconnected(self, key: str) -> None:
        self._release_held(key)
        self._lights.pop(key, None)
        for table in (self._takeovers, self._pending):
            for entry in [e for e in table if e[0] == key]:
                del table[entry]
        self.boards_changed.emit()

    def _on_message(self, key: str, data: bytes) -> None:
        board = self.board(key)
        if board is None:
            return
        if board.positions and data.startswith(board.positions):
            self._positions_came_in(key, board, data)
            return
        if data == board.redraw_on and key in self._lights:
            self._lights[key].forget()
            self.show(key)
            return
        message = parse_message(data)
        if message is None:
            return
        address, value = message
        control = board.by_address.get(address)
        if control is None:
            if key.startswith(PORT_PREFIX) and key == self.assigning:
                self._learn(key, control_id(address, value))
            return
        if control.fixed:
            return
        if key == self.assigning:
            if value or control.is_level:
                self.picked.emit(key, control.id)
            self.release(key, control)
        elif control.relative:
            level = self.level_of(key, control)
            if level is not None:
                self.set_level(key, control, max(0, min(100, level
                    + ENCODER_STEP * encoder_step(control, value))))
        elif control.is_level:
            self._fader_moved(key, control, value)
        elif value:
            self.press(key, control)
        else:
            self.release(key, control)

    def _positions_came_in(self, key: str, board: Board, data: bytes) -> None:
        values = data[len(board.positions):-1]
        for name, value in zip(board.position_controls, values):
            self._takeovers[key, name] = Takeover(
                percent(board.by_id[name], value))
        self.changed.emit(key)

    def _learn(self, key: str, name: str) -> None:
        old = self.map(key)
        self.set_map(key, MidiBoardMap(old.pages, old.shared,
                                       [*old.learned, name]))
        board = self.board(key)
        self._lights[key] = BoardLights(
            board, lambda data: self.runtime.send(key, data))
        self.boards_changed.emit()
        self.picked.emit(key, name)

    def keys(self) -> List[str]:
        """Devices to offer first: connected ones, then those the project
        has assignments for."""
        return list(dict.fromkeys(
            [*self.runtime.devices, *self._live.config.midi_boards]))
