"""Export Stage Plot: all there is to choose for the plot (gui/stage_plot.py)
in one window, with the file and what the project says in its title block.

It stays open after an export: it says what was written and opens it with one
click. Format, paper, direction and ticks are remembered for all projects, the
title block is in the project (``Configuration.plot_title``), as one step of
the undo list."""

import errno
import logging
import os
from typing import Optional

from PyQt6.QtCore import (
    QCoreApplication, QEventLoop, QStandardPaths, Qt, QUrl)
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
    QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
    QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout)

from config.models import PlotTitle
from gui.dialog_buttons import dialog_buttons
from gui.stage_plot import PAPER_PRESETS, StagePlotRenderer
from gui.typography import ElidedLabel
from utils.app_settings import app_settings

logger = logging.getLogger(__name__)

SETTINGS = "stage_plot/"
FORMATS = ("pdf", "png")
RESOLUTIONS = (150, 300)


def plot_file(typed: str, ending: str, folder: str) -> str:
    """The file that is meant by what was typed, "" for none. ``ending``
    ("pdf") counts, not a typed one of another plot; what else has a dot in
    it is a name ("rig v1.2"). Without a folder it goes to ``folder``."""
    path = os.path.join(folder, os.path.expanduser(typed.strip()))
    where, name = os.path.split(path)
    name = name.rstrip(" .")
    if not (name.lower().endswith("." + ending) and name[:-4].strip(" .")):
        while name.lower().endswith(tuple("." + one for one in FORMATS)):
            name = name[:-4].rstrip(" .")
        if not name:
            return ""
        name += "." + ending
    return os.path.normpath(os.path.join(where, name))


def why_not(error: Exception) -> str:
    """Why the file was not written, in words for the user."""
    number = getattr(error, "errno", None)
    if isinstance(error, PermissionError):
        return QCoreApplication.translate(
            "StagePlotDialog", "This file or folder cannot be written. "
            "Perhaps the file is open in another program.")
    if isinstance(error, (FileNotFoundError, NotADirectoryError)):
        return QCoreApplication.translate(
            "StagePlotDialog", "This folder does not exist.")
    if isinstance(error, IsADirectoryError):
        return QCoreApplication.translate(
            "StagePlotDialog", "There is a folder with this name.")
    if number == errno.ENOSPC:
        return QCoreApplication.translate(
            "StagePlotDialog", "The disk is full.")
    if number == errno.ENAMETOOLONG:
        return QCoreApplication.translate(
            "StagePlotDialog", "This name is too long.")
    # Windows says EINVAL for a "?" in the name. Python itself refuses a zero
    # character and half a one, which a pasted name can have.
    if number == errno.EINVAL or isinstance(error, UnicodeEncodeError) or (
            isinstance(error, ValueError) and "null" in str(error)):
        return QCoreApplication.translate(
            "StagePlotDialog", "A file cannot have this name.")
    return getattr(error, "strerror", None) or str(error)


class Tick(QCheckBox):
    """A tick box that is off while it has nothing to act on, and has the
    user's choice again when it has."""

    def __init__(self, text: str, wanted: bool):
        super().__init__(text)
        self.wanted = wanted
        self.clicked.connect(lambda on: setattr(self, "wanted", on))

    def set_possible(self, possible: bool) -> None:
        self.setEnabled(possible)
        self.setChecked(possible and self.wanted)


class StagePlotDialog(QDialog):

    def __init__(self, config, rig_undo, parent=None):
        super().__init__(parent)
        self.config, self.rig_undo = config, rig_undo
        self.written = ""       # the file of the last export
        self.outcome = ""        # and what to say about it
        self._busy = False      # exporting: nothing else may happen
        self.setWindowTitle(QCoreApplication.translate(
            "StagePlotDialog", "Export Stage Plot"))
        left = QVBoxLayout()
        left.addWidget(self._page_box())
        left.addWidget(self._contents_box())
        left.addStretch(1)
        columns = QHBoxLayout()
        columns.addLayout(left)
        columns.addWidget(self._title_box(), 1)

        self.file_edit = QLineEdit()
        self.browse_btn = QPushButton(QCoreApplication.translate(
            "StagePlotDialog", "Browse..."))
        self.browse_btn.setAutoDefault(False)
        file_row = QHBoxLayout()
        file_row.addWidget(QLabel(QCoreApplication.translate(
            "StagePlotDialog", "File:")))
        file_row.addWidget(self.file_edit, 1)
        file_row.addWidget(self.browse_btn)

        # What happened, in a place that is kept for it.
        self.note = ElidedLabel()
        self.open_btn = QPushButton(QCoreApplication.translate(
            "StagePlotDialog", "Open file"))
        self.open_btn.setAutoDefault(False)
        keeps_place = self.open_btn.sizePolicy()
        keeps_place.setRetainSizeWhenHidden(True)
        self.open_btn.setSizePolicy(keeps_place)
        self.open_btn.hide()
        note_row = QHBoxLayout()
        note_row.addWidget(self.note, 1)
        note_row.addStretch()
        note_row.addWidget(self.open_btn)

        self.buttons = dialog_buttons(self, QCoreApplication.translate(
            "StagePlotDialog", "Export"), self.export)
        self.export_btn, self.cancel_btn = map(self.buttons.button, (
            QDialogButtonBox.StandardButton.Ok,
            QDialogButtonBox.StandardButton.Cancel))
        layout = QVBoxLayout(self)
        layout.addLayout(columns)
        layout.addLayout(file_row)
        layout.addLayout(note_row)
        layout.addWidget(self.buttons)

        # Beside the project; one without a file has no folder of its own.
        loaded_from = getattr(config, "_loaded_from", None)
        documents = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation)
        self.folder = os.path.dirname(loaded_from) if loaded_from else (
            documents if os.path.isdir(documents) else os.path.expanduser("~"))
        name = os.path.splitext(os.path.basename(loaded_from or ""))[0]
        self._show_file(plot_file(
            f"{name}_stage_plot" if name else "stage_plot", self.format,
            self.folder))

        self.format_combo.currentIndexChanged.connect(self._format_changed)
        self.file_edit.textChanged.connect(self._refresh)
        self.file_edit.editingFinished.connect(
            lambda: self._show_file(self.file() or self.file_edit.text()))
        self.browse_btn.clicked.connect(self._browse)
        self.open_btn.clicked.connect(self._open)
        for field in self.title_edits.values():
            field.textChanged.connect(self._refresh)
        self._format_changed()
        self.resize(max(780, self.sizeHint().width()), self.sizeHint().height())

    # -- the controls ----------------------------------------------------

    @staticmethod
    def _combo(entries, chosen) -> QComboBox:
        """Of (text, value), with the remembered value if it is one."""
        combo = QComboBox()
        for text, value in entries:
            combo.addItem(text, value)
            if str(value) == str(chosen):
                combo.setCurrentIndex(combo.count() - 1)
        return combo

    def _page_box(self) -> QGroupBox:
        settings = app_settings()
        box = QGroupBox(QCoreApplication.translate("StagePlotDialog", "Page"))
        form = QFormLayout(box)
        self.format_combo = self._combo(
            [(one.upper(), one) for one in FORMATS],
            settings.value(SETTINGS + "format", "pdf", type=str))
        self.paper_combo = self._combo(
            [(paper, paper) for paper in PAPER_PRESETS],
            settings.value(SETTINGS + "paper", "A4", type=str))
        self.direction_combo = self._combo(
            [(QCoreApplication.translate("StagePlotDialog", "Landscape"),
              False),
             (QCoreApplication.translate("StagePlotDialog", "Portrait"),
              True)],
            settings.value(SETTINGS + "portrait", False, type=bool))
        self.dpi_combo = self._combo(
            [(f"{dpi} dpi", dpi) for dpi in RESOLUTIONS],
            settings.value(SETTINGS + "dpi", "300", type=str))
        for text, combo in (
                (QCoreApplication.translate("StagePlotDialog", "Format:"),
                 self.format_combo),
                (QCoreApplication.translate("StagePlotDialog", "Paper:"),
                 self.paper_combo),
                (QCoreApplication.translate("StagePlotDialog", "Direction:"),
                 self.direction_combo),
                (QCoreApplication.translate(
                    "StagePlotDialog", "Resolution (PNG):"),
                 self.dpi_combo)):
            form.addRow(text, combo)
        return box

    def _contents_box(self) -> QGroupBox:
        settings = app_settings()
        box = QGroupBox(QCoreApplication.translate(
            "StagePlotDialog", "Contents"))
        column = QVBoxLayout(box)

        def tick(text, key, wanted, tip):
            check = Tick(text, settings.value(
                SETTINGS + key, wanted, type=bool))
            check.setToolTip(tip)
            column.addWidget(check)
            return check

        self.patch_check = tick(
            QCoreApplication.translate(
                "StagePlotDialog", "Patch list (PDF only)"),
            "patch_list", True,
            QCoreApplication.translate(
                "StagePlotDialog", "All fixtures by universe and address, on "
                "pages behind the plot.\nA PNG is the plot alone."))
        self.hidden_check = tick(
            QCoreApplication.translate(
                "StagePlotDialog", "Include hidden layers"),
            "hidden_layers", False,
            QCoreApplication.translate(
                "StagePlotDialog",
                "Otherwise the plot leaves them out and names them."))
        self.marks_check = tick(
            QCoreApplication.translate("StagePlotDialog", "Show marks"),
            "marks", False,
            QCoreApplication.translate(
                "StagePlotDialog", "The points movements aim at. A venue "
                "does not need them."))
        # Without anything hidden there is nothing to include.
        self.hidden_check.set_possible(
            bool(StagePlotRenderer(self.config).not_shown()))
        self.marks_check.set_possible(bool(self.config.spots))
        return box

    def _title_box(self) -> QGroupBox:
        box = QGroupBox(QCoreApplication.translate(
            "StagePlotDialog", "Title block"))
        form = QFormLayout(box)
        form.setFieldGrowthPolicy(
            QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.title_edits = {}
        for name, text in (
                ("show", QCoreApplication.translate(
                    "StagePlotDialog", "Show:")),
                ("venue", QCoreApplication.translate(
                    "StagePlotDialog", "Venue:")),
                ("name", QCoreApplication.translate(
                    "StagePlotDialog", "Name:")),
                ("contact", QCoreApplication.translate(
                    "StagePlotDialog", "Phone or mail:")),
                ("version", QCoreApplication.translate(
                    "StagePlotDialog", "Version:")),
                ("notes", QCoreApplication.translate(
                    "StagePlotDialog", "Notes:"))):
            value = getattr(self.config.plot_title, name)
            if name == "notes":
                field = QPlainTextEdit(value)
                field.setTabChangesFocus(True)
                field.setMinimumHeight(4 * field.fontMetrics().lineSpacing())
            else:
                field = QLineEdit(value)
            self.title_edits[name] = field
            form.addRow(text, field)
        hint = QLabel(QCoreApplication.translate(
            "StagePlotDialog",
            "Saved in the project. Empty fields are not printed."))
        hint.setProperty("role", "hint-info")
        form.addRow(hint)
        #: What the fields show of the project. A field that was not
        #: touched leaves the project alone, also when it cannot show all
        #: of it as it is (other line ends).
        self._untouched = self._typed()
        return box

    # -- what is chosen --------------------------------------------------

    @property
    def format(self) -> str:
        return self.format_combo.currentData()

    def file(self) -> str:
        """The file to write, "" without a name."""
        return plot_file(self.file_edit.text(), self.format, self.folder)

    def _typed(self) -> dict:
        return {name: field.toPlainText() if name == "notes" else field.text()
                for name, field in self.title_edits.items()}

    def plot_title(self) -> PlotTitle:
        """What the project will say."""
        return self.config.plot_title._replace(**{
            name: text.strip() for name, text in self._typed().items()
            if text != self._untouched[name]})

    def _show_file(self, path: str) -> None:
        if path != self.file_edit.text():
            self.file_edit.setText(path)
        self.file_edit.setToolTip(path)

    def _format_changed(self) -> None:
        self.dpi_combo.setEnabled(self.format == "png")
        self.patch_check.set_possible(self.format == "pdf")
        self._show_file(self.file() or self.file_edit.text())
        self._refresh()

    def _refresh(self) -> None:
        named = bool(self.file())
        self.export_btn.setEnabled(named)
        self.note.setText(self.outcome if named else
                          QCoreApplication.translate(
                              "StagePlotDialog", "The file needs a name."))
        self.note.setToolTip(self.written)
        self.open_btn.setVisible(named and bool(self.written))
        # Closing loses something only while the title block is not saved.
        self.cancel_btn.setText(
            QCoreApplication.translate("StagePlotDialog", "Close")
            if self.written and self.plot_title() == self.config.plot_title
            else QCoreApplication.translate("StagePlotDialog", "Cancel"))

    def _browse(self) -> None:
        # It would ask about the name as typed there, without the ending.
        # ``export`` asks about the real file.
        path, _filter = QFileDialog.getSaveFileName(
            self, self.windowTitle(), self.file() or self.folder,
            f"{self.format.upper()} (*.{self.format})",
            options=QFileDialog.Option.DontConfirmOverwrite)
        if path:
            self._show_file(plot_file(path, self.format, self.folder))

    # -- the export ------------------------------------------------------

    def export(self) -> None:
        path = self.file()
        if not path or not self._may_replace(path):
            return
        self._show_file(path)
        self.open_btn.hide()
        self.note.setText(QCoreApplication.translate(
            "StagePlotDialog", "Exporting..."))
        focus = self.focusWidget()
        self._busy = True
        self.setEnabled(False)
        self.repaint()      # a large rig takes some seconds
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        problem: Optional[Exception] = None
        try:
            pages = self._write(path)
        except Exception as error:
            logger.warning("Stage plot not exported", exc_info=True)
            problem = error
        finally:
            # What was clicked or typed meanwhile was meant for the window as
            # it was: a second Export, a Cancel that comes too late. While it
            # is off all of that goes nowhere.
            QApplication.processEvents(
                QEventLoop.ProcessEventsFlag.AllEvents)
            QApplication.restoreOverrideCursor()
            self.setEnabled(True)
            self._busy = False
            if focus is not None:       # what is off loses it
                focus.setFocus()
        if problem is not None:
            self.written = self.outcome = ""
            self._refresh()
            QMessageBox.critical(
                self, QCoreApplication.translate(
                    "StagePlotDialog", "Export Failed"),
                QCoreApplication.translate(
                    "StagePlotDialog", "The stage plot was not exported.\n"
                    "{0}\n\n{1}").format(why_not(problem), path))
            return
        self.written = path
        self._remember()
        name = os.path.basename(path)
        self.outcome = (QCoreApplication.translate(
            "StagePlotDialog", "Exported: {0}, 1 page") if pages == 1
            else QCoreApplication.translate(
                "StagePlotDialog", "Exported: {0}, {1} pages")).format(
                    name, pages)
        self._refresh()

    def reject(self) -> None:
        """Also what Esc and the cross of the window do."""
        if not self._busy:
            super().reject()

    def closeEvent(self, event) -> None:
        if self._busy:
            event.ignore()
        else:
            super().closeEvent(event)

    def _may_replace(self, path: str) -> bool:
        """Ask once about a file that is there. Not about the one this
        window has just written."""
        if not os.path.isfile(path) or path == self.written:
            return True
        buttons = QMessageBox.StandardButton
        return QMessageBox.question(
            self, self.windowTitle(), QCoreApplication.translate(
                "StagePlotDialog", "\"{0}\" exists already.\n\n"
                "Replace it?").format(os.path.basename(path)),
            buttons.Yes | buttons.No, buttons.No) == buttons.Yes

    def _write(self, path: str) -> int:
        """Write the file, and with it the title block into the project.
        Without a file the project stays as it was. Returns the pages."""
        plot = StagePlotRenderer(
            self.config, include_hidden=self.hidden_check.isChecked(),
            show_marks=self.marks_check.isChecked(),
            patch_list=self.patch_check.isChecked(),
            portrait=self.direction_combo.currentData())
        with self.rig_undo.step("title block", [self.config]):
            before = self.config.plot_title
            self.config.plot_title = self.plot_title()
            try:
                plot.render(path, self.paper_combo.currentData(),
                            self.dpi_combo.currentData())
            except Exception:
                self.config.plot_title = before
                raise
        self._untouched = self._typed()
        return plot.pages

    def _remember(self) -> None:
        settings = app_settings()
        for key, value in (
                ("format", self.format),
                ("paper", self.paper_combo.currentData()),
                ("portrait", self.direction_combo.currentData()),
                ("dpi", self.dpi_combo.currentData()),
                ("patch_list", self.patch_check.wanted),
                ("hidden_layers", self.hidden_check.wanted),
                ("marks", self.marks_check.wanted)):
            settings.setValue(SETTINGS + key, value)

    def _open(self) -> None:
        if not QDesktopServices.openUrl(QUrl.fromLocalFile(self.written)):
            self.note.setText(QCoreApplication.translate(
                "StagePlotDialog", "No program could open it: {0}").format(
                    self.written))
