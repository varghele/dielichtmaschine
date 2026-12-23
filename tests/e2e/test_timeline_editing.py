"""Editing effects on the Shows tab with the mouse and the keyboard, in the
real MainWindow (code review 2026-12: #46, #47, #51, #52, #53)."""
from __future__ import annotations

import pytest
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from config.models import (ColourBlock, DimmerBlock, FixtureGroup,
                           MovementBlock, SpecialBlock)
from tests.e2e.conftest import TAB_SHOWS, goto_tab
from tests.e2e.test_output_follows_rig import head, par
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
    # Qt keeps the modifiers of the last input event, for later tests too.
    QTest.keyRelease(widget, Qt.Key.Key_Shift, PLAIN)
    assert QApplication.keyboardModifiers() == PLAIN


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


@pytest.fixture
def rig(songs):  # noqa: F811
    """Two PARs (dimmer, colour), two movers with more sublanes."""
    config = songs.config
    config.fixtures = [par("P1", 1), par("P2", 11),
                       head("M1", 21, group="Movers"),
                       head("M2", 41, group="Movers")]
    config.groups = {
        "Pars": FixtureGroup("Pars", config.fixtures[:2]),
        "Movers": FixtureGroup("Movers", config.fixtures[2:])}
    songs._rebind_tabs_to_config()
    goto_tab(songs, TAB_SHOWS)
    return songs


def assert_rows_aligned(tab):  # noqa: F811
    """Header and canvas of every lane share place and height, and the
    effects cover all sublane bands."""
    QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest)
    for lane in tab.lane_widgets:
        header, canvas = lane.controls_widget, lane.timeline_widget
        assert header.height() == canvas.height()
        assert header.mapTo(tab, QPoint(0, 0)).y() == \
            canvas.mapTo(tab, QPoint(0, 0)).y()
        for block in lane.light_block_widgets:
            assert block.height() == lane.num_sublanes * lane.sublane_height


class TestLaneTargets:
    """#47: the lane's row, its header and its effects follow the number
    of sublanes the new targets have."""

    @pytest.fixture
    def two_lanes(self, rig, tab):  # noqa: F811
        rig.show()
        tab.lane_widgets[0].on_targets_changed(["Pars"])
        tab.add_lane_btn.click()
        tab.lane_widgets[1].on_targets_changed(["Pars"])
        assert_rows_aligned(tab)
        yield tab
        rig.hide()

    def test_more_and_fewer_sublanes(self, two_lanes):
        lane = two_lanes.lane_widgets[0]
        few = lane.num_sublanes
        lane.on_targets_changed(["Movers"])
        assert lane.num_sublanes > few
        assert_rows_aligned(two_lanes)
        lane.on_targets_changed(["Pars"])
        assert lane.num_sublanes == few
        assert_rows_aligned(two_lanes)

    def test_movement_row_of_an_old_effect_can_be_used(self, two_lanes):
        lane = two_lanes.lane_widgets[0]
        (effect,) = lane.light_block_widgets
        lane.on_targets_changed(["Movers"])
        effect.block.end_time = 6.0
        effect.update_position()
        point = at(effect, "movement", 1.0)
        assert effect.rect().contains(point)
        drag(effect, point, 60)
        assert len(effect.block.movement_blocks) == 1

    def test_fixtures_added_to_the_targeted_group(self, rig, two_lanes):
        lane = two_lanes.lane_widgets[0]
        few = lane.num_sublanes
        mover = rig.config.fixtures[2]
        mover.groups.append("Pars")
        rig.config.groups["Pars"].fixtures.append(mover)
        two_lanes.update_fixture_groups_only()
        assert lane.num_sublanes > few
        assert_rows_aligned(two_lanes)

    def test_zoom_keeps_the_heights(self, two_lanes):
        two_lanes.zoom_slider.setValue(150)
        assert_rows_aligned(two_lanes)


@pytest.fixture
def clipboard():
    from timeline_ui import effect_clipboard
    effect_clipboard.clear_clipboard()
    yield effect_clipboard
    effect_clipboard.clear_clipboard()


@pytest.mark.usefixtures("clipboard")
class TestShiftDragCopy:
    """#51: Shift+drag copies an effect, Shift+click does nothing."""

    @pytest.mark.parametrize("snap", [True, False])
    @pytest.mark.parametrize("dx", [0, 1, -2])
    def test_click_changes_nothing(
            self, songs, tab, effect, clipboard, snap, dx):  # noqa: F811
        """Also off the beat with an unsteady hand, where SNAP alone would
        move the effect."""
        if not snap:
            tab.snap_chip.click()
        for part in (effect.block, sub_block(effect, "dimmer")):
            part.start_time += 0.2
            part.end_time += 0.2
        effect.update_position()
        before = effect.block.to_dict()
        drag(effect, QPoint(effect.width() // 2, 4), dx, SHIFT)
        assert in_sync(songs) == [1]
        assert effect.block.to_dict() == before
        assert songs.undo_stack.count() == 0
        assert not clipboard.has_clipboard_data()

    def test_drag_copies_and_can_be_undone(
            self, songs, tab, effect):  # noqa: F811
        before = effect.block.to_dict()
        drag(effect, QPoint(effect.width() // 2, 4), 120, SHIFT)
        assert in_sync(songs) == [2]
        original, copy = tab.lane_widgets[0].lane.light_blocks
        assert original.to_dict() == before
        assert copy.start_time == pytest.approx(4.0)
        assert copy.colour_blocks[0].start_time == pytest.approx(5.0)
        songs.undo_action.trigger()
        assert in_sync(songs) == [1]
        songs.redo_action.trigger()
        assert in_sync(songs) == [2]


@pytest.mark.usefixtures("clipboard")
class TestPasteLane:
    """#52: a copied effect goes back to its lane, whatever the lanes are
    called."""

    @pytest.fixture
    def namesakes(self, songs, tab):  # noqa: F811
        """Three lanes, the last two called "Twin", one effect on each."""
        for _ in range(2):
            tab.add_lane_btn.click()
        for lane in tab.lane_widgets[1:]:
            lane.name_edit.setText("Twin")
            lane.timeline_widget.playhead_position = 0.0
            lane.add_block_button.click()
        assert in_sync(songs) == [1, 1, 1]
        tab._on_playhead_moved(8.0)
        return tab

    def test_effects_of_all_lanes(self, songs, namesakes):  # noqa: F811
        namesakes._select_all_blocks()
        namesakes._copy_selected_blocks()                    # Ctrl+C
        namesakes._paste_at_playhead()                       # Ctrl+V
        assert in_sync(songs) == [2, 2, 2]
        songs.undo_action.trigger()
        assert in_sync(songs) == [1, 1, 1]
        songs.redo_action.trigger()
        assert in_sync(songs) == [2, 2, 2]

    @pytest.mark.parametrize("index", [0, 1, 2])
    @pytest.mark.parametrize("menu", [True, False],
                             ids=["Copy Effect", "Ctrl+C"])
    def test_one_effect(
            self, songs, namesakes, index, menu):  # noqa: F811
        (effect,) = namesakes.lane_widgets[index].light_block_widgets
        if menu:
            effect.copy_effect()
        else:
            namesakes.selection_manager.select(effect)
            namesakes._copy_selected_blocks()
        namesakes._paste_at_playhead()
        expected = [1, 1, 1]
        expected[index] = 2
        assert in_sync(songs) == expected
        songs.undo_action.trigger()
        assert in_sync(songs) == [1, 1, 1]

    @pytest.mark.parametrize("menu", [True, False],
                             ids=["Copy Effect", "Ctrl+C"])
    def test_paste_in_the_menu_of_another_lane(
            self, songs, namesakes, menu):  # noqa: F811
        (effect,) = namesakes.lane_widgets[1].light_block_widgets
        if menu:
            effect.copy_effect()
        else:
            namesakes.selection_manager.select(effect)
            namesakes._copy_selected_blocks()
        namesakes.lane_widgets[2].timeline_widget.paste_requested.emit(8.0)
        assert in_sync(songs) == [1, 1, 2]

    def test_after_the_song_was_opened_again(
            self, songs, namesakes):  # noqa: F811
        """The lanes are new objects then: name and place count."""
        namesakes._select_all_blocks()
        namesakes._copy_selected_blocks()
        for name in ("B", "A"):
            namesakes.show_combo.setCurrentIndex(
                namesakes.show_combo.findData(name))
        namesakes._paste_at_playhead()
        assert in_sync(songs) == [2, 2, 2]

    def test_locked_song_takes_no_paste(
            self, songs, namesakes):  # noqa: F811
        namesakes.lane_widgets[2].light_block_widgets[0].copy_effect()
        namesakes.lock_chip.click()
        namesakes._paste_at_playhead()
        assert in_sync(songs) == [1, 1, 1]

    def test_new_lanes_get_a_free_name(self, songs, tab):  # noqa: F811
        tab.add_lane_btn.click()
        tab.add_lane_btn.click()
        first, second, third = tab.lane_widgets
        assert (second.lane.name, third.lane.name) == ("Lane 2", "Lane 3")
        second.remove_requested.emit(second)
        tab.add_lane_btn.click()
        assert [w.lane.name for w in tab.lane_widgets] == [
            "A lane", "Lane 3", "Lane 4"]
