"""Saving over a project file that another window or program wrote since
it was opened asks first (utils/project_file.py)."""

import os
import shutil

import pytest
from PyQt6.QtWidgets import QFileDialog, QMessageBox

from authoring import project_store
from authoring.versions import Versions
from config.models import Configuration, FixtureGroup
from tests.e2e.conftest import project_path

Button = QMessageBox.StandardButton


@pytest.fixture
def asked(monkeypatch):
    class Asked(list):
        button = Button.Cancel
    asked = Asked()

    def exec_(box):
        asked.append(box.text())
        assert box.defaultButton() is box.button(Button.Save)
        return asked.button
    monkeypatch.setattr(QMessageBox, "exec", exec_)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    return asked


@pytest.fixture
def window(main_window, tmp_path, monkeypatch):
    path = tmp_path / "mine.lms"
    shutil.copy(project_path("demos/rigs/club_band.lms"), path)
    monkeypatch.setattr(main_window, "_offer_legacy_csv_merge", lambda: None)
    monkeypatch.setattr(main_window, "_start_gdtf_autopull", lambda: None)
    main_window._pending_config_path = str(path)
    main_window._do_load_configuration()
    assert main_window.config_path == str(path)
    return main_window


def _other_window_saves(path):
    other = Configuration.load(path)
    other.groups["FROM OUTSIDE"] = FixtureGroup(
        name="FROM OUTSIDE", fixtures=[])
    other.save(path)


def _outside_kept(path):
    return "FROM OUTSIDE" in Configuration.load(path).groups


def test_own_saves_are_not_asked_about(window, asked):
    assert window.save_configuration()
    window.config.stage_width += 1
    assert window.save_configuration()
    assert asked == []


def test_a_file_that_was_only_touched_is_not_asked_about(window, asked):
    os.utime(window.config_path, (1, 1))
    assert window.save_configuration()
    assert asked == []


def test_a_deleted_file_is_written_again(window, asked):
    os.remove(window.config_path)
    assert window.save_configuration()
    assert os.path.exists(window.config_path) and asked == []


def test_cancel_keeps_the_other_change(window, asked):
    _other_window_saves(window.config_path)
    assert not window.save_configuration()
    assert "mine.lms" in asked[0]
    assert _outside_kept(window.config_path)
    assert not window.save_configuration()      # asked again, not once
    assert len(asked) == 2


def test_overwrite_replaces_it_and_asks_no_more(window, asked):
    _other_window_saves(window.config_path)
    asked.button = Button.Yes
    assert window.save_configuration()
    assert not _outside_kept(window.config_path)
    assert window.save_configuration()
    assert len(asked) == 1


def test_save_as_keeps_both(window, asked, tmp_path, monkeypatch):
    first = window.config_path
    _other_window_saves(first)
    asked.button = Button.Save
    target = str(tmp_path / "other.lms")
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *a, **k: (target, ""))
    assert window.save_configuration()
    assert _outside_kept(first)
    assert window.config_path == target and os.path.exists(target)
    assert window.save_configuration() and len(asked) == 1


def test_save_as_without_a_name_saves_nothing(window, asked, monkeypatch):
    _other_window_saves(window.config_path)
    asked.button = Button.Save
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *a, **k: ("", ""))
    assert not window.save_configuration()
    assert _outside_kept(window.config_path)


def _first_time(monkeypatch, module, name, before):
    """``before`` runs once, in front of the first call of a function."""
    real, waiting = getattr(module, name), [before]

    def wrapped(*args, **more):
        if waiting:
            waiting.pop()()
        return real(*args, **more)
    monkeypatch.setattr(module, name, wrapped)


def test_a_change_while_the_project_is_put_into_a_file_is_asked_about(
        window, asked, monkeypatch):
    """A large project takes a while. Nothing told the user yet."""
    path = window.config_path
    _first_time(monkeypatch, project_store, "_bytes_of",
                lambda: _other_window_saves(path))
    assert not window.save_configuration()
    assert len(asked) == 1 and _outside_kept(path)


def test_a_change_right_after_the_save_is_not_taken_for_the_own(
        window, asked):
    path = window.config_path
    seen, remember = window._seen_file, window._seen_file.remember

    def late(*args):
        _other_window_saves(path)
        remember(*args)
    seen.remember = late
    assert window.save_configuration()
    del seen.remember
    assert seen.changed_outside(path)
    assert not window.save_configuration()
    assert len(asked) == 1 and _outside_kept(path)


def test_a_change_during_the_question_is_asked_about_too(
        window, asked, monkeypatch):
    path = window.config_path
    _other_window_saves(path)
    asked.button = Button.Yes
    question = window._ask_about_outside_change

    def ask():
        answer = question()
        if len(asked) == 1:
            other = Configuration.load(path)
            other.stage_width = 33.0
            other.save(path)
            asked.button = Button.Cancel
        return answer
    monkeypatch.setattr(window, "_ask_about_outside_change", ask)
    assert not window.save_configuration()
    assert len(asked) == 2
    assert Configuration.load(path).stage_width == 33.0


@pytest.mark.parametrize("save", ["save_configuration",
                                  "save_configuration_as"])
def test_a_save_waits_for_an_edit_of_the_server_but_not_for_ever(
        window, asked, monkeypatch, save):
    path = window.config_path
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *a, **k: (path, ""))
    monkeypatch.setattr(project_store, "_APP_WAITS_S", 0.2)
    held = []
    real = project_store.atomic_write

    def write(*args, **more):
        try:
            with Versions(path).lock(timeout=0):
                held.append(False)
        except project_store.AuthoringError:
            held.append(True)
        real(*args, **more)
    monkeypatch.setattr(project_store, "atomic_write", write)
    assert getattr(window, save)() and held == [True]
    with Versions(path).lock():
        window.config.stage_width = 11.0
        assert getattr(window, save)()
    assert Configuration.load(path).stage_width == 11.0 and asked == []


def test_saving_works_without_a_folder_for_histories(
        window, asked, monkeypatch, tmp_path):
    from authoring import versions
    (tmp_path / "file").write_text("")
    monkeypatch.setattr(versions, "histories_folder",
                        lambda: str(tmp_path / "file"))
    assert window.save_configuration() and asked == []


def test_saving_works_with_a_full_temporary_folder(
        window, asked, monkeypatch):
    def full(*_args, **_more):
        raise OSError("No space left on device")
    monkeypatch.setattr(project_store.tempfile, "TemporaryDirectory", full)
    window.config.stage_width = 11.0
    assert window.save_configuration() and window.save_configuration()
    assert Configuration.load(window.config_path).stage_width == 11.0
    assert asked == []
