"""Audio files when songs are deleted or imported from another project,
driven through the real MainWindow (code review 2026-12: #8, #9, #13).
"""
from __future__ import annotations

import os

import pytest
from PyQt6.QtWidgets import QCheckBox, QFileDialog, QMessageBox

from config.models import Configuration
from tests.e2e.conftest import TAB_SHOWS, TAB_STRUCTURE, goto_tab
from tests.e2e.test_project_file_safety import (  # noqa: F401 (fixture)
    make_song, make_wav, project, save, wait_audio)


@pytest.fixture
def bundle(project, tmp_path):  # noqa: F811
    """Songs A and B share mix.wav, C has its own file outside."""
    folder = tmp_path / "project" / "audiofiles"
    make_wav(folder / "mix.wav", 100)
    outside = make_wav(tmp_path / "elsewhere" / "mix.wav", 200)
    songs = project.config.songs
    songs["C"] = make_song("C")
    for name, reference in (("A", "mix.wav"), ("B", "mix.wav"),
                            ("C", outside)):
        songs[name].timeline_data.audio_file_path = reference
    project.config.save(project.config_path)
    project._rebind_tabs_to_config()
    goto_tab(project, TAB_STRUCTURE)
    wait_audio(project.structure_tab.audio_lane)
    wait_audio(project.shows_tab.audio_lane)
    return folder


def delete_song(window, name, monkeypatch, message_boxes):
    monkeypatch.setattr(QMessageBox, "question", staticmethod(
        lambda *a, **k: QMessageBox.StandardButton.Yes))
    tab = window.structure_tab
    tab.show_combo.setCurrentText(name)
    assert tab.current_song_name == name
    message_boxes.expect("Success")
    tab.delete_show_btn.click()
    assert name not in window.config.songs


class TestDeletingASong:
    def test_a_shared_file_stays_until_the_last_song_is_gone(
            self, project, bundle, monkeypatch, message_boxes):  # noqa: F811
        delete_song(project, "A", monkeypatch, message_boxes)
        save(project, message_boxes)
        assert (bundle / "mix.wav").is_file()
        delete_song(project, "B", monkeypatch, message_boxes)
        # Not saved yet: the project on disk still plays it.
        assert (bundle / "mix.wav").is_file()
        save(project, message_boxes)
        assert not (bundle / "mix.wav").exists()

    def test_a_file_outside_the_project_is_never_touched(
            self, project, bundle, tmp_path, monkeypatch,  # noqa: F811
            message_boxes):
        """Nor is the bundle's file that happens to have its name."""
        delete_song(project, "C", monkeypatch, message_boxes)
        save(project, message_boxes)
        assert (tmp_path / "elsewhere" / "mix.wav").is_file()
        assert (bundle / "mix.wav").is_file()

    def test_dropped_with_the_project_it_was_deleted_in(
            self, project, bundle, monkeypatch, message_boxes):  # noqa: F811
        for name in "AB":
            delete_song(project, name, monkeypatch, message_boxes)
        project.config = Configuration.load(project.config_path)
        project._rebind_tabs_to_config()
        save(project, message_boxes)
        assert (bundle / "mix.wav").is_file()
        for name in "AB":
            project.config.songs.pop(name)
        save(project, message_boxes)
        assert (bundle / "mix.wav").is_file()
