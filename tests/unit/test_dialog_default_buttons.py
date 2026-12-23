"""Enter in a dialog presses the button that belongs to it.

Qt hands Enter to the first auto-default button when none is set, and an
auto-default button takes it whenever it has the focus. That made Enter
"Select All" in the render dialog, "COPY TO CLIPBOARD" in two viewers,
"FROM AUDIO" in the generator and DRIVE in the venue pre-flight, which
moves the rig.
"""

import ast
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QPushButton

from config.models import Configuration, ShowPart, Song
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


def _crash():
    from gui.dialogs.crash_dialog import CrashDialog
    return CrashDialog(ValueError, ValueError("x"), None)


CASES = [(_render, "Render"), (_warnings, "Close"), (_diagnostics, "Close"),
         (_preflight, "Close"), (_autogen, "GENERATE"), (_crash, "Close")]


@pytest.mark.parametrize("build, text", CASES,
                         ids=[build.__name__[1:] for build, _ in CASES])
def test_enter_on_opening_presses_the_main_button(qapp, build, text):
    dialog = build()
    pressed = []
    for button in dialog.findChildren(QPushButton):
        if button.receivers(button.clicked):
            button.clicked.disconnect()
        button.clicked.connect(
            lambda _=False, b=button: pressed.append(b.text()))
    dialog.show()
    try:
        QTest.keyClick(dialog.focusWidget() or dialog, Qt.Key.Key_Return)
        assert pressed == [text]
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


def _button_boxes():
    """(file:line, uses role=primary) of every function that builds a
    QDialogButtonBox. Read from the source, because several dialogs are
    built inside a menu handler and exec'd at once."""
    for path in sorted([*(ROOT / "gui").rglob("*.py"),
                        *(ROOT / "timeline_ui").rglob("*.py")]):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.FunctionDef):
                continue
            calls = [n for n in ast.walk(node) if isinstance(n, ast.Call)]
            boxes = [n for n in calls if ast.unparse(n.func).split(".")[-1]
                     == "QDialogButtonBox"]
            primary = [n for n in calls
                       if [ast.unparse(a) for a in n.args]
                       == ["'role'", "'primary'"]]
            if boxes:
                yield (f"{path.relative_to(ROOT).as_posix()}:{node.lineno}",
                       len(primary) >= len(boxes))


def test_the_accept_button_of_every_dialog_is_accent_filled():
    boxes = list(_button_boxes())
    assert len(boxes) >= 15
    assert [where for where, primary in boxes if not primary] == []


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
