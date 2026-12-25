"""The notice "The project changed on disk" with RELOAD, and the marker
that tells other programs what is open (gui/outside_change.py)."""

import os
import shutil

import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox

from config.models import Configuration, FixtureGroup
from tests.e2e.conftest import project_path
from tests.e2e.test_output_follows_rig import settle, wire  # noqa: F401
from utils.project_file import windows_with

Button = QMessageBox.StandardButton


@pytest.fixture
def asked(monkeypatch):
    """What the question said; .button is the answer."""
    class Asked(list):
        button, default = Button.Cancel, None
    asked = Asked()

    def exec_(box):
        asked.append(box.text())
        asked.default = box.standardButton(box.defaultButton())
        return asked.button
    monkeypatch.setattr(QMessageBox, "exec", exec_)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **k: None)
    return asked


@pytest.fixture
def window(main_window, tmp_path, monkeypatch):
    path = tmp_path / "mine.lms"
    shutil.copy(project_path("demos/shows/club_band.lms"), path)
    monkeypatch.setattr(main_window, "_offer_legacy_csv_merge", lambda: None)
    monkeypatch.setattr(main_window, "_start_gdtf_autopull", lambda: None)
    main_window.outside_change.watch._every = 0.02
    main_window._pending_config_path = str(path)
    main_window._do_load_configuration()
    main_window._update_toolbar_status()
    return main_window


def _somebody_saves(path, name="FROM OUTSIDE"):
    other = Configuration.load(path)
    other.groups[name] = FixtureGroup(name=name, fixtures=[])
    other.save(path)


def _wait(window, condition, seconds=10):
    """The 1 s tick of the window runs by hand (its timer is stopped)."""
    for _ in range(int(seconds / 0.02)):
        window._update_toolbar_status()
        if condition():
            return True
        QTest.qWait(20)
    return False


def _noticed(window):
    return not window.outside_change.notice.isHidden()


def _quiet(window):
    """Several looks later there is still no notice."""
    return not _wait(window, lambda: _noticed(window), 0.4)


def _press(button):
    QTest.mouseClick(button, Qt.MouseButton.LeftButton)


def _reload(window):
    """Press RELOAD and wait for the load, if there is one."""
    before = window.config
    _press(window.outside_change.notice.reload_btn)
    return _wait(window, lambda: window.config is not before, 2)


def test_reload_opens_what_is_on_disk(window, asked):
    assert _quiet(window)
    _somebody_saves(window.config_path)
    assert _wait(window, lambda: _noticed(window))
    assert "FROM OUTSIDE" not in window.config.groups   # not by itself
    song = window.shows_tab.current_song_name
    assert _reload(window)
    assert "FROM OUTSIDE" in window.config.groups
    assert window.shows_tab.current_song_name == song
    assert asked == [] and _quiet(window)
    assert window.save_configuration() and asked == []


def test_own_saves_are_no_news(window, asked):
    for width in (11.0, 12.0, 13.0):
        window.config.stage_width = width
        assert window.save_configuration()
        window._update_toolbar_status()
        assert not _noticed(window)
    assert _quiet(window)


def test_the_same_bytes_again_are_no_news(window):
    copy = window.config_path + ".copy"
    shutil.copy(window.config_path, copy)
    os.replace(copy, window.config_path)
    assert _quiet(window)


def test_dismissed_until_the_next_change(window):
    _somebody_saves(window.config_path)
    assert _wait(window, lambda: _noticed(window))
    _press(window.outside_change.notice.dismiss_btn)
    assert _quiet(window)
    for name in ("AGAIN", "AND AGAIN"):
        _somebody_saves(window.config_path, name)
        assert _wait(window, lambda: _noticed(window))
        _press(window.outside_change.notice.dismiss_btn)


def test_overwriting_ends_the_notice(window, asked):
    _somebody_saves(window.config_path)
    assert _wait(window, lambda: _noticed(window))
    asked.button = Button.Yes
    assert window.save_configuration()
    assert not _noticed(window)


def test_another_project_ends_the_notice(window, tmp_path):
    _somebody_saves(window.config_path)
    assert _wait(window, lambda: _noticed(window))
    other = shutil.copy(project_path("demos/rigs/club_band.lms"),
                        tmp_path / "other.lms")
    window._pending_config_path = str(other)
    window._do_load_configuration()
    assert _quiet(window)


def test_unsaved_changes_are_kept_on_cancel(window, asked):
    window.config.stage_width = 11.0
    _somebody_saves(window.config_path)
    assert _wait(window, lambda: _noticed(window))
    assert not _reload(window)
    assert len(asked) == 1 and '"mine.lms"' in asked[0] \
        and "OUTPUT" not in asked[0]
    assert asked.default == Button.Save
    assert window.config.stage_width == 11.0 and window.is_config_dirty()
    assert _noticed(window)


def test_unsaved_changes_are_thrown_away_only_after_the_question(
        window, asked):
    window.config.stage_width = 11.0
    window._autosave_tick()                 # a backup newer than the file
    window._autosave_worker.wait()
    backup = window._autosave.backup_path()
    assert os.path.exists(backup)
    _somebody_saves(window.config_path)
    os.utime(window.config_path, (1000, 1000))
    assert _wait(window, lambda: _noticed(window))
    asked.button = Button.Yes
    assert _reload(window)                  # and no "Recover?" (modals guard)
    assert "FROM OUTSIDE" in window.config.groups
    assert window.config.stage_width != 11.0
    assert not window.is_config_dirty() and not os.path.exists(backup)


def test_save_as_keeps_both(window, asked, tmp_path, monkeypatch):
    first, mine = window.config_path, str(tmp_path / "kept.lms")
    window.config.stage_width = 11.0
    _somebody_saves(first)
    assert _wait(window, lambda: _noticed(window))
    asked.button = Button.Save
    answers = [("", ""), (mine, "")]
    monkeypatch.setattr(QFileDialog, "getSaveFileName",
                        lambda *a, **k: answers.pop(0))
    assert not _reload(window)              # no name, nothing happens
    assert window.config_path == first and window.is_config_dirty()
    assert _reload(window)
    assert Configuration.load(mine).stage_width == 11.0
    assert window.config_path == first
    assert "FROM OUTSIDE" in window.config.groups


def test_a_broken_file_loses_nothing(window, asked, message_boxes):
    window.config.stage_width = 11.0
    with open(window.config_path, "w") as file:
        file.write("songs: [half a fi")
    assert _wait(window, lambda: _noticed(window))
    asked.button = Button.Yes
    message_boxes.expect("Failed to load")
    assert not _reload(window)
    assert window.config.stage_width == 11.0 and window.is_config_dirty()
    window._autosave_worker.wait()
    assert Configuration.load(
        window._autosave.backup_path()).stage_width == 11.0
    assert _wait(window, lambda: _noticed(window), 1)


def test_a_show_goes_on_until_the_user_says_reload(window, asked, wire):
    window._toggle_artnet()
    assert settle(wire)
    before = window.config
    _somebody_saves(window.config_path)
    assert _wait(window, lambda: _noticed(window))
    assert settle(wire) and window.config is before
    assert not _reload(window)
    assert len(asked) == 1 and "OUTPUT" in asked[0] \
        and "not saved" not in asked[0]
    assert asked.default == Button.Cancel
    assert settle(wire) and window.shows_tab.output_on()
    asked.button = Button.Yes
    assert _reload(window)
    assert not window.shows_tab.output_on() and not settle(wire)


@pytest.mark.parametrize("running", ["playing", "waiting for LTC"])
def test_a_show_without_output_counts_too(window, asked, monkeypatch,
                                          running):
    """Nothing is sent, but the song or the wait for it would end."""
    if running == "playing":
        monkeypatch.setattr(window.shows_tab, "is_playing", True)
    else:
        monkeypatch.setattr(window, "ltc_chase_armed", lambda: True)
    assert not window.shows_tab.output_on()
    before = window.config
    _somebody_saves(window.config_path)
    assert _wait(window, lambda: _noticed(window))
    assert not _reload(window)
    assert len(asked) == 1 and "stops the show" in asked[0]
    assert window.config is before


def test_the_keyboard_never_reloads(window):
    _somebody_saves(window.config_path)
    assert _wait(window, lambda: _noticed(window))
    notice = window.outside_change.notice
    for button in (notice.reload_btn, notice.dismiss_btn):
        assert button.focusPolicy() == Qt.FocusPolicy.NoFocus


@pytest.mark.parametrize("german", [False, True], ids=["en", "de"])
def test_it_moves_nothing_and_is_whole_on_a_small_screen(
        qapp, monkeypatch, tmp_path, german):
    from tests.e2e.conftest import open_main_window
    from tests.visual.harness import cut_off_buttons
    from tests.visual.test_german_dialogs import _German
    translator = _German() if german else None
    if translator:
        qapp.installTranslator(translator)
    try:
        with open_main_window(qapp, monkeypatch) as window:
            window.setMinimumSize(1, 1)
            window.resize(1280, 720)
            window.show()
            QApplication.processEvents()
            notice, hint = window.outside_change.notice, window.status_hint
            for index in range(window.tabWidget.count()):
                window.tabWidget.setCurrentIndex(index)
                QApplication.processEvents()
                size = window.tabWidget.size()
                window.outside_change._show(True)
                QApplication.processEvents()
                assert window.tabWidget.size() == size
                assert cut_off_buttons(notice) == []
                assert notice.width() >= notice.sizeHint().width()
                right = notice.mapTo(window, QPoint(notice.width(), 0)).x()
                assert right <= window.width() and not hint.isVisible()
                # A message of the app does not take it away.
                window.statusBar().showMessage("Something")
                assert notice.isVisible()
                window.statusBar().clearMessage()
                assert not hint.isVisible()
                window.outside_change._show(False)
                QApplication.processEvents()
                assert hint.isVisible() and not notice.isVisible()
    finally:
        if translator:
            qapp.removeTranslator(translator)


def _marker(path):
    return [w.unsaved for w in windows_with(path)]


def test_the_marker_says_what_is_open(window, asked, tmp_path):
    path = window.config_path
    assert _wait(window, lambda: _marker(path) == [False])
    window.config.stage_width = 11.0
    assert _wait(window, lambda: _marker(path) == [True])
    assert window.save_configuration()
    assert _wait(window, lambda: _marker(path) == [False])
    other = str(shutil.copy(project_path("demos/rigs/club_band.lms"),
                            tmp_path / "other.lms"))
    window._pending_config_path = other
    window._do_load_configuration()
    assert _wait(window, lambda: _marker(other) == [False])
    assert _marker(path) == []
    assert asked == []
    window.closeEvent(QCloseEvent())
    assert _marker(other) == []
    window._update_toolbar_status()         # a last tick writes no new one
    QTest.qWait(60)
    assert _marker(other) == []


def test_recovered_work_is_marked_as_unsaved_at_once(
        window, monkeypatch):
    path = window.config_path
    window.config.stage_width = 11.0
    window._autosave_tick()
    window._autosave_worker.wait()
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: Button.Yes)
    window._do_load_configuration()
    window._update_toolbar_status()         # the first tick
    assert _wait(window, lambda: _marker(path) == [True], 1)


def test_the_server_and_the_window(window, tmp_path):
    """The other side of both: the store of the MCP server."""
    from authoring.errors import AuthoringError
    from authoring.project_store import ProjectStore
    from utils import project_file
    path = window.config_path
    store = ProjectStore(str(tmp_path / "history"),
                         project_file.markers_folder())

    def write(name):
        def change(config):
            config.groups[name] = FixtureGroup(name=name, fixtures=[])
            return True
        store.edit(path, store.revision(path), name, change)
    assert _wait(window, lambda: _marker(path) == [False])
    for name in ("ONE", "TWO"):
        write(name)
        assert _wait(window, lambda: _noticed(window))
    assert _reload(window) and "TWO" in window.config.groups
    assert _quiet(window)
    window.config.stage_width = 11.0
    assert _wait(window, lambda: _marker(path) == [True])
    with pytest.raises(AuthoringError) as refused:
        write("THREE")
    assert refused.value.code == "unsaved_in_app"
