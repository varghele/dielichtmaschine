"""Enter in a dialog presses the button that belongs to it.

Qt hands Enter to the first auto-default button when none is set, and an
auto-default button takes it whenever it has the focus. That made Enter
"Select All" in the render dialog, "COPY TO CLIPBOARD" in two viewers,
"FROM AUDIO" in the generator, the Hanging preset in Set Orientation and
DRIVE in the venue pre-flight, which moves the rig.
"""

import ast
import contextlib
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QAbstractSpinBox, QPushButton

from config.models import Configuration, ShowPart, Song
from gui.theme_tokens import DARK
from tests.unit.test_preflight_dialog import _config


def _render():
    from gui.dialogs.render_dialog import RenderDialog
    part = ShowPart(name="A", color="#fff", signature="4/4", bpm=120.0,
                    num_bars=4, transition="instant")
    config = Configuration()
    config.songs = {"S": Song(name="S", parts=[part])}
    return RenderDialog(config, {})


def _warnings():
    from gui.dialogs.warnings_dialog import WarningsDialog
    return WarningsDialog()


def _diagnostics():
    from gui.dialogs.diagnostics_dialog import DiagnosticsDialog
    return DiagnosticsDialog(report_fn=lambda: "report")


def _preflight():
    from gui.dialogs.preflight_dialog import PreflightDialog
    return PreflightDialog(_config())


def _autogen():
    from gui.dialogs.autogen_dialog import AutogenDialog
    return AutogenDialog()


def _orientation():
    from gui.dialogs.orientation_dialog import OrientationDialog
    from gui.dialogs.preflight_dialog import _OrientationTarget
    return OrientationDialog([_OrientationTarget(_config().fixtures[0])])


def _crash():
    from gui.dialogs.crash_dialog import CrashDialog
    return CrashDialog(ValueError, ValueError("x"), None)


def _duplicate():
    from types import SimpleNamespace
    from gui.dialogs.duplicate_dialog import DuplicateDialog
    return DuplicateDialog([SimpleNamespace(fixture_name="PAR 1")], 1.0)


def _element_size():
    from config.models import StageElement
    from gui.dialogs.element_size_dialog import ElementSizeDialog
    return ElementSizeDialog(StageElement("truss-corner"))


def _matrix_grid():
    from gui.dialogs.matrix_grid_dialog import MatrixGridDialog
    config = _config()
    return MatrixGridDialog(config, next(iter(config.groups.values())))


def _new_project():
    from gui.dialogs.new_project_dialog import NewProjectDialog
    from utils.templates import list_templates
    return NewProjectDialog(list_templates())


def _stage_plot():
    from gui.dialogs.stage_plot_dialog import StagePlotDialog
    from gui.stage_undo import RigUndo
    config = _config()
    return StagePlotDialog(config, RigUndo(config))


CASES = [(_render, "Render"), (_warnings, "Close"), (_diagnostics, "Close"),
         (_preflight, "Close"), (_autogen, "GENERATE"), (_crash, "Close"),
         (_orientation, "Apply"), (_matrix_grid, "OK"),
         (_duplicate, "Duplicate"), (_element_size, "OK"),
         (_new_project, "OK"), (_stage_plot, "Export")]


def _record_presses(dialog):
    pressed = []
    for button in dialog.findChildren(QPushButton):
        with contextlib.suppress(TypeError):  # nothing was connected
            button.clicked.disconnect()
        button.clicked.connect(
            lambda _=False, b=button: pressed.append(b.text()))
    return pressed


@pytest.mark.parametrize("build, text", CASES,
                         ids=[build.__name__[1:] for build, _ in CASES])
def test_enter_on_opening_presses_the_main_button(qapp, build, text):
    dialog = build()
    pressed = _record_presses(dialog)
    dialog.show()
    try:
        # Some desktops let Enter press whatever button has the focus.
        focus = dialog.focusWidget()
        assert not isinstance(focus, QPushButton) or focus.text() == text
        QTest.keyClick(focus or dialog, Qt.Key.Key_Return)
        assert pressed == [text]
    finally:
        dialog.hide()
        dialog.deleteLater()


@pytest.mark.parametrize("build, text", [(_autogen, "GENERATE"),
                                         (_orientation, "Apply")])
def test_enter_in_a_number_field_presses_the_main_button(qapp, build, text):
    """Also after Tab went over another button: a default set before the
    button is in the dialog is forgotten, and Enter in a number field was
    CANCEL in the generator and the Hanging preset in Set Orientation."""
    dialog = build()
    pressed = _record_presses(dialog)
    dialog.show()
    dialog.activateWindow()  # focus moves the default only when active
    assert QTest.qWaitForWindowActive(dialog)
    try:
        fields = [f for f in dialog.findChildren(QAbstractSpinBox)
                  if f.isVisible()]
        for button in dialog.findChildren(QPushButton):
            if button.isVisible() and button.focusPolicy() & \
                    Qt.FocusPolicy.TabFocus:
                button.setFocus()
                fields[0].setFocus()
                pressed.clear()
                QTest.keyClick(fields[0], Qt.Key.Key_Return)
                assert pressed == [text], f"after {button.text()!r}"
    finally:
        dialog.hide()
        dialog.deleteLater()


@pytest.mark.parametrize("key", [Qt.Key.Key_Return, Qt.Key.Key_Enter])
@pytest.mark.parametrize("focus", ["item_list", "drive_btn", "focus_slider"])
def test_enter_never_drives_the_rig(qapp, focus, key):
    dialog = _preflight()
    dialog.show()
    try:
        assert dialog.drive_btn.isEnabled()
        toggled = []
        dialog.drive_btn.toggled.connect(toggled.append)
        getattr(dialog, focus).setFocus()
        QTest.keyClick(getattr(dialog, focus), key)
        assert toggled == []
        assert not dialog.isVisible()  # Enter is Close
    finally:
        dialog.hide()
        dialog.deleteLater()


def test_space_still_presses_drive(qapp):
    dialog = _preflight()
    dialog.show()
    try:
        QTest.keyClick(dialog.drive_btn, Qt.Key.Key_Space)
        assert dialog.drive_btn.isChecked()
    finally:
        dialog.done(0)
        dialog.deleteLater()


# -- the look of the accept button ----------------------------------------

ROOT = Path(__file__).resolve().parents[2]


def _button_rows():
    """(file:line, name of the call) of every dialog button row. Read from
    the source, because several dialogs are built inside a menu handler
    and exec'd at once."""
    for path in sorted([*(ROOT / "gui").rglob("*.py"),
                        *(ROOT / "timeline_ui").rglob("*.py")]):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                name = ast.unparse(node.func).split(".")[-1]
                if name in ("QDialogButtonBox", "dialog_buttons"):
                    yield (path.relative_to(ROOT).as_posix(), name)


def test_every_dialog_gets_its_buttons_from_the_helper():
    rows = list(_button_rows())
    assert sum(name == "dialog_buttons" for _, name in rows) >= 18
    assert [where for where, name in rows if name == "QDialogButtonBox"] \
        == ["gui/dialog_buttons.py"], (
        'docs/design/GUIDE.md, "Dialogs": take the buttons from '
        "gui/dialog_buttons.py")


class TestDialogButtons:
    @pytest.fixture
    def dialog(self, qapp):
        from PyQt6.QtWidgets import QDialog
        from gui.theme_manager import ThemeManager
        ThemeManager().apply(qapp, "dark")
        dialog = QDialog()
        yield dialog
        dialog.hide()
        dialog.deleteLater()

    def _box(self, dialog, *args, **kwargs):
        from PyQt6.QtWidgets import QDialogButtonBox, QVBoxLayout
        from gui.dialog_buttons import dialog_buttons
        layout = QVBoxLayout(dialog)
        layout.addWidget(QPushButton("Browse..."))
        box = dialog_buttons(dialog, *args, **kwargs)
        layout.addWidget(box)
        return (box.button(QDialogButtonBox.StandardButton.Ok),
                box.button(QDialogButtonBox.StandardButton.Cancel))

    def test_label_role_and_default(self, dialog):
        accept, cancel = self._box(dialog, "Apply")
        assert (accept.text(), cancel.text()) == ("Apply", "Cancel")
        # The fill, not the role: a role set after the button was styled
        # changes nothing on screen.
        fills = [b.grab().toImage().pixelColor(4, 4).name()
                 for b in (accept, cancel)]
        assert fills == [DARK["accent"].lower(), DARK["raised"].lower()]
        # Before the dialog is shown, and with another button in front.
        assert accept.isDefault()
        results = []
        dialog.finished.connect(results.append)
        accept.click()
        cancel.click()
        assert results == [1, 0]

    def test_own_accept_action(self, dialog):
        """Save as Riff stays open when the name is missing."""
        done = []
        accept, _cancel = self._box(dialog, on_accept=lambda: done.append(1))
        dialog.show()
        accept.click()
        assert done == [1] and dialog.isVisible()


    def test_close_is_plain_and_takes_enter(self, dialog):
        from PyQt6.QtWidgets import QLineEdit, QVBoxLayout
        from gui.dialog_buttons import close_button
        layout = QVBoxLayout(dialog)
        copy, field, close = (QPushButton("Copy"), QLineEdit(),
                              close_button(dialog))
        for widget in (copy, field, close):
            layout.addWidget(widget)
        results = []
        dialog.finished.connect(results.append)
        dialog.show()
        dialog.activateWindow()
        assert QTest.qWaitForWindowActive(dialog)
        copy.setFocus()    # takes Enter while it has the focus
        field.setFocus()   # and gives it back
        QTest.keyClick(field, Qt.Key.Key_Return)
        assert results == [1]
        assert (close.text(), close.property("role")) == ("Close", None)


def test_the_main_buttons_outside_a_button_box_are_accent_filled(qapp):
    from gui.dialogs.csv_import_wizard import CsvImportWizard
    render, wizard = _render(), CsvImportWizard()
    try:
        for button in (render._render_btn, wizard.next_btn):
            assert button.property("role") == "primary"
            assert button.styleSheet() == ""
        assert render._cancel_btn.property("role") == "destructive"
    finally:
        render.deleteLater()
        wizard.deleteLater()


def test_orientation_orders_its_buttons_like_every_other_dialog(qapp):
    from PyQt6.QtWidgets import QDialogButtonBox
    from gui.dialogs.orientation_dialog import OrientationDialog
    dialog = OrientationDialog([])
    box = dialog.findChild(QDialogButtonBox)
    assert box.buttonRole(dialog.apply_btn) == \
        QDialogButtonBox.ButtonRole.AcceptRole
    assert box.buttonRole(dialog.cancel_btn) == \
        QDialogButtonBox.ButtonRole.RejectRole
    assert dialog.apply_btn.isDefault()
    results = []
    dialog.finished.connect(results.append)
    dialog.apply_btn.click()
    dialog.cancel_btn.click()
    assert results == [1, 0]
    dialog.deleteLater()
