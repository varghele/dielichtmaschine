"""Undo and redo on the Shows tab through the real MainWindow: deleting
an effect with an empty undo stack, and commands whose lane was removed
and restored in between (code review 2026-12: #44, #45)."""
from __future__ import annotations

import sys

import pytest
from PyQt6.QtCore import QEvent
from PyQt6.QtWidgets import QApplication, QMessageBox

from tests.e2e.conftest import TAB_SHOWS, goto_tab
from tests.e2e.test_project_file_safety import project  # noqa: F401 (fixture)
from tests.e2e.test_shows_tab_sync import (  # noqa: F401
    add_block, lane, songs)


@pytest.fixture(autouse=True)
def slot_errors(monkeypatch):
    """Exceptions inside a QUndoCommand never reach the test: collect
    them (without a hook PyQt aborts the process)."""
    errors = []
    monkeypatch.setattr(sys, "excepthook",
                        lambda kind, value, tb: errors.append(value))
    yield errors
    assert errors == []


@pytest.fixture
def tab(songs):  # noqa: F811
    """The Shows tab with song A open: one lane, one effect, nothing to
    undo."""
    goto_tab(songs, TAB_SHOWS)
    assert songs.undo_stack.count() == 0
    return songs.shows_tab


def in_sync(window):
    """Lanes on screen, runtime lanes and config hold the same effects;
    returns the effect count per lane."""
    tab = window.shows_tab
    stored = window.config.songs["A"].timeline_data.lanes
    counts = []
    for widget, data in zip(tab.lane_widgets, stored, strict=True):
        shown = [id(w.block) for w in widget.light_block_widgets]
        assert sorted(shown) == sorted(map(id, widget.lane.light_blocks))
        assert data.name == widget.lane.name
        assert len(data.light_blocks) == len(shown)
        counts.append(len(shown))
    return counts


class TestDeleteEffect:
    def test_first_delete_from_the_context_menu_can_be_undone(
            self, songs, tab):  # noqa: F811
        lane = tab.lane_widgets[0]
        (widget,) = lane.light_block_widgets
        block = widget.block
        tab.selection_manager.select(widget)

        widget.remove_requested.emit(widget)     # Delete Entire Effect
        assert in_sync(songs) == [0]
        assert not tab.selection_manager.has_selection()

        songs.undo_action.trigger()
        assert in_sync(songs) == [1]
        assert lane.lane.light_blocks[0] is block


class TestLaneRebuiltInBetween:
    def test_add_lane_and_effect_back_and_forth(self, songs, tab):  # noqa: F811
        tab.add_lane_btn.click()
        lane = tab.lane_widgets[1]
        lane.timeline_widget.playhead_position = 0.0
        lane.add_block_button.click()
        assert in_sync(songs) == [1, 1]
        for expected in ([1, 0], [1]):
            songs.undo_action.trigger()
            assert in_sync(songs) == expected
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        for expected in ([1, 0], [1, 1]):
            songs.redo_action.trigger()
            assert in_sync(songs) == expected
        songs.undo_action.trigger()
        assert in_sync(songs) == [1, 0]

    def test_edits_before_a_removed_lane(self, songs, tab):  # noqa: F811
        add_block(songs)
        lane = tab.lane_widgets[0]
        first, second = (w for w in lane.light_block_widgets)
        start = first.block.start_time
        first.drag_start_time = start
        first.drag_start_duration = first.block.get_duration()
        first.dragging = True
        first.block.start_time += 1.0
        first.block.end_time += 1.0
        first._push_envelope_drag_undo()
        first.dragging = False
        lane.remove_light_block_widget(second)
        lane.remove_requested.emit(lane)
        assert in_sync(songs) == []
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

        songs.undo_action.trigger()                   # the lane
        assert in_sync(songs) == [1]
        songs.undo_action.trigger()                   # the deleted effect
        assert in_sync(songs) == [2]
        songs.undo_action.trigger()                   # the move
        (moved,) = [w for w in tab.lane_widgets[0].light_block_widgets
                    if w.block is first.block]
        assert moved.block.start_time == start
        assert moved.x() == tab.lane_widgets[0].timeline_widget.time_to_pixel(
            start)
        songs.undo_action.trigger()                   # the added effect
        assert in_sync(songs) == [1]
        assert songs.undo_stack.canUndo() is False

    @pytest.mark.parametrize("answer, expected", [
        ("Yes", [1, 2]), ("No", [1, 1, 2])], ids=["replace", "append"])
    def test_undo_after_autogen(self, songs, tab, monkeypatch,  # noqa: F811
                                answer, expected):
        from gui.dialogs.autogen_dialog import AutogenJob
        add_block(songs)
        monkeypatch.setattr(QMessageBox, "question", staticmethod(
            lambda *a, **k: getattr(QMessageBox.StandardButton, answer)))
        monkeypatch.setattr(QMessageBox, "information",
                            staticmethod(lambda *a, **k: None))
        tab._autogen_job = AutogenJob(songs.config, songs.config.songs["A"])
        tab._on_autogen_finished([lane("Gen 1"), lane("Gen 2", blocks=2)])
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

        # Replaced lanes take their history along; kept lanes keep it.
        assert songs.undo_action.isEnabled() is (answer == "No")
        songs.undo_action.trigger()
        assert in_sync(songs) == expected


def test_undoing_a_paste_removes_the_copy_not_its_equal(
        songs, tab):  # noqa: F811
    """A copy pasted onto its original has the same content."""
    from timeline_ui.effect_clipboard import copy_effect
    widget = tab.lane_widgets[0]
    original = widget.lane.light_blocks[0]
    copy_effect(original)
    widget.paste_effect_at_time(original.start_time)
    assert in_sync(songs) == [2]
    songs.undo_action.trigger()
    assert in_sync(songs) == [1]
    assert widget.lane.light_blocks[0] is original
