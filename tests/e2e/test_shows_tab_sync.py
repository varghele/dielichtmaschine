"""The Shows tab works on its own widget copy of the open song. These
tests drive the real MainWindow through every way the two copies can
drift apart: outside writes must survive the next save, and unsaved
timeline edits must survive every reload (code review 2026-12: #1, #2,
#3, #41, #43).
"""
from __future__ import annotations

import os

import pytest
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox

from config.models import Configuration, LightBlock, LightLane
from tests.e2e.conftest import TAB_SHOWS, TAB_STRUCTURE, goto_tab
from tests.e2e.test_project_file_safety import (  # noqa: F401 (fixture)
    make_song, make_wav, project, save, wait_audio)


def lane(name, blocks=1):
    return LightLane(name=name, light_blocks=[
        LightBlock(start_time=2.0 * i, end_time=2.0 * i + 1.0,
                   effect_name="") for i in range(blocks)])


@pytest.fixture
def songs(project):  # noqa: F811
    """Songs A, B and C with one lane (one block) each, A open."""
    project.config.songs["C"] = make_song("C")
    for name, song in project.config.songs.items():
        song.timeline_data.lanes = [lane(f"{name} lane")]
    project._rebind_tabs_to_config()
    assert project.shows_tab.current_song_name == "A"
    return project


def lanes(config, song):
    return [ln.name for ln in config.songs[song].timeline_data.lanes]


def add_block(window):
    """The + EFFECT button of the first lane, as the user clicks it."""
    widget = window.shows_tab.lane_widgets[0]
    widget.timeline_widget.playhead_position = 8.0
    widget.add_block_button.click()


class TestSteppingThroughTheSelector:
    def test_two_queued_keys_keep_every_songs_lanes(self, songs):
        goto_tab(songs, TAB_SHOWS)
        combo = songs.shows_tab.show_combo
        for _ in range(2):
            QApplication.postEvent(combo, QKeyEvent(
                QEvent.Type.KeyPress, Qt.Key.Key_Down,
                Qt.KeyboardModifier.NoModifier))
        QApplication.processEvents()
        assert songs.shows_tab.current_song_name == "C"
        songs.shows_tab.save_to_config()
        assert [lanes(songs.config, n) for n in "ABC"] == [
            ["A lane"], ["B lane"], ["C lane"]]

    def test_a_load_requested_during_a_load_runs_after_it(
            self, songs, monkeypatch):
        tab = songs.shows_tab
        real = tab._clear_light_lanes

        def reenter():
            real()
            if tab.current_song_name == "B":
                tab.show_combo.setCurrentIndex(
                    tab.show_combo.findData("C"))
        monkeypatch.setattr(tab, "_clear_light_lanes", reenter)
        tab.show_combo.setCurrentIndex(tab.show_combo.findData("B"))

        assert tab.current_song_name == "C"
        assert [w.lane.name for w in tab.lane_widgets] == ["C lane"]
        assert lanes(songs.config, "B") == ["B lane"]
