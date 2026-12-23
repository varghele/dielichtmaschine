"""The MIDI tab: a drawing of the board, and what each control does on the
Live tab (docs/midi-control-plan.md).

ASSIGN: pick a control in the drawing or press it on the board, then pick
its function. PLAY: the drawing works like the board. The tab is only the
surface of ``gui/midi/controller.py``, which runs without it.
"""

from copy import deepcopy
from typing import List, Optional

from PyQt6.QtCore import QCoreApplication, QMimeData, Qt, QTimer
from PyQt6.QtGui import QColor, QIcon, QPixmap, QUndoCommand, QUndoStack
from PyQt6.QtWidgets import (
    QAbstractItemView, QButtonGroup, QComboBox, QHBoxLayout, QLabel,
    QLineEdit, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget,
)

from config.models import MIDI_PAGES, MidiBoardMap
from gui.midi.board_view import FUNCTION_MIME, BoardView
from gui.midi.controller import BLINK_MS, MidiController
from gui.midi.functions import Function
from gui.midi.layouts import fits, paged
from gui.typography import DisplayLabel, MicroLabel, mono_font
from gui.ui_metrics import TEXT_MICRO, TEXT_TITLE
from gui.widgets.chip import Chip
from utils.app_settings import app_settings
from utils.midi.boards import Control, all_boards
from utils.midi.ports import base_name
from utils.midi.runtime import PORT_PREFIX, board_id_of

from .base_tab import BaseTab

BOARD_KEY = "midi/board"
FIRST_BOARD = "akai-apc-mini-mk2"
PANEL_WIDTH = 300
_FUNCTION_ROLE = Qt.ItemDataRole.UserRole


class _MapCommand(QUndoCommand):
    """One change of the assignments of a board. None is the default
    layout, which is not saved."""

    def __init__(self, tab: "MidiTab", key: str, page: int,
                 old: Optional[MidiBoardMap], new: Optional[MidiBoardMap]):
        super().__init__()
        self._tab, self._key, self._page = tab, key, page
        self._old, self._new = old, new

    def _set(self, value):
        self._tab.midi.set_map(self._key, deepcopy(value))
        self._tab.midi.set_page(self._key, self._page)

    def redo(self):
        self._set(self._new)

    def undo(self):
        self._set(self._old)


class _FunctionList(QTreeWidget):
    """The functions by section. One can be dragged onto a control."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setHeaderHidden(True)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragOnly)
        self.setIndentation(12)
        self.setUniformRowHeights(True)
        self.setExpandsOnDoubleClick(False)

    def mimeData(self, items):      # noqa: N802
        data = QMimeData()
        function = items[0].data(0, _FUNCTION_ROLE) if items else None
        if function:
            data.setData(FUNCTION_MIME, function.encode())
        return data


class MidiTab(BaseTab):
    def __init__(self, config, live_tab, parent=None, midi=None):
        self.midi = midi or MidiController(live_tab)
        self._key = ""
        self._items = {}
        self._shown_sections = None
        self.undo_stack = QUndoStack()
        super().__init__(config, parent)
        self.midi.setParent(self)
        self.undo_stack.setParent(self)
        self._blink_timer = QTimer(self)
        self._blink_timer.setInterval(BLINK_MS)
        self._blink_timer.timeout.connect(self._blink)
        saved = app_settings().value(BOARD_KEY) or FIRST_BOARD
        self.show_board(saved if saved in all_boards() else FIRST_BOARD)

    # -- building -----------------------------------------------------------------
    def setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self._build_strip())
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.view = BoardView()
        body.addWidget(self.view, 1)
        body.addWidget(self._build_panel())
        layout.addLayout(body, 1)
        self.status_label = MicroLabel("")
        self.status_label.setMinimumWidth(1)
        self.status_label.setContentsMargins(16, 6, 16, 6)
        layout.addWidget(self.status_label)

    def _build_strip(self) -> QWidget:
        strip = QWidget()
        strip.setProperty("role", "section-caption")
        strip.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        row = QHBoxLayout(strip)
        row.setContentsMargins(16, 8, 16, 8)
        row.setSpacing(8)
        row.addWidget(MicroLabel(QCoreApplication.translate("MidiTab", "Board")))
        self.board_combo = QComboBox()
        self.board_combo.setMaxVisibleItems(24)
        self.board_combo.setMinimumWidth(240)
        self.board_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.board_combo.setToolTip(QCoreApplication.translate(
            "MidiTab", "Choose a board to lay out. It does not have to be "
            "connected"))
        row.addWidget(self.board_combo)
        self.connected_chip = Chip("")
        row.addWidget(self.connected_chip)
        row.addSpacing(8)
        row.addWidget(MicroLabel(QCoreApplication.translate("MidiTab", "MIDI port")))
        self.port_combo = QComboBox()
        self.port_combo.setMinimumWidth(130)
        self.port_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.port_combo.setToolTip(QCoreApplication.translate(
            "MidiTab", "The board is found by its name. Choose the port "
            "yourself when it is not"))
        row.addWidget(self.port_combo, 1)
        row.addStretch(1)
        self.assign_btn, self.play_btn = (
            self._chip(QCoreApplication.translate("MidiTab", "ASSIGN"), QCoreApplication.translate(
                "MidiTab", "Pick a control here or on the board, then its "
                "function. The board does not work the rig meanwhile")),
            self._chip(QCoreApplication.translate("MidiTab", "PLAY"), QCoreApplication.translate(
                "MidiTab", "The drawing works like the board")))
        self._modes = self._exclusive(self.assign_btn, self.play_btn)
        self.assign_btn.setChecked(True)
        row.addWidget(self.assign_btn)
        row.addWidget(self.play_btn)
        row.addSpacing(8)
        self.page_label = MicroLabel(QCoreApplication.translate("MidiTab", "Pads"))
        row.addWidget(self.page_label)
        self.page_buttons = [
            self._chip(QCoreApplication.translate("MidiTab", "PAGE {0}").format(n + 1), QCoreApplication.translate(
                "MidiTab", "The pads have three pages. All other controls "
                "do the same on every page")) for n in range(MIDI_PAGES)]
        self._pages = self._exclusive(*self.page_buttons)
        for button in self.page_buttons:
            row.addWidget(button)
        return strip

    @staticmethod
    def _chip(text, tip) -> QPushButton:
        button = QPushButton(text)
        button.setProperty("role", "output-select")
        button.setFont(mono_font(TEXT_MICRO))
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setToolTip(tip)
        return button

    def _exclusive(self, *buttons) -> QButtonGroup:
        group = QButtonGroup(self)
        for number, button in enumerate(buttons):
            button.setCheckable(True)
            group.addButton(button, number)
        return group

    def _build_panel(self) -> QWidget:
        panel = QWidget()
        panel.setProperty("role", "card")
        panel.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        panel.setFixedWidth(PANEL_WIDTH)
        box = QVBoxLayout(panel)
        box.setContentsMargins(14, 12, 14, 12)
        box.setSpacing(8)
        self.control_title = DisplayLabel("", point_size=TEXT_TITLE)
        self.control_title.setMinimumWidth(1)
        box.addWidget(self.control_title)
        self.control_note = QLabel("")
        self.control_note.setWordWrap(True)
        self.control_note.setMinimumWidth(1)
        box.addWidget(self.control_note)
        self.search = QLineEdit()
        self.search.setPlaceholderText(QCoreApplication.translate("MidiTab", "Find a function"))
        self.search.setClearButtonEnabled(True)
        box.addWidget(self.search)
        self.list = _FunctionList()
        box.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.remove_btn = self._chip(QCoreApplication.translate("MidiTab", "UNASSIGN"), QCoreApplication.translate(
            "MidiTab", "Take the function off the selected controls (Del)"))
        self.undo_btn = self._chip(QCoreApplication.translate("MidiTab", "UNDO"), QCoreApplication.translate(
            "MidiTab", "Take back the last change on this tab"))
        row.addWidget(self.remove_btn)
        row.addWidget(self.undo_btn)
        box.addLayout(row)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.default_btn = self._chip(QCoreApplication.translate("MidiTab", "DEFAULT LAYOUT"), QCoreApplication.translate(
            "MidiTab", "Fill the board from the groups of the project"))
        self.clear_btn = self._chip(QCoreApplication.translate("MidiTab", "CLEAR PAGE"), QCoreApplication.translate(
            "MidiTab", "Take the functions off all pads of this page"))
        row.addWidget(self.default_btn)
        row.addWidget(self.clear_btn)
        box.addLayout(row)
        self.panel = panel
        return panel

    def connect_signals(self):
        self.board_combo.activated.connect(
            lambda _i: self.show_board(self.board_combo.currentData()))
        self.port_combo.activated.connect(self._port_chosen)
        self._modes.idClicked.connect(lambda _i: self._mode_changed())
        self._pages.idClicked.connect(
            lambda page: self.midi.set_page(self._key, page))
        self.search.textChanged.connect(lambda _t: self._filter())
        self.list.itemClicked.connect(self._item_clicked)
        self.remove_btn.clicked.connect(self.remove)
        self.undo_btn.clicked.connect(self.undo_stack.undo)
        self.undo_stack.canUndoChanged.connect(self.undo_btn.setEnabled)
        self.undo_btn.setEnabled(False)
        self.default_btn.clicked.connect(self.use_default_layout)
        self.clear_btn.clicked.connect(self.clear_page)
        self.view.selection_changed.connect(self._selection_changed)
        self.view.dropped.connect(self._dropped)
        self.view.remove_requested.connect(self.remove)
        self.view.pressed.connect(self._play_press)
        self.view.released.connect(self._play_release)
        self.view.level_moved.connect(self._play_level)
        self.midi.changed.connect(self._midi_changed)
        self.midi.picked.connect(self._picked)
        self.midi.boards_changed.connect(self._boards_changed)

    # -- the tab in the shell ---------------------------------------------------------
    def update_from_config(self):
        """The project, its groups or its marks changed."""
        if getattr(self, "_seen_config", None) is not self.config:
            self._seen_config = self.config
            self.undo_stack.clear()
        self.midi.follow_project()
        self._fill_functions()
        self._fill_boards()
        self.refresh()

    def on_tab_activated(self):
        self.update_from_config()
        self._mode_changed()
        self._blink_timer.start()

    def on_tab_deactivated(self):
        self._blink_timer.stop()
        self.midi.assigning = None

    def _blink(self):
        self.view.blink(not self.view.blink_on)

    # -- the board shown ----------------------------------------------------------------
    @property
    def key(self) -> str:
        return self._key

    def show_board(self, key: str) -> None:
        if not key:
            return
        self._key = key
        if key.startswith(PORT_PREFIX):
            self.midi.open_port(key)
        else:
            app_settings().setValue(BOARD_KEY, board_id_of(key))
        if self.midi.assigning is not None:
            self.midi.assigning = key
        self._fill_functions()
        self._fill_boards()
        self.view.set_board(self.midi.board(key))
        self.refresh()
        self._selection_changed()

    def _board_name(self, key: str) -> str:
        board_id, _hash, number = key.partition("#")
        board = all_boards().get(board_id)
        name = board.name if board else QCoreApplication.translate(
            "MidiTab", "{0} (no drawing)").format(
                board_id.removeprefix(PORT_PREFIX))
        return f"{name} ({number})" if number else name

    def _fill_boards(self) -> None:
        """Connected boards and those of the project first, then every
        board there is a drawing of, then ports without one."""
        first = [k for k in self.midi.keys()
                 if k.startswith(PORT_PREFIX) or board_id_of(k) in all_boards()]
        taken = {d.name for d in self.midi.runtime.devices.values()}
        ports = [PORT_PREFIX + base_name(n)
                 for n in self.midi.runtime.port_names if n not in taken]
        # The further ports of a board that has a drawing stay out.
        ports = [p for p in ports if not any(
            text.lower() in p.lower() for b in all_boards().values()
            for text in (*b.ports, *b.avoid_ports))]
        rest = [k for k in dict.fromkeys([*all_boards(), *ports, self._key])
                if k not in first]
        self.board_combo.clear()
        for number, key in enumerate([*first, *rest]):
            if number == len(first) and first:
                self.board_combo.insertSeparator(number)
            name = self._board_name(key)
            if self.midi.connected(key):
                name = QCoreApplication.translate(
                    "MidiTab", "{0} · connected").format(name)
            self.board_combo.addItem(name, key)
        self.board_combo.setCurrentIndex(self.board_combo.findData(self._key))
        self._fill_ports()

    def _fill_ports(self) -> None:
        board_id = board_id_of(self._key)
        self.port_combo.clear()
        self.port_combo.addItem(QCoreApplication.translate(
            "MidiTab", "Automatic"), "")
        chosen = self.midi.runtime.chosen.get(board_id, "")
        for base in dict.fromkeys(
                [*map(base_name, self.midi.runtime.port_names),
                 *([chosen] if chosen else [])]):
            self.port_combo.addItem(base, base)
        self.port_combo.setCurrentIndex(self.port_combo.findData(chosen))
        self.port_combo.setEnabled(board_id in all_boards())

    def _port_chosen(self, _index) -> None:
        self.midi.use_port(board_id_of(self._key),
                           self.port_combo.currentData())

    def _boards_changed(self) -> None:
        devices = list(self.midi.runtime.devices)
        fresh = [k for k in devices if k not in getattr(self, "_known", ())]
        self._known = devices
        if fresh and not self.midi.connected(self._key):
            self.show_board(fresh[0])
            return
        self._fill_boards()
        self.view.set_board(self.midi.board(self._key))
        self.refresh()

    # -- drawing what is ------------------------------------------------------------------
    def _midi_changed(self, key: str) -> None:
        if key in ("", self._key) and self.isVisible():
            self.refresh()

    def refresh(self) -> None:
        midi, key, board = self.midi, self._key, self.view.board()
        if board is None:
            return
        functions = {c.id: midi.function_of(key, c) for c in board.controls}
        used = {i: f for i, f in functions.items() if f}
        levels, waiting = {}, {}
        for control in board.controls:
            if control.is_level and control.id in used:
                level = midi.level_of(key, control)
                if level is not None:
                    levels[control.id] = level
                position = midi.waiting_position(key, control)
                if position is not None:
                    waiting[control.id] = position
        self.view.show_state(
            midi.looks(key),
            {i: midi.functions.label(f) for i, f in used.items()},
            {i for i, f in used.items() if f not in midi.functions.by_id},
            levels, waiting)
        self.page_buttons[midi.page(key)].setChecked(True)
        has_pads = any(paged(c) for c in board.controls)
        for widget in (self.page_label, *self.page_buttons, self.clear_btn):
            widget.setVisible(has_pads)
        self._show_status(board)
        self._show_control()

    def _show_status(self, board) -> None:
        connected = self.midi.connected(self._key)
        self.connected_chip.setText(
            QCoreApplication.translate("MidiTab", "Connected") if connected
            else QCoreApplication.translate("MidiTab", "Not connected"))
        self.connected_chip.set_variant("accent" if connected else "neutral")
        if not self.midi.runtime.available:
            text = QCoreApplication.translate("MidiTab", "MIDI is not available on this computer. A "
                      "layout can be made without it")
        elif self._key.startswith(PORT_PREFIX) and not board.controls:
            text = QCoreApplication.translate("MidiTab", "Press every key and move every fader once: "
                      "each one appears here")
        elif board.setup:
            text = board.setup
        elif self.assign_btn.isChecked():
            text = QCoreApplication.translate("MidiTab", "ASSIGN: the board does not work the rig")
        elif self.view._waiting:
            text = QCoreApplication.translate("MidiTab", "A fader drawn hollow takes over once it "
                      "passes the level")
        else:
            text = ""
        self.status_label.setText(text)
        self.status_label.setToolTip(text)

    def _controls(self) -> List[Control]:
        board = self.view.board()
        return [board.by_id[i] for i in self.view.selected] if board else []

    def _show_control(self) -> None:
        controls = self._controls()
        playing = self.play_btn.isChecked()
        if playing:
            title = QCoreApplication.translate("MidiTab", "Play")
            note = QCoreApplication.translate("MidiTab", "Click the drawing like the board. Choose "
                      "ASSIGN to change it.")
        elif not controls:
            title = QCoreApplication.translate("MidiTab", "No control selected")
            note = QCoreApplication.translate("MidiTab", "Click a control or press it on the board. "
                      "Drag over several to fill them in one go.")
        elif len(controls) == 1:
            function = self.midi.function_of(self._key, controls[0])
            title = (self.midi.functions.label(function) if function
                     else QCoreApplication.translate("MidiTab", "No function"))
            note = self.view.describe(controls[0])
        else:
            title = QCoreApplication.translate("MidiTab", "{0} controls").format(len(controls))
            note = QCoreApplication.translate("MidiTab", "Click the first function: the ones after "
                      "it follow on the other controls.")
        self.control_title.setText(title)
        self.control_note.setText(note)
        self.remove_btn.setEnabled(not playing and any(
            self.midi.function_of(self._key, c) for c in controls))
        self.default_btn.setEnabled(
            not playing and self._key in self.config.midi_boards
            and not self._key.startswith(PORT_PREFIX))
        self.clear_btn.setEnabled(not playing and bool(
            self.midi.map(self._key).pages[self.midi.page(self._key)]))
        self.undo_btn.setEnabled(not playing and self.undo_stack.canUndo())

    # -- the list of functions ----------------------------------------------------------------
    def _fill_functions(self) -> None:
        sections = self.midi.functions.sections
        if sections == self._shown_sections:
            return
        self._shown_sections = sections
        self.list.clear()
        self._items = {}
        for section in sections:
            top = QTreeWidgetItem(self.list, [section.title])
            top.setFlags(Qt.ItemFlag.ItemIsEnabled)
            top.setExpanded(True)
            for function in section.functions:
                item = QTreeWidgetItem(top, [function.label])
                item.setData(0, _FUNCTION_ROLE, function.id)
                swatch = QPixmap(10, 10)
                swatch.fill(QColor(function.colour))
                item.setIcon(0, QIcon(swatch))
                self._items[function.id] = item
        self._filter()

    def _filter(self) -> None:
        """Only what fits the selected controls and the search text."""
        words = self.search.text().lower().split()
        controls = self._controls()
        for number in range(self.list.topLevelItemCount()):
            top = self.list.topLevelItem(number)
            any_left = False
            for row in range(top.childCount()):
                item = top.child(row)
                function = self.midi.functions.by_id.get(
                    item.data(0, _FUNCTION_ROLE))
                text = f"{top.text(0)} {item.text(0)}".lower()
                hidden = (function is None
                          or not all(word in text for word in words)
                          or bool(controls)
                          and not fits(controls[0], function))
                item.setHidden(hidden)
                any_left |= not hidden
            top.setHidden(not any_left)

    def _selection_changed(self) -> None:
        self._show_control()
        self._filter()
        controls = self._controls()
        item = (self._items.get(self.midi.function_of(self._key, controls[0]))
                if len(controls) == 1 else None)
        self.list.setCurrentItem(item)
        if item is not None:
            self.list.scrollToItem(item)

    # -- ASSIGN -----------------------------------------------------------------------------------
    def _mode_changed(self) -> None:
        playing = self.play_btn.isChecked()
        self.view.playing = playing
        self.midi.assigning = None if playing else self._key
        self.list.setEnabled(not playing)
        self.search.setEnabled(not playing)
        if playing:
            self.view.select([])
        self.refresh()

    def _picked(self, key: str, control_id: str) -> None:
        if key == self._key:
            self.view.set_board(self.midi.board(key))
            self.refresh()
            self.view.select([control_id])

    def _item_clicked(self, item, _column) -> None:
        function = item.data(0, _FUNCTION_ROLE)
        if function:
            self.assign(function)
        else:
            item.setExpanded(not item.isExpanded())

    def assign(self, function_id: str) -> None:
        """Put the function on the selected control and go on to the next
        one; on several controls the functions after it follow."""
        controls = self._controls()
        if not controls or self.play_btn.isChecked():
            return
        section = next(s for s in self.midi.functions.sections
                       if any(f.id == function_id for f in s.functions))
        ids = [f.id for f in section.functions if fits(controls[0], f)]
        if function_id not in ids:
            return
        self._change(dict(zip((c.id for c in controls),
                              ids[ids.index(function_id):])))
        if len(controls) == 1:
            self._select_next(controls[0])

    def _select_next(self, control: Control) -> None:
        """The next control of its kind, in the order of the board."""
        same = [c.id for c in self.view.board().controls
                if c.kind == control.kind and not c.fixed]
        after = same[same.index(control.id) + 1:]
        if after:
            self.view.select(after[:1])

    def _dropped(self, control_id: str, function_id: str) -> None:
        function: Optional[Function] = self.midi.functions.by_id.get(
            function_id)
        control = self.view.board().by_id[control_id]
        if function is not None and fits(control, function):
            self._change({control_id: function_id})
            self.view.select([control_id])

    def remove(self) -> None:
        self._change({c.id: "" for c in self._controls()})

    def clear_page(self) -> None:
        self._change({c.id: "" for c in self.view.board().controls
                      if paged(c)})

    def _change(self, functions) -> None:
        """Set {control id: function id, "" for none} on the page shown."""
        board, new = self.view.board(), deepcopy(self.midi.map(self._key))
        page = self.midi.page(self._key)
        for control_id, function in functions.items():
            table = (new.pages[page] if paged(board.by_id[control_id])
                     else new.shared)
            if function:
                table[control_id] = function
            else:
                table.pop(control_id, None)
        if new != self.midi.map(self._key):
            self._push(new)

    def use_default_layout(self) -> None:
        if self._key in self.config.midi_boards:
            self._push(None)

    def _push(self, new: Optional[MidiBoardMap]) -> None:
        old = deepcopy(self.config.midi_boards.get(self._key))
        self.undo_stack.push(_MapCommand(
            self, self._key, self.midi.page(self._key), old, new))
        self.refresh()

    # -- PLAY ----------------------------------------------------------------------------------------
    def _play_press(self, control_id: str) -> None:
        self.midi.press(self._key, self.view.board().by_id[control_id])

    def _play_release(self, control_id: str) -> None:
        control = self.view.board().by_id.get(control_id)
        if control is not None:
            self.midi.release(self._key, control)

    def _play_level(self, control_id: str, level: float) -> None:
        self.midi.set_level(self._key, self.view.board().by_id[control_id],
                            level)

    # -- closing --------------------------------------------------------------------------------------
    def cleanup(self) -> None:
        self._blink_timer.stop()
        self.midi.stop()
