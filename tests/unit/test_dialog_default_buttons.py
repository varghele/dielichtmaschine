"""Enter in a dialog presses the button that belongs to it.

Qt hands Enter to the first auto-default button when none is set, and an
auto-default button takes it whenever it has the focus. That made Enter
"Select All" in the render dialog, "COPY TO CLIPBOARD" in two viewers,
"FROM AUDIO" in the generator and DRIVE in the venue pre-flight, which
moves the rig.
"""

import os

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
