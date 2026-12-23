"""The MIDI tab: choosing a board, assigning with the mouse and from the
board, and playing the drawing (gui/tabs/midi_tab.py)."""

import pytest
from PyQt6.QtCore import QMimeData, QPointF, Qt
from PyQt6.QtGui import QDropEvent
from PyQt6.QtTest import QTest

from config.models import Configuration
from gui.midi.board_view import FUNCTION_MIME
from gui.tabs.midi_tab import MidiTab
from tests.midi_fakes import FakePorts
from tests.unit.test_midi_controller import APC, PORT, _config
from tests.unit.test_midi_controller import live, ports     # noqa: F401
from utils.app_settings import app_settings
from utils.midi import ports as midi_ports
from utils.midi.boards import all_boards


@pytest.fixture
def tab(live):      # noqa: F811
    app_settings().remove("midi/board")
    app_settings().remove("midi/ports")
    tab = MidiTab(live.config, live)
    tab.resize(1200, 660)
    tab.show()
    tab.update_from_config()
    tab.on_tab_activated()
    yield tab
    tab.cleanup()
    tab.close()
    tab.deleteLater()


def at(tab, control_id):
    return tab.view.rect_of(tab.view.board().by_id[control_id]).center(
        ).toPoint()


def click(tab, control_id, modifier=Qt.KeyboardModifier.NoModifier):
    QTest.mouseClick(tab.view, Qt.MouseButton.LeftButton, modifier,
                     at(tab, control_id))


def click_function(tab, function_id):
    tab.list.itemClicked.emit(tab._items[function_id], 0)


def functions(tab, *ids):
    return [tab.midi.function_of(tab.key, tab.view.board().by_id[i])
            for i in ids]


def test_a_layout_is_made_without_a_board(tab):
    """No MIDI at all here (conftest): every board can be chosen."""
    offered = [tab.board_combo.itemData(i)
               for i in range(tab.board_combo.count())]
    assert set(all_boards()) <= set(offered)
    assert tab.key == APC and tab.connected_chip.text() == "NOT CONNECTED"
    other = next(b for b in all_boards() if b != APC)
    tab.board_combo.setCurrentIndex(offered.index(other))
    tab.board_combo.activated.emit(offered.index(other))
    assert tab.view.board() is all_boards()[other]
    assert app_settings().value("midi/board") == other
    assert tab.config.midi_boards == {}         # looking is no change


def test_click_a_pad_then_a_function(tab):
    click(tab, "pad.1")
    assert tab.view.selected == ["pad.1"]
    assert tab.control_title.text() == "WHITE"
    click_function(tab, "flash:Back")
    assert functions(tab, "pad.1") == ["flash:Back"]
    assert tab.config.midi_boards[APC].pages[0]["pad.1"] == "flash:Back"
    # The next pad is ready for the next function.
    assert tab.view.selected == ["pad.2"]
    click_function(tab, "tap")
    assert functions(tab, "pad.1", "pad.2") == ["flash:Back", "tap"]
    tab.undo_btn.click()
    tab.undo_btn.click()
    assert functions(tab, "pad.1", "pad.2") == ["colour:white",
                                                "colour:amber"]
    assert tab.config.midi_boards == {}
    assert not tab.undo_btn.isEnabled()


def test_drag_over_pads_fills_them_in_order(tab):
    start, end = at(tab, "pad.1"), at(tab, "pad.4")
    QTest.mousePress(tab.view, Qt.MouseButton.LeftButton, pos=start)
    QTest.mouseMove(tab.view, end)
    QTest.mouseRelease(tab.view, Qt.MouseButton.LeftButton, pos=end)
    assert tab.view.selected == ["pad.1", "pad.2", "pad.3", "pad.4"]
    click_function(tab, "shape:diamond")
    assert functions(tab, "pad.1", "pad.2", "pad.3", "pad.4") == [
        "shape:diamond", "shape:square", "shape:triangle",
        "shape:lissajous"]


def test_ctrl_click_adds_and_delete_removes(tab):
    click(tab, "pad.1")
    click(tab, "pad.3", Qt.KeyboardModifier.ControlModifier)
    assert tab.view.selected == ["pad.1", "pad.3"]
    QTest.keyClick(tab.view, Qt.Key.Key_Delete)
    assert functions(tab, "pad.1", "pad.2", "pad.3") == [
        "", "colour:amber", ""]


def test_a_function_is_dragged_onto_a_pad(tab):
    item = tab._items["dbo"]
    data = tab.list.mimeData([item])
    assert isinstance(data, QMimeData) and data.hasFormat(FUNCTION_MIME)
    for target in ("pad.10", "fader.1"):
        tab.view._drop = target
        tab.view.dropEvent(QDropEvent(
            QPointF(at(tab, target)), Qt.DropAction.CopyAction, data,
            Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    assert functions(tab, "pad.10", "fader.1") == ["dbo", "submaster:Front"]


def test_only_what_fits_is_offered(tab):
    click(tab, "fader.1")
    shown = [f for f, item in tab._items.items() if not item.isHidden()]
    assert "grand" in shown and "dbo" not in shown
    click(tab, "pad.1")
    tab.search.setText("flash bac")
    shown = [f for f, item in tab._items.items() if not item.isHidden()]
    assert shown == ["flash:Back"]


def test_shift_cannot_be_assigned(tab):
    click(tab, "shift")
    assert tab.view.selected == []
    assert "itself" in tab.view.describe(tab.view.board().by_id["shift"])


def test_pages_and_default_layout(tab):
    tab.page_buttons[2].click()
    assert tab.midi.page(APC) == 2
    click(tab, "pad.1")
    click_function(tab, "go")
    assert tab.config.midi_boards[APC].pages[2]["pad.1"] == "go"
    tab.page_buttons[0].click()
    tab.clear_btn.click()
    assert tab.config.midi_boards[APC].pages[0] == {}
    assert tab.config.midi_boards[APC].shared      # edge buttons stay
    tab.default_btn.click()
    assert tab.config.midi_boards == {}
    assert functions(tab, "pad.1") == ["colour:white"]
    tab.undo_btn.click()
    assert tab.config.midi_boards[APC].pages[2]["pad.1"] == "go"


def test_play_works_the_live_tab(tab, live):    # noqa: F811
    tab.play_btn.click()
    click(tab, "track.2")
    assert live.state.selected == {"Movers"}
    pad = next(c.id for c in tab.view.board().controls
               if tab.midi.function_of(APC, c) == "flash:Front")
    QTest.mousePress(tab.view, Qt.MouseButton.LeftButton, pos=at(tab, pad))
    assert live.state.flash == {"Front"}
    tab.hide()      # another tab while the mouse is down
    assert live.state.flash == set()
    tab.show()
    fader = tab.view.board().by_id["fader.9"]
    track, _name = tab.view._fader_parts(fader, tab.view.rect_of(fader))
    QTest.mouseClick(tab.view, Qt.MouseButton.LeftButton,
                     pos=track.center().toPoint())
    assert 45 <= live.state.grandmaster <= 55
    assert functions(tab, "track.2") == ["select:Movers"]


def test_a_key_of_the_board_selects_it_here(tab, live, ports):  # noqa: F811
    tab.midi.start()
    assert tab.connected_chip.text() == "CONNECTED"
    board = ports.boards[PORT]
    board.note(112)
    QTest.qWait(1)
    assert tab.view.selected == ["scene.1"] and not live.state.dbo
    tab.on_tab_deactivated()        # off the tab the board works again
    board.note(112)
    QTest.qWait(1)
    assert live.state.dbo


def test_a_board_that_is_plugged_in_is_shown(tab, live, monkeypatch):   # noqa: F811
    fake = FakePorts()
    monkeypatch.setattr(midi_ports, "system_ports", lambda: fake)
    other = next(b for b in all_boards().values() if b.ports and b.id != APC)
    tab.midi.start()
    fake.plug(other.ports[0])
    tab.midi.runtime.scan()
    assert tab.key == other.id
    assert "connected" in tab.board_combo.currentText()


def test_the_port_can_be_chosen_by_hand(tab, live, monkeypatch):    # noqa: F811
    fake = FakePorts("USB MIDI Interface 20:0")
    monkeypatch.setattr(midi_ports, "system_ports", lambda: fake)
    tab.midi.start()
    assert not tab.midi.connected(APC)
    index = tab.port_combo.findData("USB MIDI Interface")
    tab.port_combo.setCurrentIndex(index)
    tab.port_combo.activated.emit(index)
    assert tab.midi.connected(APC)
    assert app_settings().value("midi/ports") == {APC: "USB MIDI Interface"}
    # A port without a drawing is offered as a board, too.
    fake.plug("Strange Box 24:0")
    tab.midi.runtime.scan()
    assert tab.board_combo.findData("port:Strange Box") >= 0


def test_another_project_brings_its_own_layout(tab, live):  # noqa: F811
    click(tab, "pad.1")
    click_function(tab, "go")
    tab.config = live.config = _config([("Solo", "#d9a441", 1)])
    live.update_from_config()
    tab.update_from_config()
    assert functions(tab, "pad.1", "track.1") == ["colour:white",
                                                  "select:Solo"]
    assert not tab.undo_stack.canUndo()


def test_an_empty_project_works(qapp):
    from gui.tabs.live_tab import LiveTab
    live_tab = LiveTab(Configuration())
    tab = MidiTab(live_tab.config, live_tab)
    tab.show()
    tab.on_tab_activated()
    assert not tab.grab().isNull()
    tab.cleanup()
    tab.close()


def test_the_drawing_shows_the_light_the_board_has():
    from utils.midi.boards import parse_board
    from utils.midi.lights import DIM, OFF, ON, Look, shown
    from tests.unit.test_midi_boards import raw_board
    group = {**raw_board()["groups"][0], "led": "l"}
    board = parse_board(raw_board(groups=[group], leds={"l": {"colours": [
        ["#00ff00", 1], ["#ff0000", 3]]}}))
    pad = board.controls[0]
    assert shown(pad, Look(ON, "#ff2850")) == Look(ON, "#ff0000")
    assert shown(pad, Look(DIM, "#ff2850")).state == OFF
