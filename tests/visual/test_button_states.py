"""A disabled button looks disabled, whatever its role.

The template handled :disabled for five roles; in the others an enabled
and a disabled button were the same pixels (PLAY without songs, + LANE on
a locked song, INSPECTOR before a generation).
"""

import re

import numpy as np
import pytest
from PyQt6.QtWidgets import QPushButton

from gui.theme_tokens import template_path
from tests.visual.harness import qimage_to_array

with open(template_path(), encoding="utf-8") as _f:
    ROLES = sorted(set(re.findall(r'QPushButton\[role="([\w-]+)"\]', _f.read())))
#: Glyph-free status squares; their colour is a status, not a state.
ROLES.remove("status-pill")


def _pixels(role, enabled, checked):
    button = QPushButton("LABEL")
    button.setProperty("role", role)
    button.setCheckable(True)
    button.setChecked(checked)
    button.setEnabled(enabled)
    button.resize(120, 36)
    pixels = qimage_to_array(button.grab().toImage())[:, :, :3].astype(int)
    button.deleteLater()
    return pixels


@pytest.mark.parametrize("checked", [False, True], ids=["off", "checked"])
@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("role", ["", *ROLES])
def test_disabled_differs_from_enabled(qapp, role, theme, checked):
    from gui.theme_manager import ThemeManager
    ThemeManager().apply(qapp, theme)
    difference = np.abs(_pixels(role, True, checked)
                        - _pixels(role, False, checked)).max(axis=2)
    assert (difference > 40).sum() > 50, (
        f'docs/design/GUIDE.md, "States": role {role!r} looks the same '
        "disabled; give it a :disabled rule in theme.qss.template")


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("role", ["", "cta-outline", "output-select",
                                  "segment", "destructive-outline"])
def test_a_toggle_shows_that_it_is_on(qapp, role, theme):
    """PLACE MARK, INSPECTOR and LOCK looked the same on and off."""
    from gui.theme_manager import ThemeManager
    ThemeManager().apply(qapp, theme)
    assert (_pixels(role, True, True) != _pixels(role, True, False)).any()


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_the_rotate_buttons_look_disabled(qapp, theme):
    """The +90 buttons keep their axis colour only while they work."""
    from gui.dialogs.orientation_dialog import OrientationPanel
    from gui.theme_manager import ThemeManager
    ThemeManager().apply(qapp, theme)
    panel = OrientationPanel([])
    for button in (panel.yaw_90_btn, panel.pitch_90_btn, panel.roll_90_btn):
        images = []
        for enabled in (True, False):
            button.setEnabled(enabled)
            images.append(button.grab().toImage())
        assert images[0].pixelColor(4, 4) != images[1].pixelColor(4, 4)
    panel.deleteLater()


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_a_disabled_checked_button_still_shows_it(qapp, theme):
    from gui.theme_manager import ThemeManager
    ThemeManager().apply(qapp, theme)
    for role in ("output-select", "segment", "mode-chip"):
        assert (_pixels(role, False, True) != _pixels(role, False, False)).any()
