"""Saving over a project file that another window or program wrote since
it was opened asks first (utils/project_file.py)."""

import os
import shutil

import pytest
from PyQt6.QtWidgets import QFileDialog, QMessageBox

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
