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
from PyQt6.QtWidgets import QApplication, QFileDialog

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
