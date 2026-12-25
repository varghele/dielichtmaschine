"""Glyph-clipping sweep over every fixed-width text button.

Origin: the Stage tab's layer "+" button was created 32px wide while the
theme puts 14px of horizontal padding on buttons — Qt clips the label to
the 4px content rect and the user saw a cut-off sliver instead of a
plus. Functional tests can't see that; this sweep grabs each button and
asserts the rendered ink matches the text's expected extent (see
tests/visual/harness.py::assert_text_not_clipped for the two conditions).

Scope: every FIXED-WIDTH short-glyph button (the icon-button class).
Auto-sized buttons can't clip — their sizeHint uses the same font
metrics as the render. Long-text fixed-width buttons (e.g. the
Configuration tab's 115px "Refresh Devices", verified 82px of text in an
87px content rect natively) would false-positive under the offscreen
platform's wide fallback font, so they stay out of the offscreen sweep;
review those by hand when changing widths. When adding a fixed-width
icon button anywhere, add it to the collector for its tab.

Run (part of the default suite):
    pytest tests/visual/test_widget_clipping.py -q
"""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests.visual.harness import assert_text_not_clipped


def _fixtures_tab_buttons(config):
    from gui.tabs.fixtures_tab import FixturesTab
    tab = FixturesTab(config, parent=None)
    # Duplicate/Remove moved to the inspector footer as auto-sized text
    # buttons - out of sweep scope (auto-width buttons can't clip, and
    # blanking their text re-layouts the stretch row, breaking the
    # with/without-text diff). Only the fixed-width buttons stay.
    return tab, {
        "add": tab.add_btn,
        "group_add": tab.group_add_btn,
    }


def _stage_tab_buttons(config):
    from gui.tabs.stage_tab import StageTab
    tab = StageTab(config, parent=None)
    return tab, {
        "layer_add": tab.add_layer_btn,
        "layer_remove": tab.remove_layer_btn,
        "mark_add": tab.add_spot_btn,
        "mark_remove": tab.remove_item_btn,
    }


def _structure_tab_buttons(config):
    # Fixed to the width of their caps in the display font: DELETE and
    # LOCK rendered in the wider UI font and lost their first letter's
    # edge.
    from gui.tabs.structure_tab import StructureTab
    tab = StructureTab(config, parent=None)
    return tab, {
        "lock": tab.lock_song_btn,
        "rename": tab.rename_show_btn,
        "delete": tab.delete_show_btn,
    }


def _compact_audio_lane_buttons(config):
    # Timeline v3 (stage T4): the 44px audio header shrinks its chips.
    # M is a short-glyph fixed-size chip -> in sweep scope. LOAD is a
    # 56px display-caps text chip: 4 characters render wider than 56px
    # under the offscreen fallback font (native Barlow fits), so it
    # stays out of the offscreen sweep per the module docstring.
    from timeline_ui.audio_lane_widget import AudioLaneWidget
    lane = AudioLaneWidget(compact=True)
    return lane, {
        "mute": lane.mute_button,
    }


def _outside_change_buttons(config):
    # 20px high in the 26px status bar.
    from gui.outside_change import OutsideChangeNotice
    notice = OutsideChangeNotice()
    return notice, {
        "reload": notice.reload_btn,
        "dismiss": notice.dismiss_btn,
    }


_COLLECTORS = {
    "audio_compact": _compact_audio_lane_buttons,
    "fixtures": _fixtures_tab_buttons,
    "outside_change": _outside_change_buttons,
    "structure": _structure_tab_buttons,
    "stage": _stage_tab_buttons,
}


@pytest.mark.parametrize("theme", ["dark", "light"])
@pytest.mark.parametrize("tab_name", sorted(_COLLECTORS))
def test_no_button_glyph_is_clipped(qapp, sample_configuration, theme, tab_name):
    from gui.theme_manager import ThemeManager
    ThemeManager().apply(qapp, theme)

    tab, buttons = _COLLECTORS[tab_name](sample_configuration)
    try:
        assert buttons, f"collector for {tab_name} found no buttons"
        for name, button in buttons.items():
            button.adjustSize()
            try:
                assert_text_not_clipped(button)
            except AssertionError as e:
                raise AssertionError(f"[{theme}/{tab_name}.{name}] {e}") from e
    finally:
        tab.deleteLater()


def test_a_button_that_shrinks_without_its_text_is_measured(qapp):
    """Seen on Windows, where the fallback font is wider."""
    from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QWidget
    from tests.visual.harness import glyph_ink_bbox
    parent = QWidget()
    button = QPushButton("DISMISS")
    button.setStyleSheet("padding: 4px; min-width: 0; min-height: 0;")
    layout = QHBoxLayout(parent)
    layout.addWidget(button)
    layout.addStretch()         # the button gets what its text needs
    parent.resize(300, 40)
    button.adjustSize()
    before = button.minimumSize(), button.maximumSize()
    assert glyph_ink_bbox(button) is not None
    assert button.text() == "DISMISS"
    assert (button.minimumSize(), button.maximumSize()) == before
    parent.deleteLater()
