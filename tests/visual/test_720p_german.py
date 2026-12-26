"""The German app at 1280x720: longer words, the same room."""

import pytest

from tests.visual.harness import CUT_OFF, cut_off_buttons
from tests.visual.test_720p_layout import (
    TABS, W, _open_tab, assert_a_busy_live_tab_is_whole,
    assert_many_layers_need_no_width,
    assert_song_header_is_whole, assert_the_page_of_an_element_fits,
    open_small_window)
from tests.visual.test_german_dialogs import _German


@pytest.fixture(scope="module")
def german_window(qapp, tmp_path_factory):
    translator = _German()
    qapp.installTranslator(translator)
    try:
        yield from open_small_window(qapp, tmp_path_factory)
    finally:
        qapp.removeTranslator(translator)


@pytest.mark.parametrize("index, slug",
                         [pytest.param(i, s, id=s) for i, s, _ in TABS])
def test_tab_fits_720p(german_window, index, slug):
    tab = _open_tab(german_window, index)
    hint = tab.minimumSizeHint()
    assert hint.width() <= tab.width() and hint.height() <= tab.height()


@pytest.mark.parametrize("index, slug",
                         [pytest.param(i, s, id=s) for i, s, _ in TABS])
def test_no_button_is_cut_off(german_window, index, slug):
    _open_tab(german_window, index)
    assert cut_off_buttons(german_window) == [], CUT_OFF


def test_long_device_names_do_not_widen_the_window(german_window):
    """The names of the audio inputs come from the machine."""
    live, auto = german_window.live_tab, german_window.auto_tab
    name = "Focusrite Scarlett 18i20 USB 3rd Generation Line In 1/2 (hw:2,0)"
    combo = live._sync_device_combo
    _open_tab(german_window, 6)
    combo.addItem(name, name)
    text = auto._input_value.text()
    try:
        assert live.minimumSizeHint().width() <= W
        _open_tab(german_window, 5)
        auto._input_value.setText(name)
        assert auto.minimumSizeHint().width() <= W
    finally:
        combo.removeItem(combo.count() - 1)
        auto._input_value.setText(text)


def test_many_layers_need_no_width(german_window):
    assert_many_layers_need_no_width(german_window)


def test_the_page_of_an_element_fits(german_window):
    assert_the_page_of_an_element_fits(german_window)


def test_the_song_info_is_whole(german_window):
    assert_song_header_is_whole(german_window)


def test_a_busy_live_tab_is_whole(german_window):
    assert_a_busy_live_tab_is_whole(german_window)


def test_the_auto_group_rows_are_whole(german_window):
    """The mode buttons are longer in German; the row ran out of its panel
    and "100%" lost its edge."""
    from PyQt6.QtCore import QPoint
    _open_tab(german_window, 5)
    rows = german_window.auto_tab._group_rows
    assert rows
    edges = set()
    for row in rows.values():
        viewport = row.parentWidget().parentWidget()
        assert row.width() <= viewport.width()
        edges.add(row.mode_buttons["AUTO"].mapTo(viewport, QPoint(0, 0)).x())
    assert len(edges) == 1   # the names differ, the buttons line up


def test_the_grid_buttons_are_whole(german_window):
    """1/16 lost its edge as soon as a swing was set."""
    from PyQt6.QtWidgets import QApplication
    _open_tab(german_window, 4)
    tab = german_window.shows_tab
    grid = next(value for value, chip in tab.grid_chips.items()
                if chip.isChecked())
    try:
        tab._set_swing_percent(100)
        for chip in tab.grid_chips.values():
            chip.click()   # bold while it is on
            QApplication.processEvents()
            for each in tab.grid_chips.values():
                assert each.width() >= each.sizeHint().width(), each.text()
        assert tab.minimumSizeHint().width() <= W
        # The time readout gave the room; bar 128 still fits.
        tab.time_label.setText("TAKT 128.3 · 11:52.6")
        assert tab.time_label.width() >= tab.time_label.sizeHint().width()
    finally:
        tab._set_swing_percent(0)
        tab.grid_chips[grid].click()
        tab.time_label.setText(tab._format_readout(0.0))
