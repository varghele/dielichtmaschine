"""Undo and redo on the Shows tab through the real MainWindow: deleting
an effect with an empty undo stack, and commands whose lane was removed
and restored in between (code review 2026-12: #44, #45); a
locked song and the place of a restored lane."""
from __future__ import annotations

import sys

import pytest
from PyQt6.QtCore import QEvent
from PyQt6.QtWidgets import QApplication, QMessageBox

from tests.e2e.conftest import TAB_SHOWS, TAB_STAGE, TAB_STRUCTURE, goto_tab
from tests.e2e.edit_watch import every_edit_is_told  # noqa: F401 (fixture)
from tests.e2e.test_project_file_safety import project  # noqa: F401 (fixture)
from tests.e2e.test_shows_tab_sync import (  # noqa: F401
    add_block, lane, lanes, songs)

pytestmark = pytest.mark.usefixtures("every_edit_is_told")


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


class TestLockedSong:
    """Undo and redo leave a locked song alone and keep the history."""

    @staticmethod
    def _press(window, name):
        """The key itself, wherever its shortcut lives."""
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        window.show()
        window.activateWindow()
        QApplication.processEvents()
        modifiers = Qt.KeyboardModifier.ControlModifier
        action = getattr(window, f"{name}_action")
        if "Shift" in action.shortcut().toString():
            modifiers |= Qt.KeyboardModifier.ShiftModifier
        key = Qt.Key.Key_Y if action.shortcut().toString().endswith("Y") \
            else Qt.Key.Key_Z
        QTest.keyClick(window, key, modifiers)
        # Qt remembers the modifiers of the last event: a Ctrl left held
        # makes selectRow() of a later test toggle the row off.
        QTest.keyClick(window, Qt.Key.Key_F35)
        QApplication.processEvents()
        assert QApplication.keyboardModifiers() == \
            Qt.KeyboardModifier.NoModifier

    @pytest.mark.parametrize("how", ["menu", "key"])
    @pytest.mark.parametrize("lock_on", ["shows", "structure"])
    def test_undo_and_redo_wait_for_the_unlock(
            self, songs, tab, how, lock_on):  # noqa: F811
        def step(name):
            if how == "menu":
                getattr(songs, f"{name}_action").trigger()
            else:
                self._press(songs, name)

        def lock_chip():
            if lock_on == "shows":
                tab.lock_chip.click()
                return
            goto_tab(songs, TAB_STRUCTURE)
            songs.structure_tab._load_show("A")
            songs.structure_tab.lock_song_btn.click()

        def lanes():
            """On screen and in the song."""
            return (len(tab.lane_widgets), len(
                songs.config.songs["A"].timeline_data.lanes))

        tab.add_lane_btn.click()
        tab.add_lane_btn.click()
        step("undo")
        assert lanes() == (2, 2)
        lock_chip()
        assert songs.config.songs["A"].locked
        for name in ("undo", "redo"):
            songs.statusBar().clearMessage()
            step(name)
            assert lanes() == (2, 2)
            # Away from the timeline that comes first: no undo there.
            assert {"shows": "locked", "structure": "Timeline tab"}[
                lock_on] in songs.statusBar().currentMessage()
            note = getattr(tab, "_locked_note", None)
            if lock_on == "shows":
                assert not note.isHidden()
                note.done()
        lock_chip()
        assert not songs.config.songs["A"].locked
        if lock_on == "structure":
            return      # the way back loads the song again, without history
        step("redo")
        assert lanes() == (3, 3)
        step("undo")
        step("undo")
        assert lanes() == (1, 1)

    def test_the_history_ends_with_its_song(self, songs, tab):  # noqa: F811
        """So the lock of the open song is the only one that counts."""
        tab.add_lane_btn.click()
        songs.config.songs["A"].locked = True
        tab._load_show("B")
        assert songs.undo_stack.count() == 0
        assert len(songs.config.songs["A"].timeline_data.lanes) == 2


class TestOnlyOnTheTimeline:
    """Finding 11 of docs/stage-setup-plan.md: Ctrl+Z on another tab took
    back a timeline edit that nobody saw. Now it says that it did nothing.
    (The Stage and Fixtures tabs have a list of their own:
    test_stage_undo.py.)"""

    @pytest.mark.parametrize("how", ["menu", "key"])
    @pytest.mark.parametrize("place", ["structure", "home"])
    def test_undo_and_redo_elsewhere(self, songs, tab, how,  # noqa: F811
                                     place):
        def step(name):
            songs.statusBar().clearMessage()
            if how == "menu":
                getattr(songs, f"{name}_action").trigger()
            else:
                TestLockedSong._press(songs, name)
            return songs.statusBar().currentMessage()

        tab.add_lane_btn.click()
        tab.add_lane_btn.click()
        assert step("undo") == ""
        count, index = len(tab.lane_widgets), songs.undo_stack.index()
        if place == "structure":
            goto_tab(songs, TAB_STRUCTURE)
        else:
            songs.show_home()
        for name in ("undo", "redo"):
            action = getattr(songs, f"{name}_action")
            assert action.text() == name.capitalize()   # names no step
            assert "Timeline tab" in step(name)
            assert songs.undo_stack.index() == index
            assert len(tab.lane_widgets) == count

        songs.show_pages()
        goto_tab(songs, TAB_SHOWS)
        assert songs.undo_action.text() == "Undo Add Lane"
        assert step("undo") == ""
        assert len(tab.lane_widgets) == count - 1

    def test_the_key_answers_with_an_empty_history(
            self, songs, tab):  # noqa: F811
        assert not songs.undo_action.isEnabled()
        goto_tab(songs, TAB_STRUCTURE)
        TestLockedSong._press(songs, "undo")
        assert "Timeline tab" in songs.statusBar().currentMessage()
        goto_tab(songs, TAB_SHOWS)
        assert not songs.undo_action.isEnabled()


class TestLaneOrder:
    """A lane that comes back takes its old row: the lower of two lanes
    wins on a channel they share."""

    @pytest.fixture
    def tab(self, songs):  # noqa: F811
        songs.config.songs["A"].timeline_data.lanes = [
            lane(name, blocks) for name, blocks in
            (("Top", 1), ("Middle", 2), ("Bottom", 1))]
        songs.shows_tab._load_show("A")
        goto_tab(songs, TAB_SHOWS)
        return songs.shows_tab

    @staticmethod
    def order(window):
        """The lane order, the same on screen, at runtime and saved."""
        tab = window.shows_tab
        QApplication.processEvents()
        names = [w.lane.name for w in tab.lane_widgets]
        grid = tab.timeline_grid
        assert grid.light_lanes() == tab.lane_widgets
        for column, piece in ((grid._headers_layout, "header"),
                              (grid._stripes_layout, "stripe")):
            rows = [row[piece] for row in grid._lane_rows]
            shown = [column.itemAt(i).widget()
                     for i in range(column.count())]
            assert [w for w in shown if w in rows] == rows
            assert shown.index(rows[0]) == len(shown) - 1 - len(rows)
        assert lanes(window.config, "A") == names
        return names

    @pytest.mark.parametrize("row", [0, 1, 2])
    def test_a_removed_lane_returns_to_its_row(
            self, songs, tab, row):  # noqa: F811
        names = ["Top", "Middle", "Bottom"]
        left = names[:row] + names[row + 1:]
        tab.lane_widgets[row].remove_button.click()
        for _ in range(3):
            assert self.order(songs) == left
            songs.undo_action.trigger()
            assert self.order(songs) == names
            songs.redo_action.trigger()
        songs.undo_action.trigger()
        assert in_sync(songs) == [1, 2, 1]

    def test_all_lanes_and_an_added_one(self, songs, tab):  # noqa: F811
        tab.add_lane_btn.click()
        full = self.order(songs)
        for row in (1, 0, 1, 0):
            tab.lane_widgets[row].remove_button.click()
        assert not tab.lane_widgets
        for _ in range(4):
            songs.undo_action.trigger()
        assert self.order(songs) == full
        songs.undo_action.trigger()             # the added lane
        assert self.order(songs) == full[:3]
        for _ in range(3):
            songs.redo_action.trigger()
        assert self.order(songs) == [full[2], full[3]]
