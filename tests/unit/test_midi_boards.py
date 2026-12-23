"""The MIDI layers without a window: board files, messages, lights,
faders that take over, and finding the boards (utils/midi/)."""

import json
import os
import time

import pytest

from tests.midi_fakes import FakePorts
from utils.midi import ports as midi_ports
from utils.midi.boards import (BoardError, all_boards, board_for_port,
                               boards_dir, load_board, parse_board)
from utils.midi.lights import (BLINK, DIM, OFF, ON, BoardLights, Look,
                               light_messages, nearest)
from utils.midi.messages import (Takeover, build_message, encoder_step,
                                 parse_message)
from utils.midi.runtime import MidiRuntime, find_devices

APC = "akai-apc-mini-mk2"
BOARD_FILES = sorted(n for n in os.listdir(boards_dir())
                     if n.endswith(".json") and not n.startswith("_"))


@pytest.fixture
def apc():
    return all_boards()[APC]


# -- board files ------------------------------------------------------------

@pytest.mark.parametrize("name", BOARD_FILES)
def test_the_board_file_is_usable(name):
    board = load_board(os.path.join(boards_dir(), name))
    assert board.controls
    # Its lights can all be switched.
    for control in board.controls:
        for state in (OFF, DIM, ON, BLINK):
            for message in light_messages(control, Look(state, "#ff2850")):
                assert max(message[1:-1] if message[0] == 0xF0
                           else message[1:]) < 128


def test_every_board_is_found_by_its_own_port_names():
    for board in all_boards().values():
        for text in board.ports:
            found = board_for_port(text)
            # Two boards of one maker can share a name (WORLDE): then the
            # user chooses.
            assert found.port_rank(text) == board.port_rank(text) > 0, text
            assert found is board or found.maker == board.maker, text


def raw_board(**changes):
    raw = {"id": "x", "maker": "M", "model": "X", "size": [4, 2],
           "verified": "document", "sources": ["s"],
           "groups": [{"id": "pad", "kind": "pad", "x": 0, "y": 0, "w": 0.9,
                       "h": 0.9, "cols": 2, "msg": "note",
                       "numbers": [1, 2]}]}
    raw.update(changes)
    return raw


@pytest.mark.parametrize("change, text", [
    ({"size": [1, 1]}, "outside"),
    ({"verified": "maybe"}, "verified"),
    ({"colour": 1}, "unknown"),
    ({"groups": [{**raw_board()["groups"][0], "numbers": [1, 1]}]}, "share"),
    ({"groups": [{**raw_board()["groups"][0], "numbers": [1]}]}, "numbers"),
    ({"groups": [{**raw_board()["groups"][0], "dx": 0.5}]}, "overlap"),
    ({"groups": [{**raw_board()["groups"][0], "led": "no"}]}, "led"),
])
def test_a_wrong_board_file_is_refused(change, text):
    parse_board(raw_board())
    with pytest.raises(BoardError, match=text):
        parse_board(raw_board(**change))


def test_a_broken_file_leaves_the_other_boards(tmp_path, monkeypatch):
    from utils.midi import boards
    (tmp_path / "x.json").write_text(json.dumps(raw_board()))
    (tmp_path / "y.json").write_text("{")
    monkeypatch.setattr(boards, "boards_dir", lambda: str(tmp_path))
    boards.all_boards.cache_clear()
    try:
        assert list(boards.all_boards()) == ["x"]
    finally:
        boards.all_boards.cache_clear()


# -- messages ----------------------------------------------------------------

def test_messages_both_ways():
    assert parse_message(b"\x90\x05\x7f") == (("note", 1, 5), 127)
    assert parse_message(b"\x83\x05\x40") == (("note", 4, 5), 0)
    assert parse_message(b"\xb0\x30\x10") == (("cc", 1, 48), 16)
    assert parse_message(b"\xe1\x01\x02") == (("pitch", 2, 0), 257)
    assert parse_message(b"\xf8") is None
    assert build_message(("pitch", 2, 0), 257) == b"\xe1\x01\x02"


def test_encoders_turn_both_ways(apc):
    from dataclasses import replace
    knob = apc.controls[0]
    for relative, right, left in (("twos", 1, 127), ("offset", 65, 63),
                                  ("sign", 1, 65), ("updown", 1, 0)):
        control = replace(knob, kind="encoder", relative=relative)
        assert encoder_step(control, right) == 1
        assert encoder_step(control, left) == -1


class TestTakeover:
    def test_a_fader_waits_until_it_passes_the_level(self):
        fader = Takeover()
        assert fader.move(10, 60) is None
        assert fader.move(40, 60) is None
        assert fader.move(63, 60) == 63
        assert fader.move(20, 63) == 20         # follows from now on

    def test_it_waits_again_after_the_mouse_moved_the_level(self):
        fader = Takeover()
        fader.move(50, 50)
        assert fader.move(52, 50) == 52
        assert fader.move(53, 90) is None
        assert not fader.caught(90)
        assert fader.move(95, 90) == 95

    def test_a_known_position_catches_on_the_way(self):
        fader = Takeover(position=0)
        assert fader.move(99, 50) == 99


# -- lights -------------------------------------------------------------------

def test_apc_pads_take_exact_colours(apc):
    pad = apc.by_id["pad.57"]                   # bottom left: note 0
    assert pad.address == ("note", 1, 0)
    assert light_messages(pad, Look(ON, "#ff2850")) == [bytes(
        (0xF0, 0x47, 0x7F, 0x4F, 0x24, 0, 8, 0, 0, 1, 127, 0, 0x28, 0, 0x50,
         0xF7))]
    dim, = light_messages(pad, Look(DIM, "#ff2850"))
    assert dim[9:15] == bytes((0, 38, 0, 6, 0, 12))
    assert light_messages(pad, Look(OFF)) == [bytes((0x96, 0, 0))]
    blink, = light_messages(pad, Look(BLINK, "#ff0000"))
    assert blink == bytes((0x90 | apc.by_id["pad.1"].led.blink_ch - 1, 0, 5))


def test_apc_edge_buttons_are_off_until_active(apc):
    track = apc.by_id["track.1"]
    for state, value in ((OFF, 0), (DIM, 0), (ON, 1), (BLINK, 2)):
        assert light_messages(track, Look(state)) == [bytes(
            (0x90, 100, value))]


def test_the_nearest_colour_is_never_black():
    colours = (("#000000", 0), ("#00ff00", 1), ("#ff0000", 3),
               ("#ffff00", 5))
    assert nearest(colours, "#ff2850") == 3
    assert nearest(colours, "#ffb43c") == 5
    assert nearest(colours, "#000040") != 0


def test_a_full_colour_table_has_the_dark_shades():
    pad = all_boards()["wolfmix-wing"].by_id["pad.1"]
    table = {value: colour for colour, value in pad.led.colours}
    (on,), (dim,) = (light_messages(pad, Look(state, "#ff0000"))
                     for state in (ON, DIM))
    assert on[:2] == dim[:2] == bytes((0x90, 32))
    assert (table[on[2]], table[dim[2]]) == ("#ff0000", "#590000")


def test_only_changes_are_sent(apc):
    sent = []
    lights = BoardLights(apc, sent.append)
    looks = {"pad.1": Look(ON, "#ff0000"), "track.1": Look(ON)}
    lights.show(looks)
    assert len(sent) == 80                      # every light once
    sent.clear()
    lights.show(looks)
    assert sent == []
    lights.show({**looks, "track.1": Look(DIM)})
    assert sent == [bytes((0x90, 100, 0))]
    sent.clear()
    lights.dark()
    assert sent == [bytes((0x96, 56, 0))]


def test_a_colour_after_blinking_ends_the_blinking_first(apc):
    sent = []
    lights = BoardLights(apc, sent.append)
    lights.show({"pad.1": Look(BLINK, "#ff0000")})
    sent.clear()
    lights.show({"pad.1": Look(ON, "#ff0000")})
    assert sent[0] == bytes((0x96, 56, 0)) and sent[1][0] == 0xF0


def test_a_moved_motor_fader_is_not_sent_its_own_level():
    raw = raw_board(groups=[{"id": "f", "kind": "fader", "x": 0, "y": 0,
                             "w": 1, "h": 2, "msg": "cc", "numbers": [7],
                             "motor": True}])
    board = parse_board(raw)
    sent = []
    lights = BoardLights(board, sent.append)
    lights.set_level(board.controls[0], 100)
    assert sent == [bytes((0xB0, 7, 127))]
    lights.level_came_in(board.controls[0], 64)
    lights.set_level(board.controls[0], 50)     # what the hand has set
    assert len(sent) == 1
    lights.set_level(board.controls[0], 20)
    assert sent[1:] == [bytes((0xB0, 7, 25))]


# -- finding boards ------------------------------------------------------------

LINUX = ["APC mini mk2:APC mini mk2 APC mini mk2 Contr 28:0",
         "APC mini mk2:APC mini mk2 APC mini mk2 Notes 28:1"]


def test_the_right_port_of_the_board_is_taken():
    assert find_devices(LINUX, {}) == {APC: LINUX[0]}
    windows = ["MIDIIN2 (APC mini mk2) 0", "APC mini mk2 1"]
    assert find_devices(windows, {}) == {APC: windows[1]}


def test_two_boards_of_a_kind_and_an_unknown_one():
    second = LINUX[0].replace("28", "32")
    names = [*LINUX, second, "Strange Box 20:0"]
    assert find_devices(names, {}) == {APC: LINUX[0], APC + "#2": second}
    assert find_devices(names, {}, ("port:Strange Box",))[
        "port:Strange Box"] == "Strange Box 20:0"


def test_a_port_chosen_by_hand_wins():
    names = [*LINUX, "USB MIDI Interface 20:0"]
    assert find_devices(names, {APC: "USB MIDI Interface"}) == {
        APC: "USB MIDI Interface 20:0"}


class Heard:
    def __init__(self, runtime):
        self.log = []
        runtime.connected.connect(lambda k: self.log.append(("on", k)))
        runtime.disconnected.connect(lambda k: self.log.append(("off", k)))
        runtime.received.connect(lambda k, d: self.log.append((k, d)))


@pytest.fixture
def fake(monkeypatch, qapp):
    ports = FakePorts()
    monkeypatch.setattr(midi_ports, "system_ports", lambda: ports)
    return ports


def test_a_board_comes_goes_and_comes_back(fake, qapp):
    runtime = MidiRuntime()
    heard = Heard(runtime)
    runtime.start()
    board = fake.plug(LINUX[0])
    runtime.scan()
    board.note(5)
    qapp.processEvents()
    fake.unplug(LINUX[0])
    runtime.scan()
    runtime.send(APC, b"\x90\x00\x00")          # nobody there: no error
    # The system gives it another number.
    again = fake.plug(LINUX[0].replace("28", "36"))
    runtime.scan()
    runtime.send(APC, b"\x90\x00\x01")
    assert again.sent == [b"\x90\x00\x01"]
    assert heard.log == [("on", APC), (APC, b"\x90\x05\x7f"), ("off", APC),
                         ("on", APC)]
    runtime.stop()
    assert again.received is None


def test_a_port_in_use_is_tried_again_after_a_new_plug(fake):
    runtime = MidiRuntime()
    fake.plug(LINUX[0])
    fake.busy.add(LINUX[0])
    runtime.start()
    assert runtime.devices == {}
    fake.busy.clear()
    runtime.scan()
    assert runtime.devices == {}                # not every second
    fake.unplug(LINUX[0])
    runtime.scan()
    fake.plug(LINUX[0])
    runtime.scan()
    assert list(runtime.devices) == [APC]
    runtime.stop()


def test_without_midi_the_app_runs(qapp):
    runtime = MidiRuntime()                     # conftest: no ports
    runtime.start()
    assert not runtime.available
    runtime.scan()
    runtime.stop()


def test_the_port_list_changes_while_a_port_is_opened():
    """Another program closes its port between looking up and opening."""
    lists = [None, ["Synth", "APC"], ["APC"], ["APC"], ["APC"]]
    opened, closed = [], []

    class Out:
        def __init__(self, name):
            pass

        def get_ports(self):
            names = lists.pop(0)
            if names is None:
                raise RuntimeError("error looking for port name!")
            return names

        def open_port(self, place, _name):
            opened.append(place)

        def close_port(self):
            closed.append(self)

        def delete(self):
            pass

    class Library:
        MidiIn = MidiOut = Out

    ports = midi_ports.RtMidiPorts(Library)
    ports.open_output("APC")
    assert opened == [1, 0] and len(closed) == 1


def test_real_ports_of_the_system(qapp, monkeypatch):
    """A board made of virtual ports, over the real MIDI of the system."""
    rtmidi = pytest.importorskip("rtmidi")
    if midi_ports.real_system_ports() is None:
        pytest.skip("no MIDI on this computer")
    # The ports are those of the whole computer: another run of this test
    # must not find ours.
    name = f"APC mini mk2 APC mini mk2 Contr {os.getpid()}"
    got = []
    try:
        board_out = rtmidi.MidiOut(name=name)
        board_out.open_virtual_port(name)
        board_in = rtmidi.MidiIn(name=name)
        board_in.open_virtual_port(name)
    except Exception as error:
        pytest.skip(f"no virtual ports: {error}")
    board_in.ignore_types(sysex=False)
    board_in.set_callback(lambda event, _d: got.append(bytes(event[0])))

    class OurPorts(midi_ports.RtMidiPorts):
        @staticmethod
        def _useful(names):
            return [n for n in names if str(os.getpid()) in n]

    monkeypatch.setattr(midi_ports, "system_ports", lambda: OurPorts(rtmidi))
    runtime = MidiRuntime()
    heard = Heard(runtime)

    def wait(condition):
        end = time.monotonic() + 5
        while not condition() and time.monotonic() < end:
            qapp.processEvents()
            time.sleep(0.005)
        assert condition(), (got, heard.log, list(runtime.devices))

    try:
        runtime.start()
        wait(lambda: APC in runtime.devices)
        board_out.send_message([0x90, 7, 127])
        wait(lambda: (APC, b"\x90\x07\x7f") in heard.log)
        sysex = bytes((0xF0, 0x47, 0x7F, 0x4F, 0x24, 0, 8, 0, 0, 1, 127, 0,
                       0, 0, 0, 0xF7))
        runtime.send(APC, sysex)
        wait(lambda: got == [sysex])
    finally:
        runtime.stop()
        for port in (board_in, board_out):
            port.close_port()
            port.delete()
