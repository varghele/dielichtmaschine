"""The open project's file and audio folder survive the actions that
write or replace a configuration (code review 2026-12: #5, #4, #49),
driven through the real MainWindow.
"""
from __future__ import annotations

import os
import pickle
import time
import wave

import pytest
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox

from config.models import (Configuration, Setlist, SetlistEntry, ShowPart,
                           Song, TimelineData)
from tests.e2e.conftest import TAB_SHOWS, TAB_STRUCTURE, goto_tab


def make_wav(path, value=0, frames=4410):
    """A short mono wav whose samples are all ``value``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(44100)
        w.writeframes(int(value).to_bytes(2, "little", signed=True) * frames)
    return str(path)


def wait_audio(lane, timeout=10.0):
    """Let the lane's loader thread finish and its result arrive."""
    deadline = time.monotonic() + timeout
    while lane._is_loading_audio and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)
    assert not lane._is_loading_audio
    QApplication.processEvents()


def make_song(name, audio=None):
    return Song(name=name,
                parts=[ShowPart(name="A", color="#888888", signature="4/4",
                                bpm=120.0, num_bars=8,
                                transition="instant")],
                effects=[], timeline_data=TimelineData(audio_file_path=audio))


@pytest.fixture
def project(main_window, tmp_path):
    """A saved project with songs A and B, open in the window."""
    path = tmp_path / "project" / "p.lms"
    path.parent.mkdir()
    cfg = Configuration(fixtures=[], groups={}, universes={})
    cfg.songs = {name: make_song(name) for name in ("A", "B")}
    cfg.setlist = Setlist(entries=[SetlistEntry(song=n) for n in cfg.songs])
    cfg.save(str(path))
    main_window.config = Configuration.load(str(path))
    main_window.config_path = str(path)
    main_window._rebind_tabs_to_config()
    main_window._mark_config_clean()
    return main_window


def save(window, message_boxes):
    message_boxes.expect("Success")
    window.save_configuration()
    return Configuration.load(window.config_path)


class TestConfigHashLeavesTheProjectAlone:
    def test_hash_has_no_side_effect_and_matches_the_saved_file(
            self, project):
        import hashlib
        from utils.morph.plan import config_hash
        with open(project.config_path, "rb") as f:
            on_disk = hashlib.sha256(f.read()).hexdigest()
        before = pickle.dumps(project.config)
        # Saved morph plans pin this value: sha256 of the saved bytes.
        assert config_hash(project.config) == on_disk
        assert pickle.dumps(project.config) == before

    def test_audio_loaded_after_a_cancelled_export_joins_the_bundle(
            self, project, tmp_path, dialogs, message_boxes):
        dialogs.on("WorkspaceOptionsDialog", lambda dialog: 0)   # Cancel
        project.create_workspace()
        assert not project.is_config_dirty()

        goto_tab(project, TAB_SHOWS)
        lane = project.shows_tab.audio_lane
        lane.load_audio_file(make_wav(tmp_path / "src" / "new.wav"),
                             force=True)
        wait_audio(lane)
        assert (tmp_path / "project" / "audiofiles" / "new.wav").is_file()

    def test_synchronous_autosave_fallback_keeps_the_location(
            self, project, tmp_path, monkeypatch):
        def unpicklable():
            raise TypeError("unpicklable")
        monkeypatch.setattr(project, "_config_snapshot_bytes", unpicklable)
        project._autosave_write_async(str(tmp_path / "backup.yaml"))
        assert project.config._loaded_from == project.config_path


class TestSameNamedAudioFiles:
    """Two different mix.wav files both survive in the bundle (#49)."""

    def _bundle(self, tmp_path):
        folder = tmp_path / "project" / "audiofiles"
        return {p.name: p.read_bytes() for p in folder.iterdir()}

    def _load(self, tab, song, path):
        tab.show_combo.setCurrentIndex(
            max(tab.show_combo.findData(song), tab.show_combo.findText(song)))
        assert tab.current_song_name == song
        tab.audio_lane.load_audio_file(path, force=True)
        wait_audio(tab.audio_lane)

    @pytest.mark.parametrize("index, attr", [(TAB_SHOWS, "shows_tab"),
                                             (TAB_STRUCTURE, "structure_tab")])
    def test_both_files_survive(self, project, tmp_path, index, attr):
        goto_tab(project, index)
        tab = getattr(project, attr)
        x = make_wav(tmp_path / "x" / "mix.wav", 100)
        y = make_wav(tmp_path / "y" / "mix.wav", 200)
        self._load(tab, "A", x)
        self._load(tab, "B", y)

        def stored(song):
            return os.path.basename(
                project.config.songs[song].timeline_data.audio_file_path)
        assert (stored("A"), stored("B")) == ("mix.wav", "mix-2.wav")
        expected = {"mix.wav": (tmp_path / "x/mix.wav").read_bytes(),
                    "mix-2.wav": (tmp_path / "y/mix.wav").read_bytes()}
        assert self._bundle(tmp_path) == expected

        # The same files again: no further copies, same references.
        self._load(tab, "A", x)
        self._load(tab, "B", y)
        assert self._bundle(tmp_path) == expected
        assert (stored("A"), stored("B")) == ("mix.wav", "mix-2.wav")

    def test_paths_stored_before_the_first_save_do_not_collide(
            self, project, tmp_path):
        """An unsaved project keeps absolute paths; once it is saved,
        opening the second song must not pick up the first one's file."""
        songs = project.config.songs
        for song, value in (("A", 100), ("B", 200)):
            songs[song].timeline_data.audio_file_path = make_wav(
                tmp_path / song / "mix.wav", value)
        tab = project.shows_tab
        for song in ("A", "B", "A", "B"):
            tab._load_show(song)
            wait_audio(tab.audio_lane)
        for song in ("A", "B"):
            stored = os.path.basename(
                songs[song].timeline_data.audio_file_path)
            assert self._bundle(tmp_path)[stored] == \
                (tmp_path / song / "mix.wav").read_bytes()

    def test_failed_copy_leaves_nothing_behind(self, tmp_path, monkeypatch):
        import shutil
        from utils.audio_bundle import bundle_audio_file
        source = make_wav(tmp_path / "src" / "mix.wav")
        bundle = tmp_path / "bundle"
        bundle.mkdir()

        def half(src, dst):
            with open(dst, "wb") as f:
                f.write(b"RIFF")
            raise OSError("disk full")
        with monkeypatch.context() as m:
            m.setattr(shutil, "copy2", half)
            with pytest.raises(OSError):
                bundle_audio_file(source, str(bundle))
        assert list(bundle.iterdir()) == []
        assert bundle_audio_file(source, str(bundle)) == "mix.wav"


QXW = """<?xml version="1.0" encoding="UTF-8"?>
<Workspace xmlns="http://www.qlcplus.org/Workspace">
 <Engine>
  <Fixture>
   <Manufacturer>Varytec</Manufacturer>
   <Model>Hero Spot 60</Model>
   <Mode>8 Channel</Mode>
   <ID>0</ID>
   <Name>Imported Head</Name>
   <Universe>0</Universe>
   <Address>0</Address>
   <Channels>8</Channels>
  </Fixture>
  <ChannelsGroup ID="0" Name="Heads" Value="0">0,0</ChannelsGroup>
 </Engine>
</Workspace>
"""


class TestWorkspaceImport:
    """#4: importing a rig never writes into the project that was open."""

    @pytest.fixture
    def qxw(self, tmp_path, monkeypatch):
        path = tmp_path / "rig.qxw"
        path.write_text(QXW, encoding="utf-8")
        monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(
            lambda *a, **k: (str(path), "")))
        return path

    def _answer(self, monkeypatch, button):
        asked = []

        def question(parent, title, text, *a):
            asked.append(text)
            return button
        monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
        return asked

    def test_first_save_after_the_import_asks_for_a_location(
            self, project, qxw, tmp_path, monkeypatch, message_boxes):
        asked = self._answer(monkeypatch, QMessageBox.StandardButton.Yes)
        old_path = project.config_path
        with open(old_path, "rb") as f:
            old_bytes = f.read()
        message_boxes.expect("Success")
        project.actionImportWorkspace.trigger()

        assert len(asked) == 1 and "unsaved changes" not in asked[0]
        assert [f.name for f in project.config.fixtures] == ["Imported Head"]
        assert project.is_config_dirty()
        for tab in ("config_tab", "fixtures_tab", "stage_tab",
                    "structure_tab", "shows_tab", "auto_tab", "live_tab"):
            assert getattr(project, tab).config is project.config

        # Cancelling the dialog writes nothing anywhere.
        monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(
            lambda *a, **k: ("", "")))
        project.actionSaveConfig.trigger()
        new_path = tmp_path / "imported.lms"
        monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(
            lambda *a, **k: (str(new_path), "")))
        saved = save(project, message_boxes)
        assert project.config_path == str(new_path)
        assert [f.name for f in saved.fixtures] == ["Imported Head"]
        with open(old_path, "rb") as f:
            assert f.read() == old_bytes

    def test_unsaved_changes_are_named_and_cancel_keeps_them(
            self, project, qxw, monkeypatch):
        asked = []

        def exec_(box):
            asked.append(box.text())
            return QMessageBox.StandardButton.Cancel
        monkeypatch.setattr(QMessageBox, "exec", exec_)
        config, path = project.config, project.config_path
        # A timeline edit only the Shows tab knows about so far.
        project.shows_tab._add_new_lane()
        project.shows_tab.lane_widgets[0].lane.name = "Mine"
        project.actionImportWorkspace.trigger()
        assert len(asked) == 1 and "not saved" in asked[0]
        assert "'rig.qxw'" in asked[0]
        assert project.config is config and project.config_path == path
        assert config.songs["A"].timeline_data.lanes[0].name == "Mine"

    def test_an_untouched_empty_project_is_replaced_without_asking(
            self, main_window, qxw, monkeypatch, message_boxes):
        asked = self._answer(monkeypatch, QMessageBox.StandardButton.No)
        for index in range(7):
            goto_tab(main_window, index)
        message_boxes.expect("Success")
        main_window.actionImportWorkspace.trigger()
        assert asked == []
        assert len(main_window.config.fixtures) == 1
