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

    def test_kept_for_the_other_project_in_the_folder(
            self, project, bundle, monkeypatch, message_boxes):  # noqa: F811
        """Save As next to the original: both use one audio folder."""
        for name in "AB":
            delete_song(project, name, monkeypatch, message_boxes)
        original = project.config_path
        shorter = os.path.join(os.path.dirname(original), "shorter.lms")
        monkeypatch.setattr(QFileDialog, "getSaveFileName",
                            staticmethod(lambda *a, **k: (shorter, "")))
        message_boxes.expect("Success")
        project.save_configuration_as()
        assert sorted(Configuration.load(original).songs) == ["A", "B", "C"]
        assert (bundle / "mix.wav").is_file()

    @pytest.mark.parametrize("text, kept", [
        ("songs: {X: {timeline_data: {audio_file_path: other.wav}}}", False),
        ("notes: mix.wav", False),
        ("shows: {X: {timeline_data: {audio_file_path: 'C:\\a\\mix.wav'}}}",
         True),
        ("mix.wav: [not a project", True)])
    def test_other_files_in_the_folder(self, project, bundle, monkeypatch,
                                       message_boxes, text,  # noqa: F811
                                       kept):
        (bundle.parent / "other.yaml").write_text(text)
        for name in "AB":
            delete_song(project, name, monkeypatch, message_boxes)
        save(project, message_boxes)
        assert (bundle / "mix.wav").exists() == kept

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


class TestImportShowsFromConfig:
    def _import(self, window, path, dialogs, message_boxes, monkeypatch,
                handler=lambda dialog: 1):
        asked = {}

        def pick(_parent, _title, _dir, name_filter):
            asked["filter"] = name_filter
            return str(path), ""
        monkeypatch.setattr(QFileDialog, "getOpenFileName",
                            staticmethod(pick))
        dialogs.on(f"Import Songs from {os.path.basename(path)}", handler)
        message_boxes.expect("Imported")
        window.actionImportShowsFromConfig.trigger()
        return asked["filter"], message_boxes.shown[-1][2]

    @pytest.fixture
    def last_year(self, tmp_path):
        source = Configuration(fixtures=[], groups={}, universes={})
        source.songs = {"Old": make_song("Old", audio="mix.wav")}
        path = tmp_path / "last year" / "tour.lms"
        make_wav(path.parent / "audiofiles" / "mix.wav", 77)
        source.save(str(path))
        return path

    def test_the_other_songs_file_is_not_attached(
            self, project, bundle, last_year, dialogs,  # noqa: F811
            message_boxes, monkeypatch):
        name_filter, text = self._import(
            project, last_year, dialogs, message_boxes, monkeypatch)
        assert "*.lms" in name_filter.split(";;")[0]
        assert "audio copied as 'mix-2.wav'" in text

        goto_tab(project, TAB_SHOWS)
        tab = project.shows_tab
        tab.show_combo.setCurrentIndex(tab.show_combo.findData("Old"))
        wait_audio(tab.audio_lane)
        with open(tab.audio_lane.audio_file_path, "rb") as f:
            assert f.read() == (
                last_year.parent / "audiofiles" / "mix.wav").read_bytes()
        saved = save(project, message_boxes)
        assert saved.songs["Old"].timeline_data.audio_file_path == "mix-2.wav"

    def test_into_a_project_that_was_never_saved(
            self, main_window, last_year, dialogs, message_boxes,
            monkeypatch):
        """No bundle yet: it plays the original, as loaded audio does."""
        _filter, text = self._import(
            main_window, last_year, dialogs, message_boxes, monkeypatch)
        assert "NOT FOUND" not in text
        assert main_window.config.songs["Old"].timeline_data \
            .audio_file_path == str(
                last_year.parent / "audiofiles" / "mix.wav")

    def test_without_copying_it_refers_to_the_original(
            self, project, bundle, last_year, dialogs,  # noqa: F811
            message_boxes, monkeypatch):
        def no_copy(dialog):
            dialog.findChild(QCheckBox).setChecked(False)
            return 1
        self._import(project, last_year, dialogs, message_boxes, monkeypatch,
                     no_copy)
        original = str(last_year.parent / "audiofiles" / "mix.wav")
        assert project.config.songs["Old"].timeline_data.audio_file_path \
            == original
        assert sorted(os.listdir(bundle)) == ["mix.wav"]
