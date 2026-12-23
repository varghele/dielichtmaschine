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
    assert (difference > 40).sum() > 50


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_a_disabled_checked_button_still_shows_it(qapp, theme):
    from gui.theme_manager import ThemeManager
    ThemeManager().apply(qapp, theme)
    for role in ("output-select", "segment", "mode-chip"):
        assert (_pixels(role, False, True) != _pixels(role, False, False)).any()
