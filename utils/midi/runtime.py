"""Finds the MIDI boards, opens them and notices when they come and go.

A device has a key that stays the same over a re-plug and on every
computer: the id of its board, "port:<name>" for a board without a
drawing, and "#2" behind it for a second one of the same kind. The project
stores its assignments under that key.
"""

import logging
from typing import Dict, List, Optional

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal

from utils.midi import ports as midi_ports
from utils.midi.boards import Board, all_boards
from utils.midi.ports import base_name

logger = logging.getLogger(__name__)

SCAN_MS = 1000
PORT_PREFIX = "port:"


def board_id_of(key: str) -> str:
    return key.split("#")[0]


def _rank(board: Board, name: str) -> float:
    """How well the port fits the board. Windows numbers the further
    ports of a device: they come after the first."""
    rank = board.port_rank(name.replace("MIDIOUT", "MIDIIN"))
    return rank - 0.5 if rank and name.startswith("MIDI") else rank


def find_devices(names: List[str], chosen: Dict[str, str],
                 wanted=()) -> Dict[str, str]:
    """{device key: port name}. ``chosen`` {board id: base name} are ports
    the user picked by hand, ``wanted`` the "port:" keys to open."""
    result: Dict[str, str] = {}
    free = list(names)

    def take(key, matching):
        for number, name in enumerate(matching, 1):
            result[key if number == 1 else f"{key}#{number}"] = name
            free.remove(name)

    for board_id, base in chosen.items():
        take(board_id, [n for n in free if base_name(n) == base][:1])
    best: Dict[str, list] = {}
    for name in free:
        ranked = [(_rank(b, name), b.id) for b in all_boards().values()]
        rank, board_id = max(ranked, default=(0, ""))
        if rank and board_id not in chosen:
            best.setdefault(board_id, []).append((rank, name))
    for board_id, found in best.items():
        # A board has several ports: the best one, and the same port of a
        # second board of the kind.
        top = max(rank for rank, _name in found)
        first = next(name for rank, name in found if rank == top)
        take(board_id, [name for _rank_, name in found
                        if base_name(name) == base_name(first)])
    for key in wanted:
        if key.startswith(PORT_PREFIX):
            base = board_id_of(key)[len(PORT_PREFIX):]
            take(PORT_PREFIX + base,
                 [n for n in free if base_name(n) == base])
    return result


class Device:
    def __init__(self, key: str, name: str):
        self.key = key
        self.name = name
        self.input = None
        self.output = None


class MidiRuntime(QObject):
    #: A board sent something: (device key, bytes). On the UI thread.
    received = pyqtSignal(str, bytes)
    connected = pyqtSignal(str)
    disconnected = pyqtSignal(str)
    #: Inputs of the computer changed (for the list of ports).
    ports_changed = pyqtSignal()

    _raw = pyqtSignal(str, bytes)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._ports = None
        self.devices: Dict[str, Device] = {}
        self.port_names: List[str] = []
        self.chosen: Dict[str, str] = {}
        self.wanted: tuple = ()
        self._refused: set = set()
        # The library calls on its own thread.
        self._raw.connect(self._on_raw, Qt.ConnectionType.QueuedConnection)
        self._timer = QTimer(self)
        self._timer.setInterval(SCAN_MS)
        self._timer.timeout.connect(self.scan)

    @property
    def available(self) -> bool:
        return self._ports is not None

    def start(self) -> None:
        self._ports = midi_ports.system_ports()
        if self._ports is not None:
            self.scan()
            self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        for key in list(self.devices):
            self._close(key)
        self._ports = None

    def scan(self) -> None:
        """Open boards that are new and let go of those that are gone."""
        if self._ports is None:
            return
        try:
            names = self._ports.inputs()
        except Exception as error:
            logger.warning("MIDI ports cannot be listed: %s", error)
            return
        found = find_devices(names, self.chosen, self.wanted)
        if names != self.port_names:
            self._refused.clear()       # its other program may be closed
        for key, device in list(self.devices.items()):
            if found.get(key) != device.name:
                self._close(key)
                self.disconnected.emit(key)
        for key, name in found.items():
            if key not in self.devices and name not in self._refused:
                self._open(key, name)
        if names != self.port_names:
            self.port_names = names
            self.ports_changed.emit()

    def send(self, key: str, data: bytes) -> None:
        device = self.devices.get(key)
        if device is None or device.output is None:
            return
        try:
            device.output.send(data)
        except Exception as error:      # unplugged: the scan closes it
            logger.warning("MIDI %s: %s", device.name, error)

    def _open(self, key: str, name: str) -> None:
        device = Device(key, name)
        try:
            device.input = self._ports.open_input(
                name, lambda data, key=key: self._raw.emit(key, data))
        except Exception as error:      # another program has it
            logger.warning("MIDI port %s cannot be opened: %s", name, error)
            self._refused.add(name)
            return
        try:
            output = self._output_for(key, name)
            if output is not None:
                device.output = self._ports.open_output(output)
        except Exception as error:
            logger.warning("MIDI port %s has no lights: %s", name, error)
        self.devices[key] = device
        self.connected.emit(key)

    def _output_for(self, key: str, input_name: str) -> Optional[str]:
        outputs = self._ports.outputs()
        same = [n for n in outputs if n == input_name] or [
            n for n in outputs if base_name(n) == base_name(input_name)]
        if same:
            return same[0]
        wanted = () if board_id_of(key) in all_boards() else (key,)
        return find_devices(outputs, {}, wanted).get(key)

    def _close(self, key: str) -> None:
        device = self.devices.pop(key)
        for port in (device.input, device.output):
            if port is not None:
                try:
                    port.close()
                except Exception as error:
                    logger.warning("MIDI %s: %s", device.name, error)

    def _on_raw(self, key: str, data: bytes) -> None:
        if key in self.devices:
            self.received.emit(key, data)
