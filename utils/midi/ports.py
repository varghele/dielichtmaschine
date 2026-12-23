"""The MIDI ports of the computer, through python-rtmidi.

The app runs without the library and without MIDI: ``system_ports()`` is
then None. Tests use a fake with the same methods.
"""

import logging
import re
import time
from typing import Callable, List, Optional

logger = logging.getLogger(__name__)

CLIENT_NAME = "Lichtmaschine"
_IGNORED = (CLIENT_NAME.lower(), "midi through", "microsoft gs wavetable")


def base_name(port_name: str) -> str:
    """The name without the number the system adds, which changes with
    every plug ("APC mini mk2 28:0" on Linux, "APC mini mk2 1" on
    Windows)."""
    return re.sub(r"\s+\d+(:\d+)?$", "", port_name)


def _names(port) -> List[str]:
    """The library asks for one name after the other and fails when a port
    of another program goes away in between."""
    for _attempt in range(4):
        try:
            return port.get_ports()
        except Exception:
            time.sleep(0.005)
    return port.get_ports()


class RtMidiPorts:
    def __init__(self, rtmidi):
        self._rtmidi = rtmidi
        self._in = rtmidi.MidiIn(name=CLIENT_NAME)
        self._out = rtmidi.MidiOut(name=CLIENT_NAME)

    @staticmethod
    def _useful(names) -> List[str]:
        return [n for n in names if not n.lower().startswith(_IGNORED)]

    def inputs(self) -> List[str]:
        return self._useful(_names(self._in))

    def outputs(self) -> List[str]:
        return self._useful(_names(self._out))

    def open_input(self, name: str, received: Callable[[bytes], None]):
        """Open a port; ``received`` runs on the thread of the library.
        The result has ``close()``."""
        port = self._open(self._rtmidi.MidiIn, name, "in")
        port.ignore_types(sysex=False)
        port.set_callback(lambda event, _data: received(bytes(event[0])))
        return _Port(port)

    def open_output(self, name: str):
        """Open a port; the result has ``send(bytes)`` and ``close()``."""
        return _Port(self._open(self._rtmidi.MidiOut, name, "out"))

    @staticmethod
    def _open(kind, name: str, own_name: str):
        """The library opens a port by its place in the list. Another
        program can change that list meanwhile, and then this is some
        other device: look again after opening."""
        for _attempt in range(5):
            port = kind(name=CLIENT_NAME)
            before = _names(port)
            place = before.index(name)
            port.open_port(place, own_name)
            if _names(port)[:place + 1] == before[:place + 1]:
                return port
            _Port(port).close()
        raise OSError(f"the MIDI ports keep changing: {name}")


class _Port:
    def __init__(self, port):
        self._port = port

    def send(self, data: bytes) -> None:
        self._port.send_message(data)

    def close(self) -> None:
        if hasattr(self._port, "cancel_callback"):
            self._port.cancel_callback()
        self._port.close_port()
        self._port.delete()


def system_ports() -> Optional[RtMidiPorts]:
    try:
        import rtmidi
        return RtMidiPorts(rtmidi)
    except ImportError:
        logger.warning("python-rtmidi is not installed: no MIDI boards")
    except Exception as error:      # no ALSA sequencer, no MIDI service
        logger.warning("MIDI is not available: %s", error)
    return None
