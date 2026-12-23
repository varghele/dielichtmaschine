"""The Shows tab works on its own widget copy of the open song. These
tests drive the real MainWindow through every way the two copies can
drift apart: outside writes must survive the next save, and unsaved
timeline edits must survive every reload (code review 2026-12: #1, #2,
#3, #41, #43, #48).
"""
from __future__ import annotations

import os
import threading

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


class TestStructureWritesSurvive:
    """#1: what the Structure tab writes to the open song is neither
    reverted by a save nor missing on the Shows tab."""

    def _load_on_structure(self, window, path):
        goto_tab(window, TAB_STRUCTURE)
        window.structure_tab.audio_lane.load_audio_file(path, force=True)
        wait_audio(window.structure_tab.audio_lane)

    def test_audio_loaded_there_is_saved_and_shown(
            self, songs, tmp_path, message_boxes):
        self._load_on_structure(songs, make_wav(tmp_path / "x" / "my.wav"))
        saved = save(songs, message_boxes)
        assert saved.songs["A"].timeline_data.audio_file_path == "my.wav"

        goto_tab(songs, TAB_SHOWS)
        shows_lane = songs.shows_tab.audio_lane
        wait_audio(shows_lane)
        assert os.path.basename(shows_lane.audio_file_path) == "my.wav"
        goto_tab(songs, TAB_STRUCTURE)
        saved = save(songs, message_boxes)
        assert saved.songs["A"].timeline_data.audio_file_path == "my.wav"

    def test_audio_loaded_there_keeps_unsaved_edits_and_their_undo(
            self, songs, tmp_path):
        goto_tab(songs, TAB_SHOWS)
        add_block(songs)
        # An edit that no signal announces (the config learns of it only
        # through the tab's write).
        songs.shows_tab.lane_widgets[0].lane.name = "Renamed"
        self._load_on_structure(songs, make_wav(tmp_path / "x" / "my.wav"))

        song = songs.config.songs["A"]
        assert lanes(songs.config, "A") == ["Renamed"]
        assert len(song.timeline_data.lanes[0].light_blocks) == 2
        songs.undo_stack.undo()
        assert len(song.timeline_data.lanes[0].light_blocks) == 1
        assert song.timeline_data.audio_file_path == "my.wav"

    @pytest.mark.parametrize("saved", [True, False])
    def test_missing_file_loaded_again_there_plays_on_the_shows_tab(
            self, songs, tmp_path, saved):
        """The reference stays the same, the file behind it is back."""
        path = tmp_path / "x" / "my.wav"
        song = songs.config.songs["A"]
        song.timeline_data.audio_file_path = "my.wav" if saved else str(path)
        if not saved:
            songs.config._loaded_from = songs.config_path = None
        songs._rebind_tabs_to_config()
        assert not songs.shows_tab.audio_lane.audio_file_path
        self._load_on_structure(songs, make_wav(path))
        goto_tab(songs, TAB_SHOWS)
        shows_lane = songs.shows_tab.audio_lane
        wait_audio(shows_lane)
        assert os.path.basename(shows_lane.audio_file_path) == "my.wav"

    def test_other_file_of_the_same_name_replaces_the_first(
            self, songs, tmp_path):
        """The first one never got into the bundle (loaded before the
        project was saved), so the second one takes the plain name."""
        tab = songs.shows_tab
        location, songs.config._loaded_from = songs.config._loaded_from, None
        first = make_wav(tmp_path / "x" / "mix.wav", 1)
        songs.config.songs["A"].timeline_data.audio_file_path = first
        tab._load_show("A")
        wait_audio(tab.audio_lane)
        songs.config._loaded_from = location
        os.remove(first)   # or the Structure tab bundles it on opening

        second = make_wav(tmp_path / "y" / "mix.wav", 2)
        self._load_on_structure(songs, second)
        goto_tab(songs, TAB_SHOWS)
        wait_audio(tab.audio_lane)
        with open(tab.audio_lane.audio_file_path, "rb") as loaded, \
                open(second, "rb") as wanted:
            assert loaded.read() == wanted.read()

    def test_generated_lanes_replace_the_timeline(
            self, songs, message_boxes):
        from gui.dialogs.autogen_dialog import AutogenJob
        goto_tab(songs, TAB_SHOWS)
        songs.shows_tab.lane_widgets[0].lane.name = "Pending"
        structure = songs.structure_tab
        structure._autogen_job = AutogenJob(songs.config,
                                            songs.config.songs["A"])
        message_boxes.expect("Autogenerate")
        structure._on_autogen_finished([lane("Gen 1"), lane("Gen 2")])

        assert [w.lane.name for w in songs.shows_tab.lane_widgets] == [
            "Gen 1", "Gen 2"]
        assert lanes(save(songs, message_boxes), "A") == ["Gen 1", "Gen 2"]

    def test_unchanged_song_is_not_reloaded_or_rewritten(self, songs):
        goto_tab(songs, TAB_SHOWS)
        widgets = list(songs.shows_tab.lane_widgets)
        stored = songs.config.songs["A"].timeline_data.lanes
        goto_tab(songs, TAB_STRUCTURE)
        goto_tab(songs, TAB_SHOWS)
        assert songs.shows_tab.lane_widgets == widgets
        assert songs.config.songs["A"].timeline_data.lanes is stored


class TestAudioReference:
    """#2: a file that is missing right now is still the song's file."""

    @pytest.fixture
    def missing(self, songs, tmp_path):
        for name in ("A", "B"):
            songs.config.songs[name].timeline_data.audio_file_path = \
                f"{name}.wav"
        songs._rebind_tabs_to_config()
        assert not songs.shows_tab.audio_lane.audio_file_path
        return songs

    def test_missing_file_keeps_its_reference(
            self, missing, tmp_path, message_boxes):
        goto_tab(missing, TAB_SHOWS)
        add_block(missing)
        goto_tab(missing, TAB_STRUCTURE)
        saved = save(missing, message_boxes)
        assert [saved.songs[n].timeline_data.audio_file_path
                for n in "AB"] == ["A.wav", "B.wav"]

        # The folder comes back: the song plays again.
        make_wav(tmp_path / "project" / "audiofiles" / "A.wav")
        missing.config = saved
        missing._rebind_tabs_to_config()
        shows_lane = missing.shows_tab.audio_lane
        wait_audio(shows_lane)
        assert os.path.basename(shows_lane.audio_file_path) == "A.wav"

    def test_removing_the_audio_clears_the_reference(
            self, missing, tmp_path, message_boxes):
        make_wav(tmp_path / "project" / "audiofiles" / "A.wav")
        missing.shows_tab._load_show("A")
        wait_audio(missing.shows_tab.audio_lane)
        missing.shows_tab.audio_lane.clear_audio()
        saved = save(missing, message_boxes)
        assert not saved.songs["A"].timeline_data.audio_file_path

    def test_file_picked_just_before_a_song_switch_is_kept(
            self, songs, tmp_path):
        tab = songs.shows_tab
        path = make_wav(tmp_path / "x" / "late.wav")
        tab.audio_lane.load_audio_file(path, force=True)
        tab.show_combo.setCurrentIndex(tab.show_combo.findData("B"))
        assert songs.config.songs["A"].timeline_data.audio_file_path == path
        tab.show_combo.setCurrentIndex(tab.show_combo.findData("A"))
        wait_audio(tab.audio_lane)
        assert songs.config.songs["A"].timeline_data.audio_file_path == \
            "late.wav"

    def test_video_render_finds_the_open_songs_audio(self, songs, tmp_path):
        from utils.render.offline_renderer import OfflineRenderer
        goto_tab(songs, TAB_SHOWS)
        lane_widget = songs.shows_tab.audio_lane
        lane_widget.load_audio_file(make_wav(tmp_path / "x" / "my.wav"),
                                    force=True)
        wait_audio(lane_widget)
        songs.shows_tab.save_to_config()
        renderer = OfflineRenderer(songs.config, songs.config.songs["A"], {})
        assert renderer._resolve_audio_path() == str(
            tmp_path / "project" / "audiofiles" / "my.wav")

    def test_absolute_path_from_another_pc_is_found_in_the_bundle(
            self, songs, tmp_path):
        """Older versions stored the open song's audio that way."""
        for name in ("A", "B"):
            make_wav(tmp_path / "project" / "audiofiles" / f"{name}.wav")
            songs.config.songs[name].timeline_data.audio_file_path = \
                str(tmp_path / "other pc" / "audiofiles" / f"{name}.wav")
        songs._rebind_tabs_to_config()
        goto_tab(songs, TAB_STRUCTURE)
        songs.structure_tab.show_combo.setCurrentText("B")
        lane_widget = songs.structure_tab.audio_lane
        wait_audio(lane_widget)
        assert os.path.basename(lane_widget.audio_file_path) == "B.wav"
        assert songs.config.songs["B"].timeline_data.audio_file_path == \
            "B.wav"

    def test_save_as_takes_absolute_references_into_the_bundle_along(
            self, songs, tmp_path, message_boxes, monkeypatch):
        songs.config.songs["C"].timeline_data.audio_file_path = make_wav(
            tmp_path / "project" / "audiofiles" / "c.wav")
        elsewhere = tmp_path / "elsewhere" / "copy.lms"
        elsewhere.parent.mkdir()
        monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(
            lambda *a, **k: (str(elsewhere), "")))
        message_boxes.expect("Success")
        songs.save_configuration_as()
        assert Configuration.load(str(elsewhere)).songs[
            "C"].timeline_data.audio_file_path == "c.wav"
        assert (elsewhere.parent / "audiofiles" / "c.wav").is_file()

    def test_bundled_file_is_stored_by_name_and_follows_save_as(
            self, songs, tmp_path, message_boxes, monkeypatch):
        goto_tab(songs, TAB_SHOWS)
        lane_widget = songs.shows_tab.audio_lane
        lane_widget.load_audio_file(make_wav(tmp_path / "x" / "my.wav", 7),
                                    force=True)
        wait_audio(lane_widget)
        saved = save(songs, message_boxes)
        assert saved.songs["A"].timeline_data.audio_file_path == "my.wav"

        elsewhere = tmp_path / "elsewhere" / "copy.lms"
        make_wav(elsewhere.parent / "audiofiles" / "my.wav", 9)
        monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(
            lambda *a, **k: (str(elsewhere), "")))
        message_boxes.expect("Success")
        songs.save_configuration_as()
        copy = Configuration.load(str(elsewhere))
        stored = copy.songs["A"].timeline_data.audio_file_path
        assert (elsewhere.parent / "audiofiles" / stored).read_bytes() == \
            (tmp_path / "x" / "my.wav").read_bytes()


class TestSongSelectionSync:
    """#3: the two tabs follow each other's song, and a rename, delete or
    create on the Structure tab never detaches the Shows tab."""

    def _select(self, window, name):
        window.structure_tab.show_combo.setCurrentText(name)

    @pytest.mark.parametrize("visit_shows_first", [False, True])
    def test_edits_after_a_rename_are_saved(
            self, songs, inputs, message_boxes, visit_shows_first):
        if visit_shows_first:
            goto_tab(songs, TAB_SHOWS)
            songs.shows_tab.lane_widgets[0].lane.name = "Pending"
        goto_tab(songs, TAB_STRUCTURE)
        inputs.answer("Rename Song", "NEW")
        message_boxes.expect("Success")
        songs.structure_tab.rename_show_btn.click()
        assert songs.shows_tab.current_song_name == "NEW"

        goto_tab(songs, TAB_SHOWS)
        assert songs.shows_tab.show_combo.currentData() == "NEW"
        add_block(songs)
        saved = save(songs, message_boxes)
        assert "A" not in saved.songs
        assert len(saved.songs["NEW"].timeline_data.lanes[0]
                   .light_blocks) == 2
        assert lanes(saved, "NEW") == [
            "Pending" if visit_shows_first else "A lane"]

    def test_selecting_a_song_keeps_the_other_songs_edits(self, songs):
        goto_tab(songs, TAB_SHOWS)
        songs.shows_tab.lane_widgets[0].lane.name = "Pending"
        goto_tab(songs, TAB_STRUCTURE)
        self._select(songs, "B")
        assert songs.shows_tab.current_song_name == "B"
        assert [w.lane.name for w in songs.shows_tab.lane_widgets] == [
            "B lane"]
        assert lanes(songs.config, "A") == ["Pending"]

        goto_tab(songs, TAB_SHOWS)
        songs.shows_tab.show_combo.setCurrentIndex(
            songs.shows_tab.show_combo.findData("C"))
        assert songs.structure_tab.current_song_name == "C"

    def test_slow_decode_there_keeps_the_file_just_picked_here(
            self, songs, tmp_path, monkeypatch):
        """Opening a song decodes its audio on both tabs. The Structure
        tab finishing late must not put the old file back."""
        from timeline_ui.audio_waveform_widget import AudioLoaderThread
        bundle = tmp_path / "project" / "audiofiles"
        old = make_wav(bundle / "old.wav")
        songs.config.songs["B"].timeline_data.audio_file_path = "old.wav"
        goto_tab(songs, TAB_SHOWS)
        tab, structure = songs.shows_tab, songs.structure_tab
        release = threading.Event()
        decode = AudioLoaderThread.run

        def run(thread):
            if thread.file_path == old:
                release.wait(10)
            decode(thread)
        monkeypatch.setattr(AudioLoaderThread, "run", run)
        try:
            tab.show_combo.setCurrentIndex(tab.show_combo.findData("B"))
            tab.audio_lane.load_audio_file(
                make_wav(tmp_path / "x" / "new.wav"), force=True)
            wait_audio(tab.audio_lane)
        finally:
            release.set()
        wait_audio(structure.audio_lane)
        wait_audio(tab.audio_lane)
        assert songs.config.songs["B"].timeline_data.audio_file_path == \
            "new.wav"
        for lane_widget in (tab.audio_lane, structure.audio_lane):
            assert os.path.basename(lane_widget.audio_file_path) == "new.wav"

    def test_closing_waits_for_the_decodes_of_both_tabs(
            self, songs, tmp_path, monkeypatch):
        """A QThread destroyed while running aborts the process."""
        from timeline_ui.audio_waveform_widget import AudioLoaderThread
        make_wav(tmp_path / "project" / "audiofiles" / "b.wav")
        songs.config.songs["B"].timeline_data.audio_file_path = "b.wav"
        goto_tab(songs, TAB_SHOWS)
        release = threading.Event()
        decode = AudioLoaderThread.run

        def run(thread):
            release.wait(10)
            decode(thread)
        monkeypatch.setattr(AudioLoaderThread, "run", run)
        tab = songs.shows_tab
        tab.show_combo.setCurrentIndex(tab.show_combo.findData("B"))
        threads = [t.audio_lane.audio_loader_thread
                   for t in (tab, songs.structure_tab)]
        assert all(thread.isRunning() for thread in threads)
        threading.Timer(0.2, release.set).start()
        try:
            songs._may_leave_project = lambda: True     # "Don't Save"
            songs.close()
            assert not any(thread.isRunning() for thread in threads)
        finally:
            release.set()
            for thread in threads:
                thread.wait(10000)

    def test_deleting_the_open_song_opens_the_next_one(
            self, songs, message_boxes, monkeypatch):
        monkeypatch.setattr(QMessageBox, "question", staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Yes))
        goto_tab(songs, TAB_STRUCTURE)
        for left in ("B", "C", ""):
            message_boxes.expect("Success")
            songs.structure_tab.delete_show_btn.click()
            assert songs.shows_tab.current_song_name == left
        assert songs.shows_tab.lane_widgets == []

    def test_a_new_song_opens_on_both_tabs(self, songs, inputs):
        goto_tab(songs, TAB_STRUCTURE)
        inputs.answer("Create New Song", "Fresh")
        songs.structure_tab._create_new_show()
        assert songs.shows_tab.current_song_name == "Fresh"
        assert songs.shows_tab.show_combo.currentData() == "Fresh"

    def test_a_running_show_keeps_its_song(self, songs, inputs,
                                           message_boxes):
        """Started from the LIVE tab, the show runs on while the user
        looks at other songs or renames the running one."""
        tab = songs.shows_tab
        goto_tab(songs, TAB_STRUCTURE)
        tab.live_transport().play()
        assert tab.is_playing
        inputs.answer("Rename Song", "NEW")
        message_boxes.expect("Success")
        songs.structure_tab.rename_show_btn.click()
        self._select(songs, "B")
        assert tab.is_playing
        assert tab.current_song_name == "NEW"
        tab._stop_playback()

    def test_an_armed_chase_keeps_its_song(self, songs, monkeypatch):
        monkeypatch.setattr(songs, "ltc_chase_armed", lambda: True)
        goto_tab(songs, TAB_STRUCTURE)
        self._select(songs, "B")
        assert songs.shows_tab.current_song_name == "A"
        songs.shows_tab.chase_transport().load_song("C")
        assert songs.structure_tab.current_song_name == "B"

    def test_an_unsaved_project_warns_about_bundling_only_once(
            self, songs, tmp_path, message_boxes):
        songs.config._loaded_from = None
        songs.config_path = None
        goto_tab(songs, TAB_STRUCTURE)
        audio = songs.structure_tab.audio_lane
        message_boxes.expect("Audio Not Bundled")
        audio.load_audio_file(make_wav(tmp_path / "x" / "my.wav"), force=True)
        wait_audio(audio)
        for name in ("B", "A"):   # reopening the song is no new load
            songs.shows_tab.show_combo.setCurrentIndex(
                songs.shows_tab.show_combo.findData(name))
            wait_audio(audio)


class TestImportOverTheOpenSong:
    """#43: the imported song replaces the open one, on screen and in
    the next save."""

    @pytest.fixture
    def imported(self, songs, monkeypatch):
        goto_tab(songs, TAB_SHOWS)
        songs.shows_tab.lane_widgets[0].lane.name = "Overwritten"
        monkeypatch.setattr(QMessageBox, "question", staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Yes))
        song = make_song("A")
        song.timeline_data.lanes = [lane(f"Imported {i}") for i in range(3)]

        def pick(path):
            monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(
                lambda *a, **k: (str(path), "")))
        return song, pick

    def _check(self, window, message_boxes):
        names = ["Imported 0", "Imported 1", "Imported 2"]
        assert [w.lane.name for w in window.shows_tab.lane_widgets] == names
        saved = save(window, message_boxes)
        assert lanes(saved, "A") == names
        assert lanes(saved, "B") == ["B lane"]

    def test_show_structure_import(self, songs, imported, tmp_path,
                                   message_boxes):
        from utils.show_io import write_show
        song, pick = imported
        path = tmp_path / "A.yaml"
        write_show(str(path), song)
        pick(path)
        message_boxes.expect("Imported")
        songs.actionImportShowStructure.trigger()
        self._check(songs, message_boxes)

    def test_shows_from_config_import(self, songs, imported, tmp_path,
                                      dialogs, message_boxes):
        from PyQt6.QtWidgets import QComboBox
        song, pick = imported
        source = Configuration(fixtures=[], groups={}, universes={})
        source.songs = {"A": song}
        path = tmp_path / "source.yaml"
        source.save(str(path))
        pick(path)

        def overwrite(dialog):
            combo = dialog.findChild(QComboBox)
            combo.setCurrentIndex(combo.findData("overwrite"))
            return 1
        dialogs.on("Import Songs from source.yaml", overwrite)
        message_boxes.expect("Imported")
        songs.import_shows_from_config_file()
        self._check(songs, message_boxes)


class TestPartsFollow:
    """#48: part edits on the Structure tab reach the open song on the
    Shows tab, without a reload of its lanes. Song A is 16 s long."""

    @pytest.fixture
    def structure(self, songs, monkeypatch):
        monkeypatch.setattr(QMessageBox, "question", staticmethod(
            lambda *a, **k: QMessageBox.StandardButton.Yes))
        goto_tab(songs, TAB_SHOWS)
        assert songs.shows_tab.total_time_label.text() == "/ 00:16.00"
        goto_tab(songs, TAB_STRUCTURE)
        yield songs.structure_tab
        songs.shows_tab._stop_playback()

    @staticmethod
    def _shows(window, seconds, names):
        """Everything on the Shows tab agrees on the new structure."""
        goto_tab(window, TAB_SHOWS)
        tab = window.shows_tab
        timelines = [tab.master_timeline.timeline_widget,
                     tab.audio_lane.timeline_widget,
                     *(w.timeline_widget for w in tab.lane_widgets)]
        assert len(timelines) == 3
        for holder in (tab, *timelines):
            assert holder.song_structure.get_total_duration() == seconds
            assert [p.name for p in holder.song_structure.parts] == names
        assert tab.total_time_label.text() == \
            f"/ {tab._format_time(seconds)}"

    def test_add_reorder_and_delete(self, songs, structure):
        structure.add_part_tile.click()
        self._shows(songs, 32.0, ["A", "Part 2"])
        goto_tab(songs, TAB_STRUCTURE)
        structure.move_right_btn.click()   # the first part
        self._shows(songs, 32.0, ["Part 2", "A"])
        goto_tab(songs, TAB_STRUCTURE)
        structure.delete_part_btn.click()
        self._shows(songs, 16.0, ["A"])

    def test_bars_and_tempo(self, songs, structure):
        structure.bars_spin.setValue(4)
        self._shows(songs, 8.0, ["A"])
        goto_tab(songs, TAB_STRUCTURE)
        structure.bpm_spin.setValue(60.0)
        self._shows(songs, 16.0, ["A"])

    def test_lanes_and_undo_history_stay(self, songs, structure):
        goto_tab(songs, TAB_SHOWS)
        add_block(songs)
        widgets = list(songs.shows_tab.lane_widgets)
        goto_tab(songs, TAB_STRUCTURE)
        structure.add_part_tile.click()
        self._shows(songs, 32.0, ["A", "Part 2"])
        assert songs.shows_tab.lane_widgets == widgets
        songs.undo_action.trigger()
        assert len(widgets[0].light_block_widgets) == 1

    def test_song_started_from_live_plays_the_new_part(
            self, songs, structure):
        """Without a visit to the Shows tab in between."""
        structure.add_part_tile.click()
        transport = songs.shows_tab.live_transport()
        assert transport.duration() == 32.0
        transport.play()
        songs.shows_tab._seek_to(20.0)
        songs.shows_tab._update_playback()
        assert transport.is_playing()

    def test_part_added_while_the_song_plays(self, songs, structure):
        tab = songs.shows_tab
        tab._start_playback()
        tab._seek_to(15.0)
        structure.add_part_tile.click()
        assert tab.is_playing
        tab._seek_to(20.0)
        tab._update_playback()
        assert tab.is_playing

    def test_playhead_behind_the_new_end_returns_to_the_start(
            self, songs, structure):
        songs.shows_tab._seek_to(12.0)
        structure.bars_spin.setValue(4)
        self._shows(songs, 8.0, ["A"])
        assert songs.shows_tab.playhead_position == 0.0
