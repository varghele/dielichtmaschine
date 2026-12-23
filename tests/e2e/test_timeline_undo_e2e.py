"""Undo and redo on the Shows tab through the real MainWindow: deleting
an effect with an empty undo stack, and commands whose lane was removed
and restored in between (code review 2026-12: #44, #45)."""
from __future__ import annotations

import sys

import pytest

from tests.e2e.conftest import TAB_SHOWS, goto_tab
from tests.e2e.test_project_file_safety import project  # noqa: F401 (fixture)
from tests.e2e.test_shows_tab_sync import add_block, songs  # noqa: F401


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
