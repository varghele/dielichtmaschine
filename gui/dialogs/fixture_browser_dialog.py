# gui/dialogs/fixture_browser_dialog.py
"""Search-and-patch browser over the QLC+ fixture library.

Replaces the ad-hoc list dialog that lived inside FixturesTab._add_fixture.
Upgrades for onboarding:

- Details pane: selecting an entry lazily parses its .qxf and shows the
  fixture type plus every mode with its channel count, so users can pick
  the right definition without opening QLC+.
- Source tag: entries from the bundled ``custom_fixtures/`` are marked,
  since those are guaranteed to exist on every machine.
- Search: word by word in maker, model and type, in the names of the files
  themselves (utils/fixture_names). They are read in a thread when that takes
  longer than a moment; until then the folder and file names stand there.
- One row for each maker and model: of several files the app uses the first
  one for every lamp (fixture_library.get_definition), so the modes of the
  others would have no channels. They are not listed.
- Quantity and mode: add N copies in one go, all in the chosen mode; the
  caller patches them at consecutive free addresses.
- GDTF SHARE tab (Phase 4): when the caller passes a ``share_pane``
  (gui/dialogs/gdtf_share_pane.GDTFSharePane), the library view and the
  Share browser sit in two tabs; a Share download triggers ``rescan``
  and the fresh files appear in the library list immediately.

The dialog is given the fixture file list (it does no directory
scanning) so tests can feed it a known set and FixturesTab keeps owning
the platform-specific search paths.
"""

from __future__ import annotations

import logging
import threading
from typing import Dict, List, Optional, Tuple

from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtCore import QCoreApplication

from gui.dialog_buttons import dialog_buttons
from utils.fixture_library import parse_fixture_file
from utils.fixture_names import (
    known_names, matches, read_names, search_text, search_words)

# As long as opening the dialog may wait for the names of the fixtures.
NAMES_WAIT_S = 0.1

_PATH = QtCore.Qt.ItemDataRole.UserRole
_SEARCHED = QtCore.Qt.ItemDataRole.UserRole + 1


def parse_qxf_summary(path: str) -> Dict:
    """Parse one .qxf into the details the browser shows.

    Returns {'manufacturer', 'model', 'type', 'modes': [(name, channels)]}.
    Raises on unreadable/invalid files; the dialog turns that into an
    inline error message instead of a crash.
    """
    return parse_fixture_file(path).summary()


class FixtureBrowserDialog(QtWidgets.QDialog):
    """Modal fixture picker; read the result via :meth:`selection`."""

    def __init__(self, fixture_files: List[dict], parent=None,
                 rescan=None, share_pane=None):
        """fixture_files: [{'manufacturer', 'model', 'path', 'source'}]
        where source is 'bundled' (custom_fixtures/) or 'library'.
        rescan: zero-arg callable returning a fresh fixture_files list,
        called after a GDTF Share download. share_pane: an optional
        GDTFSharePane shown as a second tab."""
        super().__init__(parent)
        self.setWindowTitle(QCoreApplication.translate("FixtureBrowserDialog", "Add Fixture"))
        self.setModal(True)
        self.resize(760, 560)
        self._summary_cache: Dict[str, Dict] = {}
        self._files: List[dict] = []
        self._names_reader: Optional[threading.Thread] = None
        self._names_timer = QtCore.QTimer(self)
        self._names_timer.setInterval(50)
        self._names_timer.timeout.connect(self._look_for_names)
        self._rescan = rescan
        self.share_pane = share_pane

        layout = QtWidgets.QVBoxLayout(self)
        layout.setSpacing(10)

        library_page = QtWidgets.QWidget()
        library_layout = QtWidgets.QVBoxLayout(library_page)
        library_layout.setContentsMargins(0, 0, 0, 0)
        library_layout.setSpacing(10)

        self.search_box = QtWidgets.QLineEdit()
        self.search_box.setPlaceholderText(
            QCoreApplication.translate("FixtureBrowserDialog", "Search fixtures... (manufacturer, model or type)"))
        font = QtGui.QFont()
        font.setPointSize(12)
        self.search_box.setFont(font)
        self.search_box.setMinimumHeight(36)
        self.search_box.installEventFilter(self)
        library_layout.addWidget(self.search_box)

        split = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)

        self.list_widget = QtWidgets.QListWidget()
        self.list_widget.setFont(font)
        self.list_widget.setSpacing(2)
        self.nothing_found = QtWidgets.QLabel()
        self.nothing_found.setProperty("role", "hint-box")
        self.nothing_found.setProperty("answer", "true")
        self.nothing_found.setWordWrap(True)
        # What was typed is no HTML.
        self.nothing_found.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.nothing_found.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.list_stack = QtWidgets.QStackedWidget()
        self.list_stack.addWidget(self.list_widget)
        self.list_stack.addWidget(self.nothing_found)
        self.set_fixture_files(fixture_files)
        split.addWidget(self.list_stack)

        self.details = QtWidgets.QTextBrowser()
        self.details.setOpenExternalLinks(False)
        self.details.setPlaceholderText(QCoreApplication.translate("FixtureBrowserDialog", "Select a fixture to see its modes."))
        split.addWidget(self.details)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        library_layout.addWidget(split, stretch=1)

        if share_pane is not None:
            self.tabs = QtWidgets.QTabWidget()
            self.tabs.addTab(library_page, QCoreApplication.translate("FixtureBrowserDialog", "LIBRARY"))
            self.tabs.addTab(share_pane, QCoreApplication.translate("FixtureBrowserDialog", "GDTF SHARE"))
            layout.addWidget(self.tabs, stretch=1)
            share_pane.fixtures_downloaded.connect(
                self._on_share_downloaded)
        else:
            layout.addWidget(library_page, stretch=1)

        bottom = QtWidgets.QHBoxLayout()
        bottom.addWidget(QtWidgets.QLabel(QCoreApplication.translate("FixtureBrowserDialog", "Quantity:")))
        self.quantity_spin = QtWidgets.QSpinBox()
        self.quantity_spin.setRange(1, 64)
        self.quantity_spin.setToolTip(
            QCoreApplication.translate("FixtureBrowserDialog", "Add this many copies, patched at consecutive free "
              "addresses."))
        bottom.addWidget(self.quantity_spin)
        bottom.addSpacing(8)
        bottom.addWidget(QtWidgets.QLabel(QCoreApplication.translate("FixtureBrowserDialog", "Mode:")))
        self.mode_combo = QtWidgets.QComboBox()
        self.mode_combo.setToolTip(QCoreApplication.translate(
            "FixtureBrowserDialog", "The fixtures are added in this mode."))
        # As wide as there is room, whatever the modes are called.
        self.mode_combo.setSizeAdjustPolicy(
            QtWidgets.QComboBox.SizeAdjustPolicy
            .AdjustToMinimumContentsLengthWithIcon)
        self.mode_combo.setMinimumContentsLength(16)
        self.mode_combo.setEnabled(False)
        bottom.addWidget(self.mode_combo, stretch=1)
        bottom.addSpacing(8)

        buttons = dialog_buttons(self)
        self._ok_button = buttons.button(
            QtWidgets.QDialogButtonBox.StandardButton.Ok)
        self._ok_button.setEnabled(False)
        bottom.addWidget(buttons)
        layout.addLayout(bottom)

        self.search_box.textChanged.connect(self._filter)
        self.list_widget.currentItemChanged.connect(self._update_details)
        self.list_widget.itemDoubleClicked.connect(lambda _item: self.accept())
        self.search_box.setFocus()

    # ── Behavior ──────────────────────────────────────────────────────

    def set_fixture_files(self, fixture_files: List[dict]) -> None:
        """(Re)populate the library list, sorted, with source tags."""
        self._files = list(fixture_files)
        if read_names([f['path'] for f in self._files], NAMES_WAIT_S):
            self._names_timer.stop()
        else:
            self._names_reader = threading.Thread(
                target=read_names, args=([f['path'] for f in self._files],),
                name="fixture-names", daemon=True)
            self._names_reader.start()
            self._names_timer.start()
        self._fill_list()

    def _look_for_names(self) -> None:
        """The thread is done: the real names take the place of the file
        names. What is selected and typed stays."""
        if not self._names_reader.is_alive():
            self.set_fixture_files(self._files)

    def reading_names(self) -> bool:
        return self._names_timer.isActive()

    def _fill_list(self) -> None:
        rows = []
        used = {}       # {(maker, model) as stored: the file the app takes}
        instead = {}    # {a file it does not take: the one it takes}
        for entry in self._files:       # in the order of the lookup
            names = known_names(entry['path'])
            if names is not None:
                first = used.setdefault(names.stored, entry['path'])
                if first != entry['path']:
                    instead[entry['path']] = first
                    continue
            maker, model, kind = names[:3] if names else (
                entry['manufacturer'], entry['model'], "")
            rows.append((maker, model, kind, entry))
        rows.sort(key=lambda row: (row[0].lower(), row[1].lower()))

        chosen = self.list_widget.currentItem()
        chosen = chosen.data(_PATH) if chosen is not None else None
        other_file = chosen in instead
        chosen = instead.get(chosen, chosen)
        self.list_widget.blockSignals(True)     # the same one stays chosen
        self.list_widget.clear()
        current = None
        for maker, model, kind, entry in rows:
            source, tag = entry.get('source'), ""
            if source == 'bundled':
                tag = QCoreApplication.translate("FixtureBrowserDialog", "[bundled]")
            elif source in ('gdtf', 'user-gdtf'):
                tag = "[GDTF]"
            elif source == 'user-qxf':
                tag = QCoreApplication.translate("FixtureBrowserDialog", "[user]")
            item = QtWidgets.QListWidgetItem(
                f"{maker} · {model}" + (tag and "   " + tag))
            item.setData(_PATH, entry['path'])
            item.setData(_SEARCHED, search_text(maker, model, kind, tag))
            self.list_widget.addItem(item)
            if entry['path'] == chosen:
                current = item
        if current is not None:
            self.list_widget.setCurrentItem(current)
        self.list_widget.blockSignals(False)
        if other_file or chosen is not None and current is None:
            mode = self.mode_combo.currentData()
            self._update_details(current)
            self.mode_combo.setCurrentIndex(
                max(0, self.mode_combo.findData(mode)))
        self._filter()
        if current is not None:
            self.list_widget.scrollToItem(current)

    def _on_share_downloaded(self, _paths: list) -> None:
        """A Share download landed in the user GDTF dir: rescan so the
        new definitions are patchable without reopening the dialog."""
        if self._rescan is None:
            return
        try:
            self.set_fixture_files(self._rescan())
        except Exception:
            # The files are on disk; the next open picks them up.
            logging.getLogger(__name__).warning(
                "Library rescan after a GDTF Share download failed",
                exc_info=True)

    def _filter(self):
        """Show the fixtures that have every typed word. One that is not
        shown is not chosen either: OK would add it unseen. The only hit is
        chosen, so its modes are there and Enter adds it."""
        words = search_words(self.search_box.text())
        found = 0
        for i in range(self.list_widget.count()):
            item = self.list_widget.item(i)
            hit = matches(words, item.data(_SEARCHED))
            if hit:
                found += 1
                last = item
            if item.isHidden() == hit:
                item.setHidden(not hit)
        current = self.list_widget.currentItem()
        if current is not None and current.isHidden():
            self.list_widget.setCurrentItem(None)
        if words and found == 1:
            self.list_widget.setCurrentItem(last)
        nothing = bool(words) and not found
        if nothing:
            text = QCoreApplication.translate(
                "FixtureBrowserDialog", "No fixture found for \"{0}\".").format(
                    self.search_box.text().strip())
            if self.reading_names():
                text += "\n" + QCoreApplication.translate(
                    "FixtureBrowserDialog",
                    "The fixture library is still being read.")
            elif self.share_pane is not None:
                text += "\n" + QCoreApplication.translate(
                    "FixtureBrowserDialog",
                    "Try fewer or other words, or look in GDTF SHARE.")
            else:
                text += "\n" + QCoreApplication.translate(
                    "FixtureBrowserDialog", "Try fewer or other words.")
            self.nothing_found.setText(text)
        self.list_stack.setCurrentIndex(int(nothing))

    def eventFilter(self, watched, event):
        """Up and Down in the search field choose in the list, as the cursor
        stays where the next word is typed."""
        if watched is self.search_box \
                and event.type() == QtCore.QEvent.Type.KeyPress \
                and event.key() in (
                    QtCore.Qt.Key.Key_Up, QtCore.Qt.Key.Key_Down,
                    QtCore.Qt.Key.Key_PageUp, QtCore.Qt.Key.Key_PageDown):
            QtWidgets.QApplication.sendEvent(self.list_widget, event)
            return True
        return super().eventFilter(watched, event)

    def accept(self):
        """OK while the library is still being read: only then it is known
        which file the app uses. When that is another one without the chosen
        mode, the dialog stays and shows its modes."""
        if self.reading_names():
            before = self.selection()
            self._names_reader.join()
            self._look_for_names()
            after = self.selection()
            if before is not None and (
                    after is None or after[2] != before[2]):
                return
        super().accept()

    def _summary_for(self, path: str) -> Optional[Dict]:
        if path not in self._summary_cache:
            try:
                self._summary_cache[path] = parse_qxf_summary(path)
            except Exception as e:
                self._summary_cache[path] = {'error': str(e)}
        summary = self._summary_cache[path]
        return None if 'error' in summary else summary

    def _update_details(self, current, _previous=None):
        self._ok_button.setEnabled(current is not None)
        self.mode_combo.clear()
        self.mode_combo.setEnabled(False)
        if current is None:
            self.details.clear()
            return
        path = current.data(_PATH)
        summary = self._summary_for(path)
        if summary is None:
            self.details.setHtml(
                "<p><b>"
                + QCoreApplication.translate("FixtureBrowserDialog", "Could not read this fixture definition.")
                + f"</b></p><p>{self._summary_cache[path]['error']}</p>"
            )
            self._ok_button.setEnabled(False)
            return
        for name, channels in summary['modes']:
            self.mode_combo.addItem(
                f"{name} · " + QCoreApplication.translate(
                    "FixtureBrowserDialog", "{0} ch").format(channels), name)
        self.mode_combo.setEnabled(self.mode_combo.count() > 0)
        mode_rows = "".join(
            f"<tr><td>{name}</td><td align='right'>"
            + QCoreApplication.translate("FixtureBrowserDialog", "{0} ch").format(channels)
            + "</td></tr>"
            for name, channels in summary['modes']
        ) or ("<tr><td colspan='2'>" + QCoreApplication.translate("FixtureBrowserDialog", "(no modes)")
              + "</td></tr>")
        self.details.setHtml(
            f"<h3>{summary['manufacturer']} {summary['model']}</h3>"
            "<p>" + QCoreApplication.translate("FixtureBrowserDialog", "Type: <b>{0}</b>").format(summary['type'])
            + "</p><p><b>" + QCoreApplication.translate("FixtureBrowserDialog", "Modes") + "</b></p>"
            f"<table width='100%' cellpadding='2'>{mode_rows}</table>"
        )

    def selection(self) -> Optional[Tuple[str, int, Optional[str]]]:
        """(qxf_path, quantity, name of the mode) of the accepted pick, or
        None. The mode is None when the definition has none."""
        item = self.list_widget.currentItem()
        if item is None:
            return None
        return (item.data(_PATH),
                self.quantity_spin.value(), self.mode_combo.currentData())
