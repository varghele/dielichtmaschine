"""Editing effects on the Shows tab with the mouse and the keyboard, in the
real MainWindow (code review 2026-12: #46, #47, #51, #52, #53)."""
from __future__ import annotations

import pytest
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from config.models import (ColourBlock, DimmerBlock, LightBlock,
                           MovementBlock, SpecialBlock)
from tests.e2e.conftest import TAB_SHOWS, goto_tab
from tests.e2e.test_project_file_safety import project  # noqa: F401 (fixture)
from tests.e2e.test_shows_tab_sync import songs  # noqa: F401 (fixture)
from tests.e2e.test_timeline_undo_e2e import (  # noqa: F401 (fixtures)
    in_sync, slot_errors, tab)

LEFT = Qt.MouseButton.LeftButton
SHIFT = Qt.KeyboardModifier.ShiftModifier
PLAIN = Qt.KeyboardModifier.NoModifier

SUBLANES = ("dimmer", "colour", "movement", "special")


def drag(widget, start, dx, modifiers=PLAIN):
    """Press at ``start``, move by ``dx`` pixels, release. Global
    positions stay honest although the widget moves along."""
    origin = widget.mapToGlobal(start)
    QTest.mousePress(widget, LEFT, modifiers, start)
    for step in (dx // 2, dx):
        at = QPointF(origin + QPoint(step, 0))
        QApplication.sendEvent(widget, QMouseEvent(
            QEvent.Type.MouseMove, QPointF(widget.mapFromGlobal(at)), at,
            Qt.MouseButton.NoButton, LEFT, modifiers))
    end = widget.mapFromGlobal(origin + QPoint(dx, 0))
    QTest.mouseRelease(widget, LEFT, modifiers, end)


@pytest.fixture
def effect(songs, tab):  # noqa: F811
    """The effect of song A's lane from 2 to 6 s with a sub-block from 3
    to 5 s on every sublane."""
    (widget,) = tab.lane_widgets[0].light_block_widgets
    block = widget.block
    block.start_time, block.end_time = 2.0, 6.0
    block.dimmer_blocks = [DimmerBlock(3.0, 5.0)]
    block.colour_blocks = [ColourBlock(3.0, 5.0)]
    block.movement_blocks = [MovementBlock(3.0, 5.0)]
    block.special_blocks = [SpecialBlock(3.0, 5.0)]
    widget.update_position()
    return widget


def sub_block(effect, sublane):
    return getattr(effect.block, f"{sublane}_blocks")[0]


def at(effect, sublane, time):
    """The point of ``time`` near the bottom of a sublane's band."""
    y, height = effect.sublane_band_rect(sublane)
    timeline = effect.timeline_widget
    x = timeline.time_to_pixel(time - effect.block.start_time)
    return QPoint(round(x), round(y + height - 4))


class TestSnapChip:
    """#46: with SNAP off a drag ends where the mouse is, with SNAP on on
    the beat (0.5 s apart here)."""

    DX = 20        # pixels; 1/3 s, a beat is half a second

    @pytest.fixture(params=[False, True], ids=["snap off", "snap on"])
    def moved(self, request, tab):  # noqa: F811
        """Seconds a drag by DX moves things to, from a time on the beat."""
        if not request.param:
            tab.snap_chip.click()
        assert tab.snap_chip.isChecked() is request.param
        timeline = tab.lane_widgets[0].timeline_widget
        delta = self.DX / timeline.pixels_per_second
        beat = timeline.find_nearest_beat_time(delta)
        assert beat > delta + 0.01
        return beat if request.param else delta

    def test_move_effect_and_undo(self, songs, effect, moved):  # noqa: F811
        drag(effect, QPoint(effect.width() // 2, 4), self.DX)
        assert effect.block.start_time == pytest.approx(2.0 + moved)
        assert sub_block(effect, "colour").start_time == \
            pytest.approx(3.0 + moved)
        songs.undo_action.trigger()
        assert effect.block.start_time == pytest.approx(2.0)
        songs.redo_action.trigger()
        assert effect.block.start_time == pytest.approx(2.0 + moved)

    def test_trim_effect(self, effect, moved):
        effect.block.end_time = 5.0
        effect.update_position()
        drag(effect, QPoint(effect.width() - 2, 4), -self.DX)
        assert effect.block.end_time == pytest.approx(5.0 - moved)

    @pytest.mark.parametrize("sublane", SUBLANES)
    def test_move_sub_block(self, effect, moved, sublane):
        drag(effect, at(effect, sublane, 4.0), self.DX)
        assert sub_block(effect, sublane).start_time == \
            pytest.approx(3.0 + moved)

    @pytest.mark.parametrize("sublane", SUBLANES)
    @pytest.mark.parametrize("edge", ["start_time", "end_time"])
    def test_resize_sub_block(self, effect, moved, sublane, edge):
        old = getattr(sub_block(effect, sublane), edge)
        drag(effect, at(effect, sublane, old), self.DX)
        assert getattr(sub_block(effect, sublane), edge) == \
            pytest.approx(old + moved)

    @pytest.mark.parametrize("sublane", SUBLANES)
    def test_draw_sub_block(self, effect, moved, sublane):
        getattr(effect.block, f"{sublane}_blocks").clear()
        dx = self.DX + round(effect.timeline_widget.time_to_pixel(1.0))
        drag(effect, at(effect, sublane, 3.0), dx)
        assert sub_block(effect, sublane).end_time == \
            pytest.approx(4.0 + moved, abs=0.02)

    def test_effect_added_with_snap_off(self, tab):  # noqa: F811
        """New widgets start with the chip's state, not with SNAP on."""
        tab.snap_chip.click()
        lane = tab.lane_widgets[0]
        lane.timeline_widget.playhead_position = 8.0
        lane.add_block_button.click()
        assert [w.snap_to_grid for w in lane.light_block_widgets] == [
            False, False]
