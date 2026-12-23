"""A simulated board works the real Live tab, and shows its state
(gui/midi/)."""

import pytest
from PyQt6.QtTest import QTest

from config.models import Configuration, MidiBoardMap, Spot
from gui.midi.controller import MidiController
from gui.midi.functions import LEVEL
from gui.midi.layouts import default_layout, fits, paged
from gui.tabs.live_tab import LiveTab
from tests.midi_fakes import FakePorts
from tests.unit.test_live_tab import _config
from utils.midi import ports as midi_ports
from utils.midi.boards import all_boards
from utils.midi.lights import BLINK, DIM, OFF, ON, Look, light_messages

APC = "akai-apc-mini-mk2"
PORT = "APC mini mk2 Contr 28:0"
GROUPS = [("Front", "#d9a441", 4), ("Movers", "#c95fd0", 2, "MH"),
          ("Back", "#4ecbd4", 4)]


@pytest.fixture
def ports(monkeypatch):
    fake = FakePorts(PORT)
    monkeypatch.setattr(midi_ports, "system_ports", lambda: fake)
    return fake


@pytest.fixture
def live(qapp):
    config = _config(GROUPS)
    config.spots = {"Drums": Spot(name="Drums", x=0, y=1, z=0)}
    tab = LiveTab(config)
    from riffs.riff_library import RiffLibrary
    tab.set_effect_library(RiffLibrary())
    yield tab
    tab.deleteLater()


@pytest.fixture
def midi(live, ports):
    controller = MidiController(live)
    controller.start()
    yield controller
    controller.stop()


@pytest.fixture
def apc(ports, midi):
    board = ports.boards[PORT]
    board.take()
    return board


def control_of(midi, function, key=APC):
    """The control with this function on the page shown."""
    return next(c for c in midi.board(key).controls
                if midi.function_of(key, c) == function)


def settle(midi):
    """Until the messages are handled and the board shows the result."""
    QTest.qWait(1)
    while midi._level_timer.isActive() or midi._show_timer.isActive():
        QTest.qWait(1)


def press(midi, board, function, value=127):
    board.note(control_of(midi, function).address[2], value)
    settle(midi)


def test_the_default_layout_of_the_sketch(midi):
    board = all_boards()[APC]
    page = midi.map(APC).pages[0]

    def line(number):
        return [page.get(f"pad.{number * 8 + n}", "") for n in range(1, 9)]
    assert line(0)[:3] == ["colour:white", "colour:amber", "colour:red"]
    assert line(1) == ["colour:mag_amber", "colour_fx:rainbow", "fade:snap",
                       "fade:0.5s", "fade:2s", "fade:4s", "fade:1bar",
                       "fade:4bars"]
    assert "position:mark:Drums" in line(2)
    assert line(3)[0] == "shape:circle"
    assert line(4)[0].startswith("intensity:")
    assert line(5)[0] == "effect:pulse_sweep"
    assert line(6)[:2] == ["look:roll", "look:wave"]
    assert line(7)[:3] == ["flash:Front", "flash:Movers", "flash:Back"]
    shared = midi.map(APC).shared
    assert [shared.get(f"track.{n}") for n in range(1, 9)] == [
        "select:Front", "select:Movers", "select:Back", "select_all", None,
        "page:1", "page:2", "page:3"]
    assert shared["scene.1"] == "dbo" and shared["fader.9"] == "grand"
    assert shared["fader.2"] == "submaster:Movers"
    assert shared["fader.7"] == "strobe_rate"
    assert board.by_id["shift"].id not in shared


@pytest.mark.parametrize("board_id", sorted(all_boards()))
def test_every_board_gets_a_layout_that_works(midi, board_id):
    board = all_boards()[board_id]
    layout = default_layout(board, midi.functions)
    assigned = {**layout.shared, **layout.pages[0]}
    assert assigned
    for table in (*layout.pages, layout.shared):
        for control_id, function_id in table.items():
            control = board.by_id[control_id]
            function = midi.functions.by_id[function_id]
            assert fits(control, function) and not control.fixed
            assert paged(control) == (table is not layout.shared)
    keys = [c for c in board.controls if not c.is_level and not c.fixed]
    if len(keys) >= 6:
        assert "select:Front" in assigned.values()
    if any(c.kind == "fader" for c in board.controls):
        assert "grand" in assigned.values()


def test_a_look_from_the_board(midi, apc, live):
    press(midi, apc, "select:Movers")
    press(midi, apc, "look:wave")
    assert live.state.looks == {"Movers": "wave"}
    assert midi.functions.look("look:wave", 0) == Look(ON, "#c0ff00")
    live._queue_latch_btn.setChecked(True)
    press(midi, apc, "look:roll")
    assert midi.functions.look("look:roll", 0) == Look(BLINK, "#c0ff00")


def test_a_saved_text_from_the_board(midi, apc, live):
    from config.models import SavedLook
    before = [dict(page) for page in midi.map(APC).pages]
    live.config.look_pool = {"Hi: you": SavedLook("text", look_text="HI")}
    midi.follow_project()
    page = next(n for n, page in enumerate(midi.map(APC).pages)
                if "look:pool:Hi: you" in page.values())
    assert midi.functions.label("look:pool:Hi: you") == "Hi: you"
    # It comes last: what was on the pads stays where it was.
    after = midi.map(APC).pages
    assert all(after[n].get(pad) == function
               for n, table in enumerate(before)
               for pad, function in table.items())
    assert page > 0
    live.state.toggle_group("Movers")
    midi.functions.press("look:pool:Hi: you")
    assert live.state.looks == {"Movers": "pool:Hi: you"}
    assert midi.functions.look("look:pool:Hi: you", 0).state == ON


def test_selecting_and_colouring_from_the_board(midi, apc, live):
    press(midi, apc, "select:Movers")
    assert live.state.selected == {"Movers"}
    # Track button 2 is lit, and nothing else changed.
    assert apc.take() == [bytes((0x90, 101, 1))]
    red = control_of(midi, "colour:red")
    press(midi, apc, "colour:red")
    assert live.state.colours == {"Movers": "red"}
    assert apc.take() == light_messages(red, Look(ON, "#ff2850"))
    # The same change with the mouse: the board follows.
    live._on_colour_touched("red")
    settle(midi)
    assert live.state.colours == {}
    assert apc.take() == light_messages(red, Look(DIM, "#ff2850"))


def test_a_queued_effect_blinks(midi, apc, live):
    live.state.enqueue("composite", "ballad", "Ballad")
    settle(midi)
    ballad = control_of(midi, "effect:ballad")
    assert light_messages(ballad, Look(BLINK, "#00e070"))[0] in apc.take()
    press(midi, apc, "select_all")
    press(midi, apc, "go")
    assert midi.looks(APC)[ballad.id].state == ON
    assert live.state.next_up == []


def test_flash_ends_with_the_key_even_on_another_page(midi, apc, live):
    pad = control_of(midi, "flash:Front")
    apc.note(pad.address[2])
    settle(midi)
    assert live.state.flash == {"Front"}
    press(midi, apc, "page:2")
    assert midi.page(APC) == 1
    apc.note(pad.address[2], 0)
    settle(midi)
    assert live.state.flash == set()


def test_flash_ends_when_the_board_is_unplugged(midi, apc, ports, live):
    press(midi, apc, "flash:Front")
    press(midi, apc, "strobe")
    assert live.state.strobe_on
    ports.unplug(PORT)
    midi.runtime.scan()
    assert live.state.flash == set() and not live.state.strobe_on
    # Everything is sent again to the board that comes back.
    again = ports.plug(PORT)
    midi.runtime.scan()
    assert len(again.sent) >= 80


def test_a_fader_takes_over_without_a_jump(midi, apc, live):
    fader = control_of(midi, "submaster:Front")

    def move(value):
        apc.cc(fader.address[2], value)
        settle(midi)
    move(20)
    assert live.state.submasters["Front"] == 100
    assert midi.waiting_position(APC, fader) == pytest.approx(15.7, abs=0.1)
    move(127)
    assert live.state.submasters["Front"] == 100
    move(64)
    assert live.state.submasters["Front"] == 50
    assert midi.waiting_position(APC, fader) is None


def test_the_board_tells_where_its_faders_are(midi, apc, live):
    fader = control_of(midi, "submaster:Front")
    apc.send_to_app(0xF0, 0x47, 0x7F, 0x4F, 0x61, 0, 4, 0, *[127] * 8, 0xF7)
    settle(midi)
    assert midi.waiting_position(APC, fader) == 0
    apc.cc(fader.address[2], 127)       # from 0 past 100: it has it
    settle(midi)
    apc.cc(fader.address[2], 32)
    settle(midi)
    assert live.state.submasters["Front"] == 25


def test_many_fader_messages_are_one_change(midi, apc, live):
    changes = []
    live.state.state_changed.connect(lambda: changes.append(1))
    fader = control_of(midi, "grand")
    for value in range(127, 26, -1):
        apc.cc(fader.address[2], value)
    settle(midi)
    assert live.state.grandmaster == 21
    assert len(changes) <= 2


def test_the_soft_blackout_from_the_board(midi, apc, live):
    midi.map(APC).shared["scene.1"] = "blackout"
    midi.show_all()
    apc.note(0x70, 127)
    settle(midi)
    assert live.state.blackout and not live.state.dbo
    apc.note(0x70, 0)
    apc.note(0x70, 127)
    settle(midi)
    assert not live.state.blackout


def test_assigning_does_not_work_the_rig(midi, apc, live):
    picked = []
    midi.picked.connect(lambda key, control: picked.append(control))
    midi.assigning = APC
    press(midi, apc, "dbo")
    apc.cc(56, 0)
    settle(midi)
    assert picked == ["scene.1", "fader.9"]
    assert not live.state.dbo and live.state.grandmaster == 100


def test_what_is_gone_stays_assigned_and_dark(midi, apc, live):
    pad = control_of(midi, "flash:Back")
    midi.set_map(APC, midi.map(APC))        # the user's own by now
    del live.config.groups["Back"]
    live.update_from_config()
    midi.follow_project()
    assert midi.function_of(APC, pad) == "flash:Back"
    assert midi.functions.label("flash:Back") == "Back"
    assert midi.looks(APC)[pad.id].state == OFF
    apc.note(pad.address[2])
    settle(midi)
    assert live.state.flash == set()


def test_a_renamed_mark_keeps_its_key(live, midi):
    midi.set_map(APC, midi.map(APC))
    pad = control_of(midi, "position:mark:Drums")
    live.config.rename_spot("Drums", "Kit")
    midi.follow_project()
    assert midi.function_of(APC, pad) == "position:mark:Kit"
    assert midi.functions.label("position:mark:Kit") == "Kit"


def test_the_assignments_are_saved_with_the_project(tmp_path):
    config = Configuration()
    path = str(tmp_path / "x.lms")
    config.save(path)
    assert "midi_boards" not in open(path).read()
    config.midi_boards[APC] = MidiBoardMap(
        [{"pad.1": "colour:red"}], {"fader.1": "grand"})
    config.midi_boards["port:Box"] = MidiBoardMap(learned=["note.1.5"])
    config.save(path)
    loaded = Configuration.load(path)
    assert loaded.midi_boards == config.midi_boards
    assert len(loaded.midi_boards[APC].pages) == 3


def test_a_board_without_a_drawing_is_learned(live, ports, qapp):
    box = ports.plug("Strange Box 20:0")
    midi = MidiController(live)
    midi.start()
    key = "port:Strange Box"
    try:
        assert key not in midi.runtime.devices      # left to its owner
        midi.open_port(key)
        midi.assigning = key
        picked = []
        midi.picked.connect(lambda k, control: picked.append(control))
        box.note(36)
        box.cc(20, 127)
        box.cc(7, 50)
        box.note(36)
        settle(midi)
        assert picked == ["note.1.36", "key.1.20", "cc.1.7", "note.1.36"]
        board = midi.board(key)
        assert [c.is_level for c in board.controls] == [False, False, True]
        midi.assigning = None
        midi.map(key).pages[0]["note.1.36"] = "dbo"
        midi.show(key)
        box.take()
        box.note(36)
        settle(midi)
        assert live.state.dbo and box.take() == [bytes((0x90, 36, 127))]
    finally:
        midi.stop()


def test_the_board_is_dark_after_closing(midi, apc, live):
    press(midi, apc, "select_all")
    apc.take()
    midi.stop()
    assert bytes((0x90, 100, 0)) in apc.sent
    assert apc.received is None


def test_every_function_can_be_worked(midi, live):
    """No function of the list raises, and levels read back."""
    live.state.set_selection(["Movers"])
    for function in midi.functions.by_id.values():
        if function.mode == LEVEL:
            midi.functions.set_level(function.id, 30)
            assert midi.functions.level(function.id) == 30
        else:
            midi.functions.press(function.id)
            midi.functions.look(function.id, 0)
            midi.functions.release(function.id)


def test_a_change_of_the_live_state_costs_little(midi, live):
    import time
    started = time.perf_counter()
    for _ in range(20):
        midi.show(APC)
    assert (time.perf_counter() - started) / 20 < 0.02


def test_the_wolfmix_wing(live, ports):
    """Its group keys and faders differ by channel only, and its encoders
    send 1 and 0."""
    wing = ports.plug("WOLFMIX-WING 1")
    midi = MidiController(live)
    midi.start()
    key = "wolfmix-wing"
    try:
        assert midi.connected(key)
        layout = midi.map(key)
        assert layout.shared["group.2"] == "select:Movers"
        assert layout.shared["main"] == "grand"
        layout.shared["encoder.1"] = "strobe_rate"
        wing.note(51, 1, channel=2)
        wing.note(51, 0, channel=2)
        wing.cc(7, 127, channel=3)
        wing.cc(7, 64, channel=3)
        settle(midi)
        assert live.state.selected == {"Movers"}
        assert live.state.submasters["Back"] == 50
        rate = live.state.strobe_rate
        wing.cc(17, 1)
        wing.cc(17, 1)
        wing.cc(17, 0)
        settle(midi)
        assert live.state.strobe_rate == rate + 2
    finally:
        midi.stop()
