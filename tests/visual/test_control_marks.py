"""Combo boxes, spin boxes, check boxes and radio buttons show their marks.

The template took the combo arrow away and never drew the others: spin
buttons were stray corner lines, a ticked box was a plain square, a
partly ticked box looked empty and radio buttons were square boxes.
"""

import numpy as np
import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDoubleSpinBox, QListWidget, QListWidgetItem,
    QRadioButton, QSpinBox, QStyle, QStyleOptionComboBox,
    QStyleOptionSpinBox)

from gui.theme_tokens import THEMES
from tests.visual.harness import qimage_to_array

TRISTATE = [Qt.CheckState.Unchecked, Qt.CheckState.PartiallyChecked,
            Qt.CheckState.Checked]


@pytest.fixture(params=["dark", "light"])
def theme(request, qapp):
    from gui.theme_manager import ThemeManager
    ThemeManager().apply(qapp, request.param)
    yield THEMES[request.param]
    ThemeManager().apply(qapp, "dark")


def _pixels(widget, rect=None):
    image = widget.grab() if rect is None else widget.grab(rect)
    return qimage_to_array(image.toImage())[:, :, :3].astype(int)


def _shows(pixels, colour):
    """Pixels close to ``colour``."""
    c = QColor(colour)
    return int((np.abs(pixels - [c.red(), c.green(), c.blue()])
                .max(axis=2) < 30).sum())


@pytest.mark.parametrize("cls", [QComboBox, QSpinBox, QDoubleSpinBox])
def test_the_arrows_are_drawn(theme, cls):
    widget = cls()
    widget.resize(120, 30)
    if cls is QComboBox:
        option, control = QStyleOptionComboBox(), QStyle.ComplexControl.CC_ComboBox
        parts = [QStyle.SubControl.SC_ComboBoxArrow]
    else:
        widget.setRange(-10, 10)  # both directions possible
        option, control = QStyleOptionSpinBox(), QStyle.ComplexControl.CC_SpinBox
        parts = [QStyle.SubControl.SC_SpinBoxUp,
                 QStyle.SubControl.SC_SpinBoxDown]
    widget.ensurePolished()
    widget.initStyleOption(option)
    for part in parts:
        rect = widget.style().subControlRect(control, option, part, widget)
        assert _shows(_pixels(widget, rect), theme["text_secondary"]) >= 4
    widget.deleteLater()


def test_a_check_box_shows_its_three_states(theme):
    images = []
    for enabled in (True, False):
        for state in TRISTATE:
            box = QCheckBox()
            box.setTristate(True)
            box.setCheckState(state)
            box.setEnabled(enabled)
            box.resize(24, 24)
            images.append(_pixels(box))
            if enabled and state is Qt.CheckState.Checked:
                assert _shows(images[-1], theme["on_accent"]) >= 8  # the tick
            box.deleteLater()
    # Off, partly and on differ from each other in both rows, and a
    # disabled tick or dash is not an enabled one.
    for a, b in [(0, 1), (0, 2), (1, 2), (3, 4), (3, 5), (4, 5), (1, 4),
                 (2, 5)]:
        difference = np.abs(images[a] - images[b]).max(axis=2)
        assert (difference > 40).sum() >= 8, (a, b)


def test_radio_buttons_are_round(theme):
    window = QColor(theme["window"])
    images = []
    for checked in (False, True):
        radio = QRadioButton()
        radio.setChecked(checked)
        radio.setStyleSheet(f"background-color: {window.name()};")
        radio.resize(18, 18)
        pixels = _pixels(radio)
        # The corners of the 18 px indicator stay empty, its edge does not.
        assert _shows(pixels[:2, :2], window) == 4
        assert _shows(pixels[8:10, :2], window) < 4
        images.append(pixels)
        radio.deleteLater()
    assert _shows(images[1], theme["accent"]) >= 20
    assert _shows(images[0], theme["accent"]) == 0


def test_list_items_keep_their_background_and_show_their_tick(theme):
    """An ::indicator rule must not take over the items the way an
    ::item rule does (docs/qt-gotchas.md #1)."""
    listing = QListWidget()
    listing.resize(160, 60)
    for state in (Qt.CheckState.Unchecked, Qt.CheckState.Checked):
        item = QListWidgetItem("Row")
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(state)
        item.setBackground(QColor("#336699"))
        listing.addItem(item)
    pixels = _pixels(listing)
    assert _shows(pixels, "#336699") > 1000
    assert _shows(pixels, theme["accent"]) >= 60
    listing.deleteLater()
