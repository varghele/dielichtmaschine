"""File > New Project: an empty stage of a typed size, with nothing of the
project before (docs/stage-setup-plan.md, finding 37)."""

import os
import shutil

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QFileDialog

from config.models import Configuration, MidiBoardMap
from gui.tabs.live_tab import LiveState
from tests.e2e.conftest import TAB_FIXTURES, goto_tab, project_path
from tests.e2e.test_project_file_safety import wait_audio
from tests.e2e.test_unsaved_work import Button, _load, answer  # noqa: F401


def empty_stage(width="12.5", depth="8"):
    """The user types the size and presses OK."""
    def handler(dialog):
        assert dialog.list.currentRow() == 0
        for field, text in ((dialog.width_field, width),
                            (dialog.depth_field, depth)):
            field.selectAll()
            QTest.keyClicks(field, text)
        dialog.accept()
        return dialog.result()
    return handler


def new_with_the_key(window):
    window.show()
    window.activateWindow()
    assert QTest.qWaitForWindowActive(window)
    QTest.keyClick(window, Qt.Key.Key_N, Qt.KeyboardModifier.ControlModifier)


@pytest.fixture
def show(main_window, tmp_path, monkeypatch):
    """A show with audio that was looked at and worked on."""
    shutil.copytree(project_path("demos/shows"), tmp_path / "shows")
    path = tmp_path / "shows" / "club_band.lms"
    _load(main_window, path, monkeypatch)
    for index in range(main_window.tabWidget.count()):
        goto_tab(main_window, index)
    wait_audio(main_window.shows_tab.audio_lane)
    return main_window


def test_nothing_of_the_former_project_is_left(show, dialogs, answer):
    window, stage = show, show.stage_tab.stage_view
    stage.add_stage_element("truss-straight")
    stage.set_active_layer(window.config.stage_elements[-1].layer)
    stage.set_elements_locked(True)
    stage.scale(3, 3)
    goto_tab(window, TAB_FIXTURES)
    window.fixtures_tab.table.selectRow(0)
    window.fixtures_tab.duplicate_btn.click()
    live = window.live_tab.state
    live.set_selection(list(window.config.groups))
    live.stage_colour("red")
    live.set_dbo(True)
    live.set_grandmaster(20)
    live.set_strobe_rate(90)
    live.set_shape_size(0.2)
    live.set_shape_stagger(3)
    live.set_bpm(90)
    live.set_fade("4s", 4.0)
    live.next_up.append({"kind": "scene", "key": "x", "label": "X"})
    window.config.midi_boards["x"] = MidiBoardMap()
    assert stage.active_layer and window.rig_undo.stack.count()
    old = window.config_path

    dialogs.on("NewProjectDialog", empty_stage())
    answer(Button.Discard)
    new_with_the_key(window)

    assert len(answer.asked) == 1 and '"club_band.lms"' in answer.asked[0]
    config = window.config
    assert config == Configuration(stage_width=12.5, stage_height=8.0)
    assert window.config_path is None and old
    assert (stage.stage_width_m, stage.stage_depth_m) == (12.5, 8.0)
    assert stage.active_layer is None and not stage.elements_locked
    assert not window.stage_tab.lock_elements_btn.isChecked()
    assert window.rig_undo.stack.count() == window.undo_stack.count() == 0
    assert window.midi_tab.undo_stack.count() == 0
    assert not (live.colours or live.next_up or live.dbo or live.selected)
    assert live.grandmaster == 100
    new = LiveState()
    for name in ("strobe_rate", "shape_size", "shape_stagger", "bpm",
                 "fade_key", "fade_seconds"):
        assert getattr(live, name) == getattr(new, name), name
    assert window.fixtures_tab.table.rowCount() == 0
    for tab in (window.shows_tab, window.structure_tab):
        assert tab.audio_lane.get_audio_file_path() == ""
        wave = tab.audio_lane.timeline_widget.waveform_widget
        assert wave.audio_file is None and wave.waveform_data is None
        assert tab.total_time_label.text() == "/ 00:00"
        assert tab.show_combo.count() == 0
        assert not tab.is_playing
    assert not window.shows_tab.lane_widgets
    assert window._autosave.backup_path().endswith("untitled.autosave.yaml")
    assert not window.windowTitle().endswith(" *")
    assert window.topbar.filename_label.text().lower() == "untitled"
    assert not window.is_config_dirty()
    for index in range(window.tabWidget.count()):
        goto_tab(window, index)
    assert not window.is_config_dirty()


def test_the_plan_shows_the_new_stage_whole(show, dialogs, answer):
    view = show.stage_tab.stage_view
    goto_tab(show, 2)
    show.show()
    view.scale(4, 4)
    dialogs.on("NewProjectDialog", empty_stage("20", "10"))
    answer(Button.Discard)
    show.actionNewProject.trigger()
    goto_tab(show, 2)
    QTest.qWaitForWindowExposed(show)
    seen = view.mapToScene(view.viewport().rect()).boundingRect()
    for x, y in ((-10, -5), (10, 5)):
        assert seen.contains(*view.meters_to_pixels(x, y))


def test_the_output_goes_off(show, dialogs, answer):
    """No packet for another project unless the operator says so."""
    from unittest.mock import patch
    arbiter = show.output_arbiter()
    with patch.object(arbiter, "stop", wraps=arbiter.stop) as stop:
        arbiter.start("test")
        dialogs.on("NewProjectDialog", empty_stage())
        answer(Button.Discard)
        show.actionNewProject.trigger()
        assert stop.called and not arbiter.running
    assert not arbiter.status()["universe_mapping"]


@pytest.mark.parametrize("cancel", ["dialog", "question"])
def test_cancel_keeps_the_project(show, dialogs, answer, cancel):
    config = show.config
    config.setlist.name = "Edited"
    dialogs.on("NewProjectDialog",
               (lambda dialog: 0) if cancel == "dialog" else empty_stage())
    answer(Button.Cancel)
    show.home_screen.template_btn.click()
    assert show.config is config
    assert len(answer.asked) == (cancel == "question")


def test_saving_asks_for_a_name(main_window, dialogs, message_boxes,
                                monkeypatch, tmp_path):
    dialogs.on("NewProjectDialog", empty_stage("9.5", "7"))
    main_window.home_screen.template_btn.click()
    main_window.config_tab.add_universe_btn.click()
    assert main_window.is_config_dirty()
    asked = []
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(
        lambda *a, **k: asked.append(a[1])
        or (str(tmp_path / "gig.lms"), "")))
    message_boxes.expect("Success")
    assert main_window.save_configuration()
    assert len(asked) == 1
    saved = Configuration.load(str(tmp_path / "gig.lms"))
    assert (saved.stage_width, saved.stage_height) == (9.5, 7.0)
    assert saved.universes[1].output["plugin"] == "ArtNet"


def test_the_size_is_for_the_empty_stage_only(qapp):
    from gui.dialogs.new_project_dialog import NewProjectDialog
    from utils.templates import list_templates
    dialog = NewProjectDialog(list_templates())
    try:
        assert dialog.list.item(0).text().startswith("Empty stage")
        assert dialog.template() is None
        assert dialog.width_field.isEnabled()
        assert not dialog.include_show.isEnabled()
        dialog.list.setCurrentRow(1)
        assert dialog.template().key == "club_band"
        assert not dialog.width_field.isEnabled()
        assert dialog.include_show.isEnabled()
    finally:
        dialog.deleteLater()


def test_a_starter_rig_is_still_copied_and_opened(
        main_window, dialogs, monkeypatch, tmp_path):
    def second(dialog):
        dialog.list.setCurrentRow(1)
        return 1
    dialogs.on("NewProjectDialog", second)
    target = tmp_path / "mine.lms"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(
        lambda *a, **k: (str(target), "")))
    started = []
    monkeypatch.setattr("gui.gui.QTimer.singleShot",
                        lambda ms, call: started.append(call))
    monkeypatch.setattr(main_window.progress_manager, "start_modal",
                        lambda *a, **k: None)
    main_window.actionNewProject.trigger()
    assert os.path.exists(target) and len(started) == 1
    assert main_window._pending_config_path == str(target)
