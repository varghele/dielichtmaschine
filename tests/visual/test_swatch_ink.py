"""Colour swatches show their colour and a label that can be read on it.

The quick presets were painted from RGB alone, so White (RGB 0, W 255)
was a black button, and picked their ink by HSL lightness, which put
white text on yellow, lime and cyan.
"""

import re

import pytest
from PyQt6.QtGui import QColor

from config.models import ColourBlock


def _relative_luminance(color):
    channels = []
    for value in (color.redF(), color.greenF(), color.blueF()):
        channels.append(value / 12.92 if value <= 0.04045
                        else ((value + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def _contrast(a, b):
    high, low = sorted((_relative_luminance(QColor(a)),
                        _relative_luminance(QColor(b))), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _ink(button):
    return re.search(r"[;\s]color: (#\w{6})", button.styleSheet()).group(1)


def _fill(button):
    button.resize(120, 35)
    return button.grab().toImage().pixelColor(8, 8)


@pytest.fixture
def presets(qapp):
    from gui.theme_manager import ThemeManager
    from timeline_ui.colour_block_dialog import ColourBlockDialog
    ThemeManager().apply(qapp, "dark")
    dialog = ColourBlockDialog(ColourBlock(0.0, 1.0))
    yield dict(zip([p[0] for p in dialog.PRESET_COLORS],
                   dialog.preset_buttons))
    dialog.deleteLater()


def test_the_white_preset_is_white(presets):
    assert _fill(presets["White"]).name() == "#ffffff"


def test_every_preset_label_is_readable(presets):
    for name, button in presets.items():
        assert _contrast(_ink(button), _fill(button)) >= 2.5, name


@pytest.mark.parametrize("fill", ["#ffff00", "#00ffff", "#4f7fff", "#101010",
                                  "#ff0000", "#ffffff"])
def test_the_structure_colour_button_is_readable(qapp, fill):
    from gui.tabs.structure_tab import ColorButton
    button = ColorButton(fill)
    assert _contrast(_ink(button), fill) >= 2.5
    button.deleteLater()
