"""Selected lamps on the plan of the Stage tab without dragging them: arrow
keys, typed X and Y, align, spread, copies at a distance (finding 16 of
docs/stage-setup-plan.md; gui/stage_arrange.py). Undo of all of it is in
tests/e2e/test_stage_undo.py."""

import pytest
from PyQt6.QtCore import QEvent, QLocale, QPoint, QPointF, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QDialogButtonBox

from config.models import Configuration, StageElement, StageLayer
from gui import stage_arrange
from gui.dialogs.duplicate_dialog import DuplicateDialog
from gui.widgets.place_field import PlaceField
from tests.unit.test_stage_group_drag import hold, select
from tests.unit.test_stage_mouse import (     # noqa: F401 (fixtures)
    LEFT, Plan, _lamp, menus, plan, right_click)

SHIFT, CONTROL = (Qt.KeyboardModifier.ShiftModifier,
                  Qt.KeyboardModifier.ControlModifier)
LEFT_KEY, RIGHT_KEY, UP, DOWN = (
    Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down)


def places(plan, *names):
    return [plan.place(name) for name in names or [
        f.name for f in plan.config.fixtures]]


def hung_on(plan):
    labels = {e.element_id: e.label for e in plan.config.stage_elements}
    return [labels.get(f.docked_to, "") for f in plan.config.fixtures]


def press(plan, *keys, modifiers=Qt.KeyboardModifier.NoModifier):
    for key in keys:
        QTest.keyClick(plan.view, key, modifiers)


def choose(plan, menus, name, entry):
    """Right-click a lamp and choose."""
    menus.pick = entry
    lamp = plan.lamp(name)
    right_click(plan, lamp.x, lamp.y)
    return menus[-1]


@pytest.fixture
def said(plan):
    seen = []
    plan.view.notice.connect(seen.append)
    return seen


class TestArrowKeys:
    @pytest.mark.parametrize("snap", [True, False])
    def test_one_grid_step_as_seen_on_the_plan(self, plan, snap):
        plan.view.set_snap_to_grid(snap)
        plan.lamp("PAR 2").x = -1.87        # off the grid, and stays so
        plan.view.update_from_config()
        select(plan, "PAR 1", "PAR 2")
        x, y = plan.view.fixtures["PAR 1"].x(), plan.view.fixtures["PAR 1"].y()
        press(plan, RIGHT_KEY, RIGHT_KEY, UP)
        item = plan.view.fixtures["PAR 1"]
        assert item.x() > x and item.y() < y        # right and up
        assert places(plan, "PAR 1", "PAR 2", "PAR 3") == [
            (-2.0, -1.5), (-0.87, -1.5), (-1.0, -2.0)]
        press(plan, LEFT_KEY, DOWN)
        assert plan.place("PAR 1") == (-2.5, -2.0)

    def test_the_grid_of_the_project(self, plan):
        plan.view.updateGrid(size_m=0.25)
        select(plan, "PAR 1")
        press(plan, RIGHT_KEY)
        assert plan.place("PAR 1") == (-2.75, -2.0)

    def test_shift_is_one_centimetre(self, plan):
        select(plan, "PAR 1")
        press(plan, UP, UP, RIGHT_KEY, modifiers=SHIFT)
        assert plan.place("PAR 1") == (-2.99, -1.98)

    def test_marks_elements_and_a_truss_with_its_lamps(self, plan):
        plan.truss()
        plan.drag((0.0, -2.0), (0.0, 1.0))
        plan.view.add_spot(2.0, 2.0)
        plan.view.add_stage_element_at("riser", -3.0, 0.0)
        select(plan, "Truss 1", "PAR 4", "Spot1", "riser")
        press(plan, UP)
        assert plan.place("PAR 4") == (0.0, 1.5)        # once, not twice
        assert [e.y for e in plan.config.stage_elements] \
            == pytest.approx([1.5, 0.5])
        assert plan.config.spots["Spot1"].y == pytest.approx(2.5)

    def test_a_lamp_passes_a_truss_and_does_not_hang(self, plan):
        plan.truss(y_m=-1.0)
        select(plan, "PAR 1")
        press(plan, UP, UP, UP)
        lamp = plan.lamp("PAR 1")
        assert plan.place("PAR 1") == (-3.0, -0.5)
        assert (lamp.docked_to, lamp.layer) == ("", "")

    @pytest.mark.parametrize("rotation, key, way", [
        (0, RIGHT_KEY, (0.5, 0)), (0, LEFT_KEY, (-0.5, 0)), (0, UP, (0, 0)),
        (0, DOWN, (0, 0)), (180, RIGHT_KEY, (0.5, 0)), (90, UP, (0, 0.5)),
        (90, DOWN, (0, -0.5)), (90, LEFT_KEY, (0, 0)),
        # From the back left to the front right.
        (45, RIGHT_KEY, (0.354, -0.354)), (45, UP, (-0.354, 0.354)),
        (45, LEFT_KEY, (-0.354, 0.354)), (45, DOWN, (0.354, -0.354)),
        (315, UP, (0.354, 0.354)), (315, RIGHT_KEY, (0.354, 0.354))])
    def test_a_hung_lamp_goes_along_its_truss(
            self, plan, said, rotation, key, way):
        truss = plan.truss(0.0, 1.0, 4.0, rotation)
        plan.drag((0.0, -2.0), (0.0, 1.0))
        press(plan, key)
        lamp = plan.lamp("PAR 4")
        assert (lamp.x, lamp.y - 1.0) == pytest.approx(way, abs=0.002)
        assert lamp.docked_to == truss.element_id
        assert bool(said) == (way == (0, 0))

    def test_several_stop_together_at_the_end(self, plan):
        plan.truss(length=4.2)
        select(plan, "PAR 3", "PAR 4", "PAR 5")
        plan.drag((0.0, -2.0), (0.0, 1.0))
        press(plan, *[RIGHT_KEY] * 5)
        assert places(plan, "PAR 3", "PAR 4", "PAR 5") == [
            (0.1, 1.0), (1.1, 1.0), (2.1, 1.0)]
        press(plan, *[LEFT_KEY] * 20)
        assert plan.place("PAR 3") == (-2.1, 1.0)
        assert hung_on(plan)[2:5] == ["Truss 1"] * 3

    def test_on_a_ring_as_long_as_it_stays_over_it(self, plan):
        plan.view.add_stage_element_at("truss-circle", 0.0, 1.0)
        plan.drag((0.0, -2.0), (0.0, 1.0))
        assert hung_on(plan)[3] == "Truss 1"
        press(plan, *[RIGHT_KEY] * 9)
        assert plan.place("PAR 4") == (1.5, 1.0)
        assert hung_on(plan)[3] == "Truss 1"

    def test_not_while_the_mouse_holds_something(self, plan):
        select(plan, "PAR 1", "PAR 2")
        start = plan.at(-3.0, -2.0)
        plan.press(start)
        press(plan, RIGHT_KEY)
        press(plan, Qt.Key.Key_A, modifiers=CONTROL)
        plan.release(start)
        assert plan.place("PAR 1") == (-3.0, -2.0)

    def test_without_a_selection_the_key_is_not_taken(self, plan):
        event = QKeyEvent(QEvent.Type.KeyPress, RIGHT_KEY,
                          Qt.KeyboardModifier.NoModifier)
        assert not plan.view._arrange_key(event)
        select(plan, "PAR 1")
        assert plan.view._arrange_key(event)
        for modifier in (CONTROL, Qt.KeyboardModifier.AltModifier):
            assert not plan.view._arrange_key(QKeyEvent(
                QEvent.Type.KeyPress, RIGHT_KEY, modifier))


class TestSelectAll:
    @pytest.mark.parametrize("how", ["key", "menu"])
    def test_what_can_be_reached(self, plan, menus, how):
        plan.config.stage_layers += [StageLayer("Top", 4.0),
                                     StageLayer("Dark", 5.0, visible=False)]
        for n, lamp in enumerate(plan.config.fixtures):
            lamp.layer = ("Top", "Dark", "Ground")[n % 3]
        plan.view.update_from_config()
        for active, expected in ((None, [1, 3, 4, 6]), ("Top", [1, 4])):
            plan.view.set_active_layer(active)
            plan.view.scene.clearSelection()
            if how == "key":
                press(plan, Qt.Key.Key_A, modifiers=CONTROL)
            else:
                menus.pick = "Select All Fixtures"
                right_click(plan, 4.5, 2.5)
            assert plan.selected() == [f"PAR {n}" for n in expected]


class TestAlign:
    def test_on_the_lamp_that_was_clicked(self, plan, menus):
        plan.lamp("PAR 2").y, plan.lamp("PAR 4").y = -1.3, 0.7
        plan.view.update_from_config()
        select(plan, "PAR 1", "PAR 2", "PAR 4")
        choose(plan, menus, "PAR 2", "Align in a row")
        assert places(plan) == [
            (-3.0, -1.3), (-2.0, -1.3), (-1.0, -2.0), (0.0, -1.3),
            (1.0, -2.0), (2.0, -2.0)]
        assert plan.selected() == ["PAR 1", "PAR 2", "PAR 4"]

    def test_in_a_column(self, plan, menus):
        plan.lamp("PAR 2").y, plan.lamp("PAR 4").y = -1.3, 0.7
        plan.view.update_from_config()
        select(plan, "PAR 1", "PAR 2", "PAR 4")
        choose(plan, menus, "PAR 4", "Align in a column")
        assert places(plan, "PAR 1", "PAR 2", "PAR 4") == [
            (0.0, -2.0), (0.0, -1.3), (0.0, 0.7)]

    def test_a_row_cannot_become_a_pile(self, plan, menus):
        select(plan, "PAR 1", "PAR 2")
        offered = choose(plan, menus, "PAR 1", None)
        assert "Align in a row" in offered
        assert "Align in a column" not in offered

    def test_hangs_and_comes_off_like_a_drag(self, plan, menus):
        """The clicked one does not move, so it stays as it is."""
        plan.truss(length=2.0)
        plan.drag((0.0, -2.0), (0.0, 1.0))
        select(plan, "PAR 1", "PAR 4", "PAR 5")
        choose(plan, menus, "PAR 4", "Align in a row")
        assert hung_on(plan) == ["", "", "", "Truss 1", "Truss 1", ""]
        select(plan, "PAR 1", "PAR 4", "PAR 5", "PAR 6")
        choose(plan, menus, "PAR 6", "Align in a row")
        assert hung_on(plan) == [""] * 6

    def test_a_row_hangs_as_a_whole(self, plan, menus):
        """Also the lamps that were in line already."""
        for lamp, y in zip(plan.config.fixtures, (1.1, 0.9, 1, 1.05, 0.95, 1)):
            lamp.y = y
        plan.view.update_from_config()
        plan.truss(y_m=1.0)
        select(plan, *(f.name for f in plan.config.fixtures))
        choose(plan, menus, "PAR 3", "Align in a row")
        assert hung_on(plan) == ["Truss 1"] * 6
        assert {(f.y, f.z) for f in plan.config.fixtures} == {(1.0, 4.0)}

    def test_nothing_to_align_hangs_nothing(self, plan, menus):
        """They were let go below the truss with Alt."""
        plan.truss(y_m=-2.0)
        select(plan, "PAR 1", "PAR 2")
        choose(plan, menus, "PAR 1", "Align in a row")
        assert hung_on(plan) == [""] * 6

    def test_a_hung_lamp_that_stays_keeps_its_height(self, plan, menus):
        plan.truss(y_m=1.0)
        plan.drag((0.0, -2.0), (0.0, 1.0))
        plan.view.fixtures["PAR 4"].z_height = 3.7
        plan.view.save_positions_to_config()
        select(plan, "PAR 1", "PAR 4")
        choose(plan, menus, "PAR 4", "Align in a row")
        assert (plan.lamp("PAR 1").z, plan.lamp("PAR 4").z) == (4.0, 3.7)

    def test_not_when_a_truss_pulls_them_to_one_place(self, plan, menus):
        plan.truss(2.0, 0.0, 4.0, 90.0)
        plan.drag((2.0, -2.0), (2.0, -1.0))             # PAR 6
        plan.lamp("PAR 5").x, plan.lamp("PAR 5").y = 2.25, 1.0
        plan.view.update_from_config()
        select(plan, "PAR 5", "PAR 6")
        offered = choose(plan, menus, "PAR 6", None)
        assert "Align in a row" not in offered
        assert "Align in a column" in offered

    def test_one_lamp_has_no_such_entries(self, plan, menus):
        plan.truss()
        offered = choose(plan, menus, "PAR 1", None)
        assert not any(text.startswith(("Align", "Spread"))
                       for text in offered)
        assert "Duplicate..." in offered


class TestSpreadEvenly:
    def test_between_the_outer_two(self, plan, menus):
        for name, x, y in (("PAR 1", 2.0, -2.0), ("PAR 2", -3.0, -2.0),
                           ("PAR 3", -2.8, -1.9), ("PAR 4", 1.7, -2.0)):
            plan.lamp(name).x, plan.lamp(name).y = x, y
        plan.view.update_from_config()
        select(plan, "PAR 1", "PAR 2", "PAR 3", "PAR 4")
        choose(plan, menus, "PAR 2", "Spread evenly")
        assert places(plan, "PAR 1", "PAR 2", "PAR 3", "PAR 4") == [
            (2.0, -2.0), (-3.0, -2.0), (-1.33, -1.9), (0.33, -2.0)]

    def test_hung_lamps_on_a_turned_truss_stay_on_it(self, plan):
        truss = plan.truss(0.0, 1.0, 5.0, 45.0)
        select(plan, "PAR 1", "PAR 2", "PAR 3")
        stage_arrange.spread_along(
            plan.view, plan.view.stage_element_items[0],
            plan.view.get_selected_fixtures())
        press(plan, RIGHT_KEY)
        select(plan, "PAR 2")
        press(plan, RIGHT_KEY, RIGHT_KEY)
        select(plan, "PAR 1", "PAR 2", "PAR 3")
        stage_arrange.spread_evenly(
            plan.view, plan.view.get_selected_fixtures())
        lamps = plan.config.fixtures[:3]
        assert lamps[1].x == pytest.approx((lamps[0].x + lamps[2].x) / 2)
        assert all(f.docked_to == truss.element_id for f in lamps)

    def test_a_row_hangs_as_a_whole(self, plan, menus):
        plan.truss(y_m=-2.0)
        plan.lamp("PAR 2").x = -2.3
        plan.view.update_from_config()
        select(plan, *(f.name for f in plan.config.fixtures))
        choose(plan, menus, "PAR 1", "Spread evenly")
        assert places(plan) == [(n - 3.0, -2.0) for n in range(6)]
        assert hung_on(plan) == ["Truss 1"] * 6

    def test_two_lamps_are_even(self, plan, menus):
        select(plan, "PAR 1", "PAR 2")
        assert "Spread evenly" not in choose(plan, menus, "PAR 1", None)

    def test_a_pile_cannot_be_spread(self, plan, menus):
        for lamp in plan.config.fixtures[:3]:
            lamp.x, lamp.y = 0.5, 0.5
        plan.view.update_from_config()
        select(plan, "PAR 1", "PAR 2", "PAR 3")
        assert "Spread evenly" not in choose(plan, menus, "PAR 1", None)
        stage_arrange.spread_evenly(     # nothing happens, no error
            plan.view, plan.view.get_selected_fixtures())


class TestSpreadAlongATruss:
    def spread(self, plan, menus, clicked="PAR 1", entry="Spread along Truss 1"):
        choose(plan, menus, clicked, entry)

    def test_from_the_floor(self, plan, menus, said):
        """Half a gap at the ends; the height and layer of the truss."""
        truss = plan.truss(0.5, 1.0, 6.0)
        press(plan, Qt.Key.Key_A, modifiers=CONTROL)
        self.spread(plan, menus)
        assert places(plan) == [(n - 2.0, 1.0) for n in range(6)]
        assert hung_on(plan) == ["Truss 1"] * 6
        assert {(f.z, f.layer) for f in plan.config.fixtures} \
            == {(truss.z_height, "Truss 1")}
        assert said == []

    def test_keeps_the_order_from_left_to_right(self, plan, menus):
        plan.truss(0.0, 1.0, 3.0, 180.0)
        plan.lamp("PAR 1").x = 1.5
        plan.view.update_from_config()
        select(plan, "PAR 1", "PAR 2", "PAR 6")
        self.spread(plan, menus)
        assert places(plan, "PAR 2", "PAR 1", "PAR 6") == [
            (-1.0, 1.0), (0.0, 1.0), (1.0, 1.0)]

    def test_a_row_goes_to_a_truss_at_the_side(self, plan, menus):
        """The left one to the back. Afterwards the order is that of the
        truss."""
        plan.truss(-4.0, 0.0, 3.0, 90.0)
        select(plan, "PAR 1", "PAR 2", "PAR 3")
        plan.lamp("PAR 1").y = -1.8
        plan.view.update_from_config()
        select(plan, "PAR 1", "PAR 2", "PAR 3")
        self.spread(plan, menus)
        expected = [(-4.0, 1.0), (-4.0, 0.0), (-4.0, -1.0)]
        assert places(plan, "PAR 1", "PAR 2", "PAR 3") == expected
        press(plan, DOWN)
        self.spread(plan, menus)
        assert places(plan, "PAR 1", "PAR 2", "PAR 3") == expected

    def test_on_a_turned_truss(self, plan, menus):
        plan.truss(0.0, 0.0, 4.0, 45.0)
        select(plan, "PAR 1", "PAR 6")
        self.spread(plan, menus)
        assert places(plan, "PAR 1", "PAR 6") == [
            (-0.71, 0.71), (0.71, -0.71)]

    def test_says_when_it_is_too_short(self, plan, menus, said):
        plan.truss(length=1.0)
        press(plan, Qt.Key.Key_A, modifiers=CONTROL)
        self.spread(plan, menus)
        assert said == ["Not enough room on Truss 1: 6 fixtures need 1.8 m, "
                        "it has 1 m."]
        assert hung_on(plan) == ["Truss 1"] * 6

    def test_beside_the_lamps_that_hang_there(self, plan, menus, said):
        plan.truss(length=6.0)
        for names in (("PAR 1", "PAR 2", "PAR 3"),
                      ("PAR 4", "PAR 5", "PAR 6")):
            for _ in range(2):      # the same again changes nothing
                select(plan, *names)
                self.spread(plan, menus, names[0])
                assert plan.selected() == list(names)
        # The last one ends with the truss, at 3 m.
        assert places(plan) == [
            (x, 1.0) for x in (-2.0, 0.0, 2.0, -1.16, 0.84, 2.84)]
        assert said == []

    def test_others_that_are_not_in_the_way(self, plan, menus):
        """The row stays in the middle."""
        plan.truss(length=6.0)
        plan.drag((0.0, -2.0), (0.0, 1.0))
        select(plan, "PAR 1", "PAR 2")
        self.spread(plan, menus)
        assert places(plan, "PAR 1", "PAR 2", "PAR 4") == [
            (-1.5, 1.0), (1.5, 1.0), (0.0, 1.0)]

    def test_says_when_others_are_in_the_way(self, plan, menus, said):
        """Room for six of 0.3 m, but not between those that hang there."""
        plan.truss(length=2.0)
        for name, x in (("PAR 4", -0.5), ("PAR 5", 0.0), ("PAR 6", 0.5)):
            plan.drag(plan.place(name), (x, 1.0))
        said.clear()
        select(plan, "PAR 1", "PAR 2", "PAR 3")
        self.spread(plan, menus)
        assert said == ["Some fixtures on Truss 1 overlap: others hang there "
                        "already."]
        assert len(set(places(plan))) == 6
        truss = plan.view.stage_element_items[0]
        truss.set_size(1.5, 0.3)
        stage_arrange.spread_along(
            plan.view, truss, plan.view.get_selected_fixtures())
        assert said[1:] == ["Not enough room on Truss 1: 6 fixtures need "
                            "1.8 m, it has 1.5 m."]

    @pytest.mark.parametrize("kind, yaw, room", [
        ("BAR", 0.0, 1.0), ("BAR", 90.0, 0.1), ("PAR", 0.0, 0.3)])
    def test_what_a_lamp_takes_up(self, plan, kind, yaw, room):
        plan.config.fixtures = [_lamp(
            "A", 0.0, 0.0, kind, yaw=yaw, pitch=90.0,
            orientation_uses_group_default=False)]
        plan.view.update_from_config()
        plan.truss()
        assert stage_arrange._length_along(
            plan.view.fixtures["A"], stage_arrange.direction_of(
                plan.view.stage_element_items[0])) == pytest.approx(room)

    def entries(self, plan, menus, clicked="PAR 1"):
        """What of the menu names a truss, inside the submenu too."""
        choose(plan, menus, clicked, None)
        return [item.element.label for item in stage_arrange.trusses_for(
            plan.view, plan.view.get_selected_fixtures())]

    def test_which_truss(self, plan, menus):
        """One: that. Several: a menu, unless it is clear which."""
        select(plan, "PAR 1", "PAR 2")
        assert self.entries(plan, menus) == []
        assert not any("Spread" in text for text in menus[-1])
        plan.truss(0.0, 1.0)
        assert self.entries(plan, menus) == ["Truss 1"]
        assert "Spread along Truss 1" in menus[-1]
        plan.truss(0.0, -1.0)
        select(plan, "PAR 1", "PAR 2")
        assert self.entries(plan, menus) == ["Truss 1", "Truss 2"]
        assert "Spread along truss" in menus[-1]
        # One of them hangs: the others go there.
        select(plan, "PAR 2")
        plan.drag((-2.0, -2.0), (-2.0, 1.0))
        select(plan, "PAR 1", "PAR 2")
        assert self.entries(plan, menus) == ["Truss 1"]
        # They stand below one.
        plan.view.stage_element_items[1].setPos(
            *plan.view.meters_to_pixels(0.0, -2.0))
        select(plan, "PAR 1", "PAR 3")
        assert self.entries(plan, menus) == ["Truss 2"]
        # They hang on two.
        select(plan, "PAR 3")
        plan.drag((-1.0, -2.0), (-1.5, -2.0))
        select(plan, "PAR 2", "PAR 3")
        assert self.entries(plan, menus, "PAR 2") == ["Truss 1", "Truss 2"]
        choose(plan, menus, "PAR 2", "Truss 2")
        assert hung_on(plan)[1:3] == ["Truss 2"] * 2

    def test_only_trusses_that_catch(self, plan, menus):
        """Not hidden or locked ones, and no ring or corner (stage 7)."""
        plan.truss(0.0, 1.0)
        plan.view.add_stage_element_at("truss-circle", 3.0, 1.0)
        select(plan, "PAR 1", "PAR 2")
        assert self.entries(plan, menus) == ["Truss 1"]
        plan.config.get_stage_layer("Truss 1").visible = False
        plan.view.apply_layer_visibility()
        assert self.entries(plan, menus) == []
        plan.config.get_stage_layer("Truss 1").visible = True
        for lamp in plan.config.fixtures:
            lamp.layer = "Ground"
        plan.view.update_from_config()
        plan.view.set_active_layer("Ground")
        select(plan, "PAR 1", "PAR 2")
        assert self.entries(plan, menus) == []

    def test_from_the_menu_of_the_truss(self, plan, menus):
        """Its own lamps, without those that cannot be reached."""
        plan.truss(length=6.0)
        right_click(plan, 2.8, 1.0)
        assert "Spread fixtures evenly" not in menus[-1]
        select(plan, "PAR 1", "PAR 2", "PAR 3")
        plan.drag((-3.0, -2.0), (-3.0, 1.0))
        plan.lamp("PAR 1").layer = "Ground"
        plan.config.get_stage_layer("Ground").visible = False
        plan.view.update_from_config()
        menus.pick = "Spread fixtures evenly"
        right_click(plan, 2.8, 1.0)
        assert places(plan, "PAR 1", "PAR 2", "PAR 3") == [
            (-3.0, 1.0), (-1.5, 1.0), (1.5, 1.0)]


class TestThePlaceFields:
    @pytest.fixture
    def tab(self, qapp):
        from gui.tabs.stage_tab import StageTab
        config = Configuration(
            fixtures=[_lamp(f"PAR {n + 1}", n - 3.0, -2.0) for n in range(4)],
            stage_layers=[StageLayer("Ground", 0.0)])
        tab = StageTab(config, parent=None)
        tab.update_from_config()
        tab.resize(1500, 1000)
        tab.show()
        qapp.processEvents()
        yield tab
        tab.hide()
        tab.deleteLater()

    @pytest.fixture
    def plan(self, tab):
        return Plan(tab.stage_view, tab.config)

    @staticmethod
    def type(field, text, end=Qt.Key.Key_Return):
        field.setFocus()
        field.lineEdit().selectAll()
        QTest.keyClicks(field.lineEdit(), text)
        if end:
            QTest.keyClick(field, end)
        QTest.qWait(80)         # the panel follows

    def test_show_what_the_selection_has(self, tab, plan):
        assert not tab.stat_x.isEnabled()
        select(plan, "PAR 1")
        assert (tab.stat_x.text(), tab.stat_y.text()) == ("-3.00", "-2.00")
        select(plan, "PAR 1", "PAR 2")
        assert (tab.stat_x.text(), tab.stat_y.text()) == ("-", "-2.00")
        assert tab.stat_z.text() != "-"
        select(plan)
        assert (tab.stat_x.text(), tab.stat_y.text()) == ("-", "-")

    @pytest.mark.parametrize("end", [Qt.Key.Key_Return, Qt.Key.Key_Tab])
    def test_a_number_for_one_and_for_many(self, tab, plan, end):
        select(plan, "PAR 1")
        self.type(tab.stat_x, "-2.5", end)
        assert places(plan, "PAR 1", "PAR 2") == [(-2.5, -2.0), (-2.0, -2.0)]
        select(plan, "PAR 1", "PAR 2", "PAR 3")
        self.type(tab.stat_y, "0,75", end)
        assert places(plan) == [
            (-2.5, 0.75), (-2.0, 0.75), (-1.0, 0.75), (0.0, -2.0)]
        self.type(tab.stat_x, "0", end)     # "-" until now
        assert [f.x for f in plan.config.fixtures] == [0, 0, 0, 0]
        assert tab.stat_x.text() == "0.00"

    def test_a_number_that_passes_a_truss_on_the_way(self, tab, plan):
        """-1 is a truss, -1.5 is not."""
        plan.truss(y_m=-1.0)
        select(plan, "PAR 1")
        self.type(tab.stat_y, "-1.5")
        assert plan.place("PAR 1") == (-3.0, -1.5)
        assert hung_on(plan)[0] == ""

    def test_hangs_and_comes_off_like_a_drag(self, tab, plan, said):
        plan.truss(y_m=1.0)
        select(plan, "PAR 1", "PAR 2")
        self.type(tab.stat_y, "1.2")
        assert places(plan, "PAR 1", "PAR 2") == [(-3.0, 1.0), (-2.0, 1.0)]
        assert hung_on(plan)[:2] == ["Truss 1"] * 2
        assert said == ["2 hang on Truss 1 at 4 m"]
        # The fields say where the lamps are, not what was typed.
        assert (tab.stat_y.text(), tab.stat_z.text()) == ("1.00", "4.00")
        select(plan, "PAR 1")
        self.type(tab.stat_x, "-1")         # along the truss
        assert hung_on(plan)[0] == "Truss 1" and len(said) == 1
        self.type(tab.stat_y, "0")
        assert hung_on(plan)[0] == ""
        assert plan.lamp("PAR 1").z == 4.0

    def test_the_arrows_of_the_field(self, tab, plan):
        select(plan, "PAR 1")
        tab.stat_x.stepUp()
        assert plan.place("PAR 1") == (-2.9, -2.0)
        select(plan, "PAR 1", "PAR 2")
        assert tab.stat_x.stepEnabled() == PlaceField.StepEnabledFlag.StepNone
        QTest.keyClick(tab.stat_x, UP)
        assert places(plan, "PAR 1", "PAR 2") == [(-2.9, -2.0), (-2.0, -2.0)]

    def test_enter_or_a_minus_alone_change_nothing(self, tab, plan):
        plan.lamp("PAR 1").x = -1.234567
        tab.update_from_config()
        before = places(plan)
        select(plan, "PAR 1")
        self.type(tab.stat_x, "")
        self.type(tab.stat_x, "-")
        select(plan, "PAR 1", "PAR 2")
        self.type(tab.stat_x, "")
        self.type(tab.stat_x, "-")
        assert places(plan) == before
        assert plan.lamp("PAR 1").x == -1.234567
        assert tab.stage_view.rig_undo.stack.count() == 0

    @pytest.mark.parametrize("typed, x", [
        ("2.5", 2.5), ("3", 3.0), ("-2,5", -2.5), ("0.5", 0.5)])
    @pytest.mark.parametrize("where", ["left", "middle", "double", "tab"])
    def test_a_number_after_a_click_on_the_mark(
            self, tab, plan, typed, x, where):
        """The "-" is no sign: 2.5 typed behind it became -2.5."""
        select(plan, "PAR 1", "PAR 2")
        field = tab.stat_x
        line = field.lineEdit()
        if where == "tab":
            field.setFocus(Qt.FocusReason.TabFocusReason)
        else:
            point = QPoint(1 if where == "left" else line.width() // 2,
                           line.height() // 2)
            (QTest.mouseDClick if where == "double" else QTest.mouseClick)(
                line, LEFT, pos=point)
            QTest.qWait(10)
        assert line.selectedText() == "-"
        line.deselect()         # and even without that
        QTest.keyClicks(field, typed)       # keys go to the field
        QTest.keyClick(field, Qt.Key.Key_Return)
        assert [f.x for f in plan.config.fixtures] == [x, x, -1.0, 0.0]

    @pytest.mark.parametrize("names, shown", [
        (["PAR 1"], "-3.00"), (["PAR 1", "PAR 2"], "-")])
    @pytest.mark.parametrize("typed", ["12", "1,", "-", ""])
    def test_esc_takes_the_typing_back(self, tab, plan, names, shown, typed):
        select(plan, *names)
        before = places(plan)
        self.type(tab.stat_x, typed, None)
        QTest.keyClick(tab.stat_x, Qt.Key.Key_Escape)
        assert tab.stat_x.text() == shown
        tab.stat_y.setFocus()       # leaving it applies what was typed
        tab.save_to_config()
        assert places(plan) == before
        assert tab.stage_view.rig_undo.stack.count() == 0
        self.type(tab.stat_x, "1.5")
        assert plan.place(names[0]) == (1.5, -2.0)

    def test_a_row_hangs_as_a_whole(self, tab, plan):
        plan.truss(y_m=-2.0)
        plan.lamp("PAR 2").y = -1.0
        tab.update_from_config()
        select(plan, "PAR 1", "PAR 2", "PAR 3")
        self.type(tab.stat_y, "-2")
        assert hung_on(plan) == ["Truss 1"] * 3 + [""]

    @pytest.mark.parametrize("axis, typed, place", [
        ("x", "0.4", (0.4, 0.6)), ("x", "1", (1.0, 0.0)),
        ("y", "1.5", (-0.5, 1.5)), ("x", "1.4", (1.4, -0.4))])
    def test_a_number_on_a_turned_truss_is_reached(
            self, tab, plan, axis, typed, place):
        plan.truss(0.0, 1.0, 4.0, 45.0)
        plan.drag((0.0, -2.0), (0.0, 1.0))
        field = getattr(tab, f"stat_{axis}")
        self.type(field, typed)
        assert plan.place("PAR 4") == place
        assert hung_on(plan)[3] == "Truss 1"
        assert float(field.text()) == float(typed)
        self.type(field, "3")       # the truss ends before that
        assert hung_on(plan)[3] == ""
        assert getattr(plan.lamp("PAR 4"), axis) == 3.0

    def test_several_on_a_turned_truss_do_not_meet(self, tab, plan):
        plan.truss(0.0, 1.0, 4.0, 45.0)
        select(plan, "PAR 1", "PAR 2")
        stage_arrange.spread_along(
            tab.stage_view, tab.stage_view.stage_element_items[0],
            tab.stage_view.get_selected_fixtures())
        self.type(tab.stat_x, "0")
        first, second = places(plan, "PAR 1", "PAR 2")
        assert first[0] == second[0] == 0.0
        assert first != second

    def test_a_step_the_truss_takes_back_says_why(self, tab, plan, said):
        plan.truss(y_m=1.0)
        plan.drag((0.0, -2.0), (0.0, 1.0))
        said.clear()
        tab._refresh_panel()
        tab.stat_y.stepUp()
        assert plan.place("PAR 4") == (0.0, 1.0)
        assert said == ["Fixtures on a truss move along it, up to its end."]
        tab.stat_x.stepUp()         # that way it goes
        assert plan.place("PAR 4") == (0.1, 1.0)
        assert len(said) == 1

    def test_the_height_of_a_lamp_on_the_floor(self, tab, plan):
        """Wheeled down it was the whole number 0, which Qt refused."""
        from PyQt6.QtGui import QWheelEvent
        plan.lamp("PAR 1").z = 0.3
        plan.lamp("PAR 2").z = 2            # as a project may say
        tab.update_from_config()
        select(plan, "PAR 2")
        tab._refresh_panel()
        assert tab.stat_z.text() == "2.00"
        for names in (["PAR 1"], ["PAR 1", "PAR 2"]):
            select(plan, *names)
            point = QPointF(plan.at(-3.0, -2.0))
            for _ in range(25):
                QApplication.sendEvent(plan.view.viewport(), QWheelEvent(
                    point, plan.view.viewport().mapToGlobal(point), QPoint(),
                    QPoint(0, -120), Qt.MouseButton.NoButton, SHIFT,
                    Qt.ScrollPhase.NoScrollPhase, False))
            tab._refresh_panel()
            assert tab.stat_z.text() == "0.00"
            for name in names:
                assert type(plan.lamp(name).z) is float

    def test_during_a_drag_it_shows_what_the_plan_shows(self, tab, plan):
        plan.truss(y_m=1.0)
        select(plan, "PAR 1", "PAR 2")

        def panel():
            tab._refresh_panel()
            return (tab.stat_y.text(), tab.stat_z.text(),
                    tab.layer_combo.currentData(),
                    tab.orientation_panel.z_spin.value())
        before = panel()
        point = hold(plan, (-3.0, -2.0), (-3.0, 1.0))
        assert plan.lamp("PAR 1").z != 4.0      # not hung yet
        assert panel() == ("1.00", "4.00", "Truss 1", 4.0)
        QTest.keyClick(plan.view, Qt.Key.Key_Escape)
        assert panel() == before
        plan.release(point)

    def test_after_a_tile_the_arrow_keys_move_the_element(self, tab, plan):
        tab.activateWindow()
        tile = tab.element_buttons["truss-straight"]
        tile.setFocus()
        tile.click()
        assert plan.view.hasFocus()
        QTest.keyClick(plan.view, UP)
        assert plan.config.stage_elements[0].y == pytest.approx(0.5)

    def test_a_half_typed_number_is_not_for_the_next_lamp(self, tab, plan):
        select(plan, "PAR 1")
        self.type(tab.stat_x, "4", None)
        select(plan, "PAR 2")
        assert tab.stat_x.text() == "-2.00"
        QTest.keyClick(tab.stat_x, Qt.Key.Key_Return)
        assert places(plan, "PAR 1", "PAR 2") == [(-3.0, -2.0), (-2.0, -2.0)]

    def test_a_refresh_leaves_the_typing_alone(self, tab, plan):
        select(plan, "PAR 1")
        self.type(tab.stat_x, "1", None)
        tab._refresh_panel()
        assert tab.stat_x.lineEdit().text() == "1"
        QTest.keyClicks(tab.stat_x, ",")
        tab._refresh_panel()
        assert tab.stat_x.lineEdit().text() == "1."

    def test_saving_takes_what_was_typed(self, tab, plan):
        select(plan, "PAR 1")
        self.type(tab.stat_x, "4", None)
        tab.save_to_config()
        assert plan.place("PAR 1") == (4.0, -2.0)

    def test_locked_lamps_have_locked_fields(self, tab, plan):
        plan.lamp("PAR 1").layer = "Ground"
        tab.update_from_config()
        select(plan, "PAR 2")
        tab._set_active_layer("Ground")
        assert not tab.stat_x.isEnabled() and not tab.stat_y.isEnabled()
        select(plan, "PAR 1")
        assert tab.stat_x.isEnabled()

    def test_the_keys_of_the_plan_stay_in_a_field(self, tab, plan):
        """The arrows step the number, Ctrl+A selects its text."""
        select(plan, "PAR 1")
        field = tab.stat_y
        field.setFocus()
        QTest.keyClick(field, UP)
        assert plan.place("PAR 1") == (-3.0, -1.9)
        QTest.keyClick(field, Qt.Key.Key_A, CONTROL)
        assert plan.selected() == ["PAR 1"]
        QTest.keyClick(field, LEFT_KEY)
        assert plan.place("PAR 1") == (-3.0, -1.9)

    def test_numbers_as_the_system_writes_them(self, qapp):
        before = QLocale()
        QLocale.setDefault(QLocale("de_DE"))
        try:
            field = PlaceField()
            field.show_places([1.5])
            assert field.text() == "1,50"
            field.show_places([1.5, 2.0])
            assert field.text() == "-"
        finally:
            QLocale.setDefault(before)


class TestDuplicate:
    def copies(self, plan, monkeypatch, fill, *names):
        """Ctrl+D, and what is in the dialog then."""
        seen = []

        def run(dialog):
            assert isinstance(dialog, DuplicateDialog)
            seen.append((dialog.windowTitle(), dialog.values()))
            fill(dialog)
            return QDialog.DialogCode.Accepted
        monkeypatch.setattr(QDialog, "exec", run)
        select(plan, *names)
        count = len(plan.config.fixtures)
        press(plan, Qt.Key.Key_D, modifiers=CONTROL)
        return seen, plan.config.fixtures[count:]

    @staticmethod
    def numbers(count, x, y):
        def fill(dialog):
            dialog.count.setValue(count)
            dialog.x.setValue(x)
            dialog.y.setValue(y)
        return fill

    def test_a_set_several_times(self, plan, monkeypatch):
        plan.lamp("PAR 1").address, plan.lamp("PAR 2").address = 1, 5
        plan.config.fixtures = plan.config.fixtures[:2]
        plan.view.update_from_config()
        told = []
        plan.view.patch_changed.connect(lambda: told.append(1))
        seen, copies = self.copies(
            plan, monkeypatch, self.numbers(2, 2.0, 0.5), "PAR 2", "PAR 1")
        assert seen == [("Duplicate 2 fixtures", (1, 2.0, 0.0))]
        assert [(f.name, f.x, f.y) for f in copies] == [
            ("PAR 1 (Copy)", -1.0, -1.5), ("PAR 2 (Copy)", 0.0, -1.5),
            ("PAR 1 (Copy 2)", 1.0, -1.0), ("PAR 2 (Copy 2)", 2.0, -1.0)]
        assert [f.address for f in copies] == [9, 13, 17, 21]
        assert [f.name for f in plan.config.groups["G"].fixtures] == [
            f.name for f in plan.config.fixtures]
        assert plan.selected() == sorted(f.name for f in copies)
        assert told == [1]

    def test_hung_ones_hang_where_the_truss_is(self, plan, monkeypatch):
        truss = plan.truss(length=4.0)
        plan.drag((1.0, -2.0), (1.0, 1.0))
        _, copies = self.copies(
            plan, monkeypatch, self.numbers(2, 1.0, 0.1), "PAR 5")
        assert [(round(f.x, 2), round(f.y, 2), f.docked_to, f.layer, f.z)
                for f in copies] == [
            (2.0, 1.0, truss.element_id, "Truss 1", 4.0),
            (3.0, 1.2, "", "", 4.0)]

    def test_beyond_the_end_they_come_off(self, plan, monkeypatch, said):
        """Pulled back to the end they lay on each other."""
        plan.truss(length=4.0)
        plan.drag((1.0, -2.0), (1.5, 1.0))
        said.clear()
        _, copies = self.copies(
            plan, monkeypatch, self.numbers(4, 0.25, 0.0), "PAR 5")
        assert [f.x for f in copies] == pytest.approx([1.75, 2, 2.25, 2.5])
        assert [bool(f.docked_to) for f in copies] == [
            True, True, False, False]
        assert said == ["Copies that hang on no truss: 2"]

    def test_on_the_active_layer_the_copies_are_selected(
            self, plan, monkeypatch):
        """Without a layer they would be locked at once."""
        plan.truss()
        plan.drag((0.0, -2.0), (0.0, 1.0))
        plan.view.set_active_layer("Truss 1")
        _, copies = self.copies(
            plan, monkeypatch, self.numbers(1, 0.0, -1.0), "PAR 4")
        assert (copies[0].y, copies[0].docked_to, copies[0].layer) == (
            0.0, "", "Truss 1")
        assert plan.selected() == ["PAR 4 (Copy)"]

    @pytest.mark.parametrize("xs, y, offered", [
        ((-3.0, -2.0), -2.0, (2.0, 0.0)),
        ([n - 4.5 for n in range(10)], -2.5, (0.0, 1.0)),
        ((-3.0, 3.0), 2.5, (0.0, -1.0)),
        ((4.5,), 0.0, (0.0, 1.0))])
    def test_the_first_distance_stays_on_the_stage(
            self, plan, xs, y, offered):
        plan.config.fixtures = [
            _lamp(f"A{n}", x, y) for n, x in enumerate(xs)]
        plan.view.update_from_config()
        assert stage_arrange.distance_for(
            plan.view, list(plan.view.fixtures.values())) == offered

    def test_one_from_the_floor_stays_there(self, plan, monkeypatch):
        plan.truss()
        _, copies = self.copies(
            plan, monkeypatch, self.numbers(1, 0.0, 3.0), "PAR 5")
        assert (copies[0].y, copies[0].docked_to) == (1.0, "")

    def test_cancelled_or_nothing_selected(self, plan, monkeypatch):
        opened = []
        monkeypatch.setattr(QDialog, "exec", lambda dialog: (
            opened.append(1), QDialog.DialogCode.Rejected)[1])
        plan.view.add_spot(1.0, 1.0)
        for names in (("PAR 1",), (), ("Spot1",)):
            select(plan, *names)
            press(plan, Qt.Key.Key_D, modifiers=CONTROL)
        assert opened == [1]
        assert len(plan.config.fixtures) == 6

    def test_without_a_distance_there_is_no_ok(self, plan):
        dialog = DuplicateDialog([plan.view.fixtures["PAR 1"]], 1.0)
        assert dialog.windowTitle() == "Duplicate PAR 1"
        ok = dialog._buttons.button(QDialogButtonBox.StandardButton.Ok)
        assert ok.isEnabled()
        dialog.x.setValue(0.0)
        assert not ok.isEnabled()
        dialog.y.setValue(-0.5)
        assert ok.isEnabled()

    def test_bars_start_clear_of_each_other(self, plan):
        plan.config.fixtures = [_lamp("A", 0.0, 0.0, "BAR")]
        plan.view.update_from_config()
        assert stage_arrange.distance_for(
            plan.view, list(plan.view.fixtures.values())) == (1.5, 0.0)


def test_the_free_address_skips_full_and_dark_universes():
    from utils.fixture_copies import add_copy
    config = Configuration(fixtures=[_lamp("A", 0, 0), _lamp("B", 0, 0)])
    config.fixtures[1].address = 9
    assert [add_copy(config, config.fixtures[0]).address
            for _ in range(2)] == [5, 13]
    big = _lamp("Big", 0, 0)
    big.available_modes[0].channels = 512
    config.fixtures = [big]
    copy = add_copy(config, big)
    assert (copy.universe, copy.address) == (2, 1)
