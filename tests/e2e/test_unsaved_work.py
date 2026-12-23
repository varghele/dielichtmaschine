"""Leaving a project with unsaved work asks Save / Don't Save / Cancel
(user decision 2026-12-23): closing the app, opening another project, a
template or an import."""

import glob
import os

import pytest
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import QFileDialog, QMessageBox

from config.models import Configuration
from tests.e2e.conftest import project_path

Button = QMessageBox.StandardButton


@pytest.fixture
def answer(monkeypatch):
    """answer(button) sets what the user presses; .asked has the texts."""
    class Answer:
        button, asked, labels = Button.Cancel, [], []

        def __call__(self, button):
            self.button = button
    state = Answer()
    state.asked = []

    def exec_(box):
        state.asked.append(box.text())
        state.labels = [box.button(b).text().replace("&", "")
                        for b in (Button.Save, Button.Discard, Button.Cancel)]
        assert box.defaultButton() is box.button(Button.Save)
        return state.button
    monkeypatch.setattr(QMessageBox, "exec", exec_)
    return state


def _load(window, path, monkeypatch):
    monkeypatch.setattr(window, "_offer_legacy_csv_merge", lambda: None)
    monkeypatch.setattr(window, "_start_gdtf_autopull", lambda: None)
    window._pending_config_path = str(path)
    window._do_load_configuration()


@pytest.fixture
def project(main_window, tmp_path, monkeypatch):
    path = tmp_path / "mine.lms"
    Configuration.load(project_path("demos/rigs/club_band.lms")).save(
        str(path))
    _load(main_window, path, monkeypatch)
    return main_window


def _close(window, monkeypatch):
    """Whether the window accepts to be closed (without the teardown)."""
    monkeypatch.setattr(type(window), "wait_for_background_workers",
                        lambda self: None)
    event = QCloseEvent()
    window.closeEvent(event)
    return event.isAccepted()


@pytest.mark.parametrize("path", sorted(
    glob.glob(project_path("demos/rigs/*.lms"))
    + glob.glob(project_path("demos/shows/*.lms"))), ids=os.path.basename)
def test_a_project_that_was_only_looked_at_is_not_asked_about(
        main_window, answer, monkeypatch, path):
    _load(main_window, path, monkeypatch)
    for index in range(main_window.tabWidget.count()):
        main_window.tabWidget.setCurrentIndex(index)
    main_window.tabWidget.setCurrentIndex(0)
    assert main_window._may_leave_project()
    assert answer.asked == []


def test_an_untouched_app_closes_without_a_question(
        main_window, answer, monkeypatch):
    assert _close(main_window, monkeypatch)
    assert answer.asked == []


def test_cancel_keeps_the_app_open_and_running(project, answer, monkeypatch):
    project.config.setlist.name = "Edited"
    stopped = []
    monkeypatch.setattr(project.shows_tab, "cleanup",
                        lambda: stopped.append(1))
    assert not _close(project, monkeypatch)
    assert not stopped
    assert len(answer.asked) == 1 and '"mine.lms"' in answer.asked[0]
    assert answer.labels == ["Save", "Don't Save", "Cancel"]


def test_save_writes_the_project_and_closes(project, answer, monkeypatch):
    project.config.setlist.name = "Edited"
    answer(Button.Save)
    assert _close(project, monkeypatch)
    assert Configuration.load(project.config_path).setlist.name == "Edited"


def test_dont_save_leaves_the_file_and_no_recovery(
        project, answer, monkeypatch):
    with open(project.config_path, "rb") as f:
        before = f.read()
    project.config.setlist.name = "Edited"
    backup = project._autosave.maybe_backup()
    if project._autosave_worker is not None:
        project._autosave_worker.wait()
    assert os.path.exists(backup)
    answer(Button.Discard)
    assert _close(project, monkeypatch)
    with open(project.config_path, "rb") as f:
        assert f.read() == before
    assert not os.path.exists(backup)


def test_a_save_that_is_not_finished_keeps_the_project(
        main_window, answer, monkeypatch):
    """An untitled project asks where to save; cancelling that is a
    cancel, not a "Don't Save"."""
    main_window.config.workspace_path = "edited"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(
        lambda *a, **k: ("", "")))
    answer(Button.Save)
    assert not _close(main_window, monkeypatch)
    assert len(answer.asked) == 1


def test_a_save_that_fails_keeps_the_project(project, answer, monkeypatch):
    project.config.setlist.name = "Edited"

    def fail(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(project.config, "save", fail, raising=False)
    monkeypatch.setattr(Configuration, "save", fail)
    shown = []
    monkeypatch.setattr(QMessageBox, "critical", staticmethod(
        lambda parent, title, text, *a: shown.append(text)))
    answer(Button.Save)
    assert not _close(project, monkeypatch)
    assert len(shown) == 1 and "disk full" in shown[0]


@pytest.mark.parametrize("button, opens", [
    (Button.Cancel, False), (Button.Discard, True), (Button.Save, True)])
@pytest.mark.parametrize("way", ["menu", "recent"])
def test_opening_another_project_asks_first(
        project, answer, monkeypatch, tmp_path, button, opens, way):
    other = tmp_path / "other.lms"
    Configuration().save(str(other))
    started = []
    monkeypatch.setattr("gui.gui.QTimer.singleShot",
                        lambda ms, call: started.append(call))
    monkeypatch.setattr("PyQt6.QtCore.QTimer.singleShot",
                        lambda ms, call: started.append(call))
    monkeypatch.setattr(project.progress_manager, "start_modal",
                        lambda *a, **k: None)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(
        lambda *a, **k: (str(other), "")))
    project.config.setlist.name = "Edited"
    answer(button)
    if way == "menu":
        project.load_configuration()
    else:
        project.open_recent_config(str(other))
    assert len(answer.asked) == 1
    assert bool(started) is opens
