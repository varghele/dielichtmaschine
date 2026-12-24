"""Editing effects on the Shows tab with the mouse and the keyboard, in the
real MainWindow (code review 2026-12: #46, #47, #51 to #55)."""
from __future__ import annotations

from dataclasses import asdict, fields, replace

import pytest
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from config.models import (ColourBlock, DimmerBlock, FixtureGroup,
                           FixtureMode, MovementBlock, Riff, SpecialBlock)
from tests.e2e.conftest import TAB_SHOWS, goto_tab
from tests.e2e.edit_watch import every_edit_is_told  # noqa: F401 (fixture)
from tests.e2e.test_output_follows_rig import head, par
from tests.e2e.test_project_file_safety import project  # noqa: F401 (fixture)
from tests.e2e.test_shows_tab_sync import songs  # noqa: F401 (fixture)
from tests.e2e.test_timeline_undo_e2e import (  # noqa: F401 (fixtures)
    in_sync, slot_errors, tab)
from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK

pytestmark = pytest.mark.usefixtures("every_edit_is_told")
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
    with TIMELINE_EDIT_LOCK:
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
        with TIMELINE_EDIT_LOCK:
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
        with TIMELINE_EDIT_LOCK:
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


class TestColourDialog:
    """#53: OK in the colour dialog writes what the user changed there and
    nothing else, whatever the lane targets."""

    @pytest.fixture
    def wheels(self, rig):
        """The movers in the mode that has a colour wheel."""
        for mover in rig.config.groups["Movers"].fixtures:
            mover.current_mode = "14 Channel"
            mover.available_modes = [FixtureMode("14 Channel", 14)]
        return rig

    @pytest.fixture(params=[["Movers"], ["Movers:0"], ["Pars", "Movers:1"],
                            ["Pars:0"], []],
                    ids=["group", "one mover", "PARs and a mover",
                         "one PAR", "none"])
    def lane(self, wheels, request):
        lane = wheels.shows_tab.lane_widgets[0]
        lane.on_targets_changed(request.param)
        return lane

    @staticmethod
    def _edit(lane, dialogs, colour, change=lambda dialog: None):
        """Double-click ``colour``, ``change`` the dialog and press OK."""
        (effect,) = lane.light_block_widgets
        with TIMELINE_EDIT_LOCK:
            effect.block.modified = False
            effect.block.provenance = "morphed:e1"
            effect.block.end_time = 4.0
            effect.block.colour_blocks = [colour]
        effect.update_position()

        def ok(dialog):
            change(dialog)
            dialog.ok_button.click()
            return dialog.result()
        dialogs.on("ColourBlockDialog", ok)
        QTest.mouseDClick(effect, LEFT, PLAIN, at(effect, "colour", 1.0))
        assert dialogs.seen == ["ColourBlockDialog"]
        return effect.block

    @pytest.mark.parametrize("colour", [
        ColourBlock(0.0, 4.0, "Wheel", color_wheel_position=77),
        ColourBlock(0.0, 4.0, "RGB", red=127.5, green=10.0),
        ColourBlock(0.0, 4.0, "HSV", hue=200.0),
        ColourBlock(0.0, 4.0, "RGB", red=9.0, palette_role="primary"),
    ], ids=["unknown slot", "fraction", "HSV", "role"])
    def test_untouched_ok_changes_nothing(
            self, wheels, lane, dialogs, colour):
        wheels.config.songs["A"].palette = {"primary": [240, 86, 46]}
        colour = replace(colour)
        before = colour.to_dict()
        block = self._edit(lane, dialogs, colour)
        assert colour.to_dict() == before
        assert (block.modified, block.provenance) == (False, "morphed:e1")

    @pytest.mark.parametrize("targets", [["Movers"], ["Movers:0"],
                                         ["Pars", "Movers:1"]])
    def test_the_wheel_is_offered(self, wheels, dialogs, targets):
        lane = wheels.shows_tab.lane_widgets[0]
        lane.on_targets_changed(targets)
        colour = ColourBlock(0.0, 4.0, "Wheel", color_wheel_position=77)
        slots = []

        def pick(dialog):
            assert dialog.has_rgb is ("Pars" in targets)
            dialog.wheel_combo.setCurrentIndex(2)
            slots.append(dialog.wheel_combo.currentData()[0])
        block = self._edit(lane, dialogs, colour, pick)
        assert colour.color_mode == "Wheel"
        assert colour.color_wheel_position == slots[0]
        assert (block.modified, block.provenance) == (True, "hand_edited")

    @pytest.mark.parametrize("mode", ["RGB", "Wheel"])
    def test_the_first_slot_can_be_picked(self, wheels, dialogs, mode):
        """It is not shown as if it were chosen already."""
        lane = wheels.shows_tab.lane_widgets[0]
        lane.on_targets_changed(["Movers:0"])
        colour = ColourBlock(0.0, 4.0, mode, red=255.0,
                             color_wheel_position=77)
        slots = []

        def pick(dialog):
            assert dialog.wheel_combo.currentIndex() != 0
            dialog.wheel_combo.setCurrentIndex(0)
            slots.append(dialog.wheel_combo.currentData()[0])
        self._edit(lane, dialogs, colour, pick)
        assert colour.color_mode == "Wheel"
        assert colour.color_wheel_position == slots[0]

    def test_a_colour_for_fixtures_without_a_wheel(self, wheels, dialogs):
        lane = wheels.shows_tab.lane_widgets[0]
        lane.on_targets_changed(["Pars:0"])
        colour = ColourBlock(0.0, 4.0, "Wheel", color_wheel_position=77)
        self._edit(lane, dialogs, colour,
                   lambda dialog: dialog.sliders["red"][1].setValue(255))
        assert (colour.color_mode, colour.red) == ("RGB", 255.0)


def filled(cls, **values):
    """A ``cls`` block in which no field has its default, new fields
    included."""
    for field in fields(cls):
        if field.name in values or field.name == "modified":
            continue
        default = field.default
        if isinstance(default, bool):
            values[field.name] = not default
        elif isinstance(default, (int, float)):
            values[field.name] = default + 1
        elif isinstance(default, str):
            values[field.name] = default + "x"
        else:
            pytest.fail(f"give {cls.__name__}.{field.name} a value here")
    return cls(**values)


class TestSaveAsRiff:
    """#54: an effect saved as a riff and dropped again is the same."""

    @pytest.fixture
    def library(self, songs, tmp_path):  # noqa: F811
        from riffs.riff_library import RiffLibrary
        folder = tmp_path / "riffs"
        folder.mkdir()
        songs.riff_library = RiffLibrary(str(folder))
        songs.riff_library.save_riff(Riff(name="other"), "custom")
        return songs.riff_library

    @staticmethod
    def _save(effect, dialogs, message_boxes):
        def save(dialog):
            dialog.name_edit.setText("saved")
            dialog.save_button.click()
            return dialog.result()
        dialogs.on("SaveRiffDialog", save)
        message_boxes.expect("Success")
        effect.save_as_riff()

    def test_every_field_comes_back(self, songs, tab, effect, library,  # noqa: F811
                                    dialogs, message_boxes):
        time = dict(start_time=3.0, end_time=5.0)
        with TIMELINE_EDIT_LOCK:
            effect.block.dimmer_blocks = [filled(DimmerBlock, **time)]
            effect.block.colour_blocks = [filled(
                ColourBlock, **time, second_color=[1.0, 2.0, 3.0])]
            effect.block.movement_blocks = [filled(
                MovementBlock, **time, target_spot_name="Mark 1",
                target_plane_name="Wall", target_point=[1.0, 2.0, 3.0])]
            effect.block.special_blocks = [filled(SpecialBlock, **time)]
        self._save(effect, dialogs, message_boxes)
        library.refresh()                               # read from the file

        lane = tab.lane_widgets[0]
        lane.timeline_widget.riff_dropped.emit("custom/saved", 8.0)
        copy = lane.light_block_widgets[-1].block
        assert copy is not effect.block
        for sublane in SUBLANES:
            (old,) = getattr(effect.block, f"{sublane}_blocks")
            (new,) = getattr(copy, f"{sublane}_blocks")
            assert asdict(new) == {
                **asdict(old), "start_time": 9.0, "end_time": 11.0}
        assert copy.movement_blocks[0].target_point is not \
            effect.block.movement_blocks[0].target_point

    def test_the_first_riff_of_an_empty_library(
            self, songs, tab, effect, tmp_path, dialogs,  # noqa: F811
            message_boxes):
        from riffs.riff_library import RiffLibrary
        songs.riff_library = RiffLibrary(str(tmp_path / "none"))
        self._save(effect, dialogs, message_boxes)
        assert [riff.name for riff in songs.riff_library.get_all_riffs()] \
            == ["saved"]

    def test_defaults_are_not_written(self, effect, library, dialogs,
                                      message_boxes):
        """Files of riffs without the new settings stay as they were."""
        self._save(effect, dialogs, message_boxes)
        riff = library.get_riff("custom/saved").to_dict()
        assert not {"direction", "chase_scope", "phase_offset_per_fixture",
                    "build_fraction"} & set(riff["dimmer_blocks"][0])
        assert "palette_role" not in riff["colour_blocks"][0]
        assert not [key for key in riff["movement_blocks"][0]
                    if key.startswith("target_")]


class TestUntouchedFieldsOfTheBlockDialogs:
    """#53 to #55: OK in the dimmer, movement and special dialogs writes
    what the user changed there and nothing else."""

    BLOCKS = {
        "fractions": DimmerBlock(3.0, 5.0, 187.4, strobe_speed=2.345,
                                 iris=99.5),
        "speed not in the list": DimmerBlock(3.0, 5.0, effect_speed="3"),
        "waterfall up": DimmerBlock(3.0, 5.0, effect_type="waterfall",
                                    direction="up"),
        "fade out": DimmerBlock(3.0, 5.0, effect_type="fade",
                                direction="out"),
        "fade of the generator": DimmerBlock(3.0, 5.0, effect_type="fade",
                                             direction="down"),
        "movement": MovementBlock(
            3.0, 5.0, pan=100.123, tilt=20.55, speed=200.0,
            effect_type="circle", pan_amplitude=33.333,
            phase_offset_degrees=22.25),
        "movement defaults": MovementBlock(3.0, 5.0),
        "unknown mark": MovementBlock(
            3.0, 5.0, target_spot_name="Gone", target_point=[1.0, 2.0, 3.0]),
        "unknown plane": MovementBlock(3.0, 5.0, target_plane_name="Gone"),
        "special": SpecialBlock(3.0, 5.0, focus=12.5, zoom=99.9,
                                gobo_index=99, gobo_rotation=1.234),
    }

    @staticmethod
    def _edit(effect, dialogs, block, change=lambda dialog: None):
        name = type(block).__name__
        sublane = name.removesuffix("Block").lower()
        setattr(effect.block, f"{sublane}_blocks", [block])
        with TIMELINE_EDIT_LOCK:
            effect.block.modified = False
            effect.block.provenance = "morphed:e1"

        def ok(dialog):
            change(dialog)
            dialog.ok_button.click()
            return dialog.result()
        dialogs.on(f"{name}Dialog", ok)
        effect.open_sublane_dialog(sublane, block)

    @pytest.mark.parametrize("case", BLOCKS)
    def test_untouched_ok_changes_nothing(self, effect, dialogs, case):
        block = replace(self.BLOCKS[case])
        self._edit(effect, dialogs, block)
        assert block == self.BLOCKS[case]
        assert (effect.block.modified, effect.block.provenance) == (
            False, "morphed:e1")

    def test_one_change_leaves_the_rest(self, effect, dialogs):
        block = replace(self.BLOCKS["waterfall up"], intensity=187.4)
        self._edit(effect, dialogs, block,
                   lambda dialog: dialog.effect_speed_combo.setCurrentText(
                       "4"))
        assert block == replace(self.BLOCKS["waterfall up"],
                                intensity=187.4, effect_speed="4")
        assert effect.block.modified

    def test_another_effect_brings_its_direction(self, effect, dialogs):
        block = replace(self.BLOCKS["waterfall up"])
        self._edit(effect, dialogs, block,
                   lambda dialog: dialog.effect_type_combo.setCurrentText(
                       "fade"))
        assert (block.effect_type, block.direction) == ("fade", "in")

    def test_an_unknown_mark_is_shown_and_can_be_cleared(
            self, effect, dialogs):
        block = replace(self.BLOCKS["unknown mark"])

        def manual(dialog):
            assert dialog.target_combo.currentText() == "Gone"
            dialog.target_combo.setCurrentIndex(0)
        self._edit(effect, dialogs, block, manual)
        assert (block.target_spot_name, block.target_point) == (None, None)

    def test_the_stored_movement_speed_is_shown(self, effect, dialogs):
        def shown(dialog):
            assert dialog.speed_spinbox.value() == 200
        self._edit(effect, dialogs, replace(self.BLOCKS["movement"]), shown)


class TestFractionsInTheBlockDialogs:
    """#55: a value between two steps of the slider can be typed and is
    kept."""

    DIALOGS = {"dimmer": "DimmerBlockDialog",
               "movement": "MovementBlockDialog",
               "special": "SpecialBlockDialog"}

    # sublane, block field, widget name, typed value, step of the slider
    # beside it, slider position to drag to, value there; what to switch on
    FIELDS = [
        ("movement", "phase_offset_degrees", "phase", 22.5, 22, 90, 90.0,
         "phase_enabled_checkbox"),
        ("movement", "pan", "pan", 100.5, 100, 90, 90.0, None),
        ("movement", "tilt", "tilt", 100.5, 100, 90, 90.0, None),
        ("movement", "pan_amplitude", "pan_amplitude", 2.3, 23, 90, 9.0,
         None),
        ("movement", "tilt_amplitude", "tilt_amplitude", 2.3, 23, 90, 9.0,
         None),
        ("dimmer", "strobe_speed", "strobe", 2.25, 22, 90, 9.0,
         "strobe_enabled"),
        ("special", "gobo_rotation", "gobo_rotation", -22.5, -22, 90, 90.0,
         None),
        ("special", "prism_rotation", "prism_rotation", 22.5, 22, 90, 90.0,
         "prism_enabled"),
    ]

    @pytest.fixture(params=FIELDS, ids=lambda field: field[1])
    def field(self, request):
        return request.param

    def _edit(self, effect, dialogs, sublane, change):
        def ok(dialog):
            change(dialog)
            dialog.ok_button.click()
            return dialog.result()
        dialogs.on(self.DIALOGS[sublane], ok)
        effect.open_sublane_dialog(sublane, sub_block(effect, sublane))

    def test_typed_reopened_and_dragged(self, effect, dialogs, field):
        sublane, attribute, name, typed, step, position, dragged, switch = \
            field

        def stored():
            return getattr(sub_block(effect, sublane), attribute)

        def type_it(dialog):
            if switch:
                getattr(dialog, switch).setChecked(True)
            spinbox = getattr(dialog, f"{name}_spinbox")
            spinbox.setValue(typed)
            assert spinbox.value() == typed
            assert getattr(dialog, f"{name}_slider").value() == step
        self._edit(effect, dialogs, sublane, type_it)
        assert stored() == typed

        self._edit(effect, dialogs, sublane, lambda dialog: None)
        assert stored() == typed

        self._edit(effect, dialogs, sublane, lambda dialog: getattr(
            dialog, f"{name}_slider").setValue(position))
        assert stored() == dragged

    @pytest.mark.parametrize("sublane, switch, name, value", [
        ("dimmer", "strobe_enabled", "strobe", 0.05),
        ("special", "prism_enabled", "prism_rotation", 0.5)])
    def test_switching_off_clears_a_value_below_one_step(
            self, effect, dialogs, sublane, switch, name, value):
        def change(dialog):
            getattr(dialog, switch).setChecked(True)
            getattr(dialog, f"{name}_spinbox").setValue(value)
            getattr(dialog, switch).setChecked(False)
            assert getattr(dialog, f"{name}_spinbox").value() == 0
        self._edit(effect, dialogs, sublane, change)

    def test_the_preview_shows_the_typed_position(self, effect, dialogs):
        def change(dialog):
            dialog.pan_spinbox.setValue(100.0)
            dialog.pan_spinbox.setValue(100.5)
            dialog.pan_amplitude_spinbox.setValue(20.5)
            preview = dialog.pan_tilt_widget
            assert (preview._pan, preview._pan_amplitude) == (100.5, 20.5)
        self._edit(effect, dialogs, "movement", change)
