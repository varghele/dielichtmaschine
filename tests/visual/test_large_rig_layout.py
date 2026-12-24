# tests/visual/test_large_rig_layout.py
"""The window fits a small screen whatever the size of the rig.

A list without a scroll bar makes its tab as large as its content, and the
largest tab sets the smallest size of the window: with 20 universes and 59
groups that was 5104 x 3452."""

import pytest
from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QApplication

from demos.generate_large_rig import build_large_rig
from tests.visual.test_720p_layout import (  # noqa: F401
    TABS, H, W, _open_tab, small_window)


@pytest.fixture(scope="module")
def large_window(small_window):  # noqa: F811
    config = build_large_rig(20)
    for uid in (1, 3, 5, 7):            # a long line of broadcast ones
        config.universes[uid].output["parameters"]["ip"] = ""
    small_window.config = config
    for tab in (small_window.config_tab, small_window.fixtures_tab,
                small_window.stage_tab, small_window.structure_tab,
                small_window.shows_tab, small_window.auto_tab,
                small_window.live_tab, small_window.midi_tab):
        tab.config = config
        tab.update_from_config()
    small_window.resize(W, H)
    return small_window


@pytest.mark.parametrize("index, slug",
                         [pytest.param(i, s, id=s) for i, s, _ in TABS])
def test_each_tab_fits(large_window, index, slug):
    tab = _open_tab(large_window, index)
    hint = tab.minimumSizeHint()
    assert (large_window.width(), large_window.height()) == (W, H)
    assert hint.width() <= tab.width() and hint.height() <= tab.height(), (
        f"{slug}: {hint.width()}x{hint.height()} in "
        f"{tab.width()}x{tab.height()}")


def _seen(area, widget):
    corner = widget.mapTo(area.viewport(), QPoint(0, 0))
    return area.viewport().rect().contains(corner)


def test_every_group_can_be_scrolled_to(large_window):
    _open_tab(large_window, 6)
    live = large_window.live_tab
    last = list(large_window.config.groups)[-1]
    grand = live._grand_fader
    for area, widget in (
            (live._bank_scroller, live._submaster_faders[last]),
            (live._tile_strip, live._select_tiles[last])):
        assert not _seen(area, widget)
        bar = area.horizontalScrollBar()
        bar.setValue(bar.maximum())
        QApplication.processEvents()
        assert _seen(area, widget)
    # As wide as in a small rig: squeezed names lose their first letters.
    columns = [fader.parent() for fader in live._submaster_faders.values()]
    assert all(c.width() >= min(c.sizeHint().width(), c.maximumWidth())
               for c in columns)
    assert grand.isVisible() and not live._bank_scroller.isAncestorOf(grand)
    assert live._all_btn.geometry().right() < live._all_btn.parent().width()
    _open_tab(large_window, 1)
    fixtures = large_window.fixtures_tab
    bar = fixtures.groups_scroller.verticalScrollBar()
    bar.setValue(bar.maximum())
    QApplication.processEvents()
    row = fixtures._groups_layout.itemAt(
        fixtures._groups_layout.count() - 1).widget()
    assert _seen(fixtures.groups_scroller, row)
    # A click selects the group and keeps the place.
    row.clicked.emit(last)
    QApplication.processEvents()
    assert bar.value() == bar.maximum() > 0


def test_what_is_wrong_is_not_cut_off(large_window):
    line = large_window.fixtures_tab.universe_usage_label
    assert line.toolTip() == line.text() and "U20 " in line.text()
    assert line.width() < line.sizeHint().width()
    assert "U1, U3, U5, U7 BROADCAST" in large_window.config_tab \
        .status_line.text()
