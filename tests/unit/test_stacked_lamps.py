"""Lamps in one place on the plan of the Stage tab: which one is drawn on
top, which one the mouse means, and how those below it are reached.

Stage 8 of docs/stage-setup-plan.md, finding 22. Real mouse events go to the
plan; the same on a virtual screen: tests/desk/test_stage_window.py.
"""

import pytest
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QHelpEvent, QWheelEvent
from PyQt6.QtWidgets import QApplication, QToolTip

from config.models import StageLayer
from gui.stage_items import FixtureItem
from tests.unit.test_stage_mouse import (     # noqa: F401 (fixtures)
    LEFT, NONE, PLAIN, _lamp, menus, plan, right_click)

CONTROL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
HERE = (1.0, 1.0)


def height(plan, name, metres):     # noqa: F811
    lamp = plan.lamp(name)
    lamp.z, lamp.z_uses_group_default = metres, False


@pytest.fixture
def pile(plan):     # noqa: F811
    """PAR 1, 2 and 3 in one place, 2, 6 and 4 m high."""
    for name, metres in (("PAR 1", 2.0), ("PAR 2", 6.0), ("PAR 3", 4.0)):
        lamp = plan.lamp(name)
        lamp.x, lamp.y = HERE
        height(plan, name, metres)
    plan.view.update_from_config()
    plan.notes = []
    plan.view.stack_note.connect(plan.notes.append)
    return plan


def drawn(plan):    # noqa: F811
    """The names in that place, from the top to the bottom."""
    return [item.fixture_name for item in plan.view.items(plan.at(*HERE))
            if isinstance(item, FixtureItem)]


def picture(plan):      # noqa: F811
    """What is written beside the lamps there: (number, text)."""
    plan.view.grab()
    items = [plan.view.fixtures[f"PAR {n}"] for n in (1, 2, 3)]
    return ([(i.fixture_name, i.here) for i in items if i.here > 1],
            [i.fixture_name for i in items if not i.covered])


def wheel(plan, notches=1, modifiers=SHIFT):    # noqa: F811
    point, viewport = QPointF(plan.at(*HERE)), plan.view.viewport()
    QApplication.sendEvent(viewport, QWheelEvent(
        point, QPointF(viewport.mapToGlobal(point.toPoint())), QPoint(),
        QPoint(0, 120 * notches), NONE, modifiers,
        Qt.ScrollPhase.NoScrollPhase, False))


class TestTheDrawingOrder:
    def test_the_higher_one_is_on_top(self, pile):
        assert drawn(pile) == ["PAR 2", "PAR 3", "PAR 1"]

    def test_another_height_counts_at_once(self, pile):
        pile.click(*HERE)
        wheel(pile, -1)
        assert pile.lamp("PAR 2").z == pytest.approx(5.9)
        for _ in range(20):
            wheel(pile, -1)
        assert drawn(pile) == ["PAR 3", "PAR 2", "PAR 1"]

    def test_another_layer_counts_at_once(self, pile):
        pile.view.fixtures["PAR 2"].setSelected(True)
        pile.view.assign_selected_to_layer("Ground")
        assert drawn(pile) == ["PAR 3", "PAR 1", "PAR 2"]

    def test_dimmed_ones_are_below_the_others(self, pile):
        pile.config.stage_layers.append(StageLayer("Sky", 6.0))
        pile.lamp("PAR 2").layer = pile.lamp("PAR 3").layer = "Sky"
        pile.lamp("PAR 1").layer = "Ground"
        pile.view.update_from_config()
        pile.view.set_active_layer("Ground")
        assert drawn(pile) == ["PAR 1", "PAR 2", "PAR 3"]
        pile.view.set_active_layer(None)
        assert drawn(pile) == ["PAR 2", "PAR 3", "PAR 1"]

    def test_marks_stay_above_and_trusses_below(self, pile):
        pile.view.add_spot(*HERE)
        pile.truss(x_m=1.0, y_m=1.0)
        height(pile, "PAR 1", 0.0)
        pile.view.update_from_config()
        kinds = [type(item).__name__
                 for item in pile.view.items(pile.at(*HERE))]
        assert kinds == ["SpotItem"] + ["FixtureItem"] * 3 + [
            "StageElementItem"]


class TestClickingAgain:
    def test_goes_down_and_around(self, pile):
        seen = []
        for _ in range(5):
            pile.click(*HERE)
            seen += pile.selected()
        assert seen == ["PAR 2", "PAR 3", "PAR 1", "PAR 2", "PAR 3"]
        assert [note for note in pile.notes if note] == [
            "PAR 2 · 6 m · 1 of 3 here", "PAR 3 · 4 m · 2 of 3 here",
            "PAR 1 · 2 m · 3 of 3 here", "PAR 2 · 6 m · 1 of 3 here",
            "PAR 3 · 4 m · 2 of 3 here"]

    def test_a_double_click_is_two_clicks(self, pile):
        point = pile.at(*HERE)
        pile.click(*HERE)
        pile.send(QEvent.Type.MouseButtonDblClick, point, LEFT, LEFT)
        pile.release(point)
        assert pile.selected() == ["PAR 3"]
        assert not pile.view.rig_undo.busy()
        assert pile.view.rig_undo.stack.count() == 0

    def test_in_another_place_it_starts_at_the_top(self, pile):
        pile.click(*HERE)
        pile.click(*HERE)
        pile.click(2.0, -2.0)
        assert pile.selected() == ["PAR 6"] and pile.notes[-1] == ""
        pile.click(*HERE)
        assert pile.selected() == ["PAR 2"]

    def test_beside_the_place_it_starts_at_the_top(self, pile):
        """Still on the lamps, but the mouse has moved."""
        pile.click(1.0, 1.0)
        pile.click(1.0, 1.0)
        assert pile.selected() == ["PAR 3"]
        point = pile.at(*HERE)
        aside = point + QPoint(QApplication.startDragDistance(), 0)
        pile.press(aside)
        pile.release(aside)
        assert pile.selected() == ["PAR 2"]

    def test_a_wobble_is_a_click(self, pile):
        pile.click(*HERE, wobble=2)
        pile.click(*HERE, wobble=2)
        assert pile.selected() == ["PAR 3"]
        assert pile.place("PAR 3") == HERE

    def test_one_lamp_alone_stays_selected(self, pile):
        for _ in range(3):
            pile.click(2.0, -2.0)
            assert pile.selected() == ["PAR 6"]
        assert not any(pile.notes)

    def test_dimmed_ones_are_passed_over(self, pile):
        for name, layer in (("PAR 1", "Ground"), ("PAR 2", "Sky"),
                            ("PAR 3", "Ground")):
            pile.lamp(name).layer = layer
        pile.config.stage_layers.append(StageLayer("Sky", 6.0))
        pile.view.update_from_config()
        pile.view.set_active_layer("Ground")
        seen = []
        for _ in range(3):
            pile.click(*HERE)
            seen += pile.selected()
        assert seen == ["PAR 3", "PAR 1", "PAR 3"]
        assert pile.notes[-1] == "PAR 3 · 4 m · 1 of 2 here"

    def test_a_lamp_below_a_mark(self, pile):
        pile.view.add_spot(-2.0, 0.0)
        lamp = pile.lamp("PAR 6")
        lamp.x, lamp.y = -2.0, 0.0
        pile.view.update_from_config()
        pile.click(-2.0, 0.0)
        assert pile.selected() == ["SpotItem"]
        pile.click(-2.0, 0.0)
        assert pile.selected() == ["PAR 6"]
        pile.drag((-2.0, 0.0), (-3.0, 0.0))
        assert pile.place("PAR 6") == (-3.0, 0.0)
        assert pile.config.spots["Spot1"].x == -2.0

    def test_after_an_undo_the_clicks_go_on(self, pile):
        """The items of the plan are new then."""
        pile.click(*HERE)
        pile.view.update_from_config()
        pile.view.select_models([pile.lamp("PAR 2")])
        pile.click(*HERE)
        assert pile.selected() == ["PAR 3"]

    def test_on_a_tower_every_lamp_is_reached(self, plan):  # noqa: F811
        """At three places of it, closer than can be told apart."""
        tower = plan.view.add_stage_element_at("truss-tower", 1.0, 1.0)
        for n in range(3):
            lamp = plan.lamp(f"PAR {n + 1}")
            lamp.x, lamp.y, lamp.docked_to = 1.0 + n * 0.05, 1.0, \
                tower.element_id
            lamp.layer = tower.layer
            height(plan, lamp.name, 1.0 + n)
        plan.view.update_from_config()
        seen = set()
        for _ in range(3):
            plan.click(1.05, 1.0)
            seen.update(plan.selected())
        assert seen == {"PAR 1", "PAR 2", "PAR 3"}
        assert {plan.lamp(name).docked_to for name in seen} == {
            tower.element_id}


class TestTheRestOfTheMouse:
    def test_the_reached_lamp_is_dragged_and_not_the_top_one(self, pile):
        pile.click(*HERE)
        pile.click(*HERE)
        pile.drag(HERE, (2.0, 2.0))
        assert pile.place("PAR 3") == (2.0, 2.0)
        assert pile.place("PAR 2") == pile.place("PAR 1") == HERE
        assert pile.selected() == ["PAR 3"]

    def test_a_drag_of_the_pile_takes_the_top_one(self, pile):
        pile.drag(HERE, (2.0, 2.0))
        assert pile.place("PAR 2") == (2.0, 2.0)
        assert pile.place("PAR 3") == HERE

    def test_a_selected_group_is_dragged_as_a_whole(self, pile):
        for name in ("PAR 1", "PAR 3", "PAR 6"):
            pile.view.fixtures[name].setSelected(True)
        pile.drag(HERE, (0.0, 1.0))
        assert pile.selected() == ["PAR 1", "PAR 3", "PAR 6"]
        assert [pile.place(f"PAR {n}") for n in (1, 2, 3, 6)] == [
            (0.0, 1.0), HERE, (0.0, 1.0), (1.0, -2.0)]

    def test_a_click_on_a_group_selects_the_top_one(self, pile):
        for name in ("PAR 1", "PAR 3", "PAR 6"):
            pile.view.fixtures[name].setSelected(True)
        pile.click(*HERE)
        assert pile.selected() == ["PAR 2"]

    def test_there_and_back_is_no_click(self, pile):
        pile.click(*HERE)
        pile.drag(HERE, (2.0, 2.0), HERE)
        assert pile.selected() == ["PAR 2"]
        pile.click(*HERE)
        assert pile.selected() == ["PAR 2"]

    def test_esc_is_no_click(self, pile):
        from PyQt6.QtTest import QTest
        pile.click(*HERE)
        start = pile.at(*HERE)
        pile.press(start)
        for n in range(1, 40, 4):
            pile.move(start + QPoint(n, 0))
        QTest.keyClick(pile.view, Qt.Key.Key_Escape)
        pile.release(start)
        assert pile.selected() == ["PAR 2"] and pile.place("PAR 2") == HERE

    def test_ctrl_takes_the_top_one_in_and_out(self, pile):
        pile.click(2.0, -2.0)
        point = pile.at(*HERE)
        pile.press(point, CONTROL)
        pile.release(point, CONTROL)
        assert pile.selected() == ["PAR 2", "PAR 6"]
        pile.press(point, CONTROL)
        pile.release(point, CONTROL)
        assert pile.selected() == ["PAR 6"]
        # The second press of two quick ones comes as a double click.
        pile.press(point, CONTROL)
        pile.release(point, CONTROL)
        pile.send(QEvent.Type.MouseButtonDblClick, point, LEFT, LEFT, CONTROL)
        pile.release(point, CONTROL)
        assert pile.selected() == ["PAR 6"]

    def test_ctrl_passes_over_a_dimmed_one(self, pile):
        pile.lamp("PAR 1").layer = pile.lamp("PAR 6").layer = "Ground"
        pile.view.update_from_config()
        pile.view.set_active_layer("Ground")
        pile.click(2.0, -2.0)
        point = pile.at(*HERE)
        pile.press(point, CONTROL)
        pile.release(point, CONTROL)
        assert pile.selected() == ["PAR 1", "PAR 6"]

    def test_the_menu_is_for_the_reached_one_or_the_top_one(
            self, pile, menus):     # noqa: F811
        asked = []
        pile.view.set_orientation_requested.connect(
            lambda items: asked.append([i.fixture_name for i in items]))
        menus.pick = "Set Orientation..."
        right_click(pile, *HERE)
        pile.click(2.0, -2.0)
        pile.click(*HERE)
        pile.click(*HERE)
        right_click(pile, *HERE)
        assert asked == [["PAR 2"], ["PAR 3"]]

    def test_the_wheel_is_for_the_reached_one_or_the_top_one(self, pile):
        wheel(pile)
        assert pile.lamp("PAR 2").z == pytest.approx(6.1)
        pile.click(*HERE)
        pile.click(*HERE)
        wheel(pile)
        assert pile.lamp("PAR 3").z == pytest.approx(4.1)
        assert pile.lamp("PAR 2").z == pytest.approx(6.1)

    def test_the_wheel_keeps_the_lamp_it_began_with(self, pile):
        """Also when that gets below another one by it."""
        height(pile, "PAR 3", 5.8)
        pile.view.update_from_config()
        heights = lambda: [round(pile.lamp(f"PAR {n}").z, 2)   # noqa: E731
                           for n in (1, 2, 3)]
        for _ in range(6):
            wheel(pile, -1)
        assert heights() == [2.0, 5.4, 5.8]
        assert pile.view.rig_undo.stack.count() == 1
        for _ in range(3):
            wheel(pile)
        assert heights() == [2.0, 5.7, 5.8]
        # The mouse was elsewhere: the top one again.
        pile.send(QEvent.Type.MouseMove, pile.at(3.0, 3.0), NONE, NONE)
        wheel(pile)
        assert heights() == [2.0, 5.7, 5.9]
        pile.view.fixtures["PAR 1"].setSelected(True)
        wheel(pile)
        assert heights() == [2.1, 5.7, 5.9]

    def test_the_wheel_leaves_a_lamp_that_is_locked_now(self, pile):
        wheel(pile)
        pile.lamp("PAR 1").layer = "Ground"
        pile.view.update_from_config()
        pile.view.set_active_layer("Ground")
        wheel(pile)
        assert pile.lamp("PAR 1").z == pytest.approx(2.1)
        assert pile.lamp("PAR 2").z == pytest.approx(6.1)

    def test_the_wheel_passes_over_a_dimmed_one(self, pile):
        pile.lamp("PAR 1").layer = "Ground"
        pile.view.update_from_config()
        pile.view.set_active_layer("Ground")
        wheel(pile)
        assert pile.lamp("PAR 1").z == pytest.approx(2.1)
        assert pile.lamp("PAR 2").z == 6.0

    def test_the_wheel_zooms_only_beside_a_lamp(self, pile):
        wheel(pile, modifiers=PLAIN)
        assert pile.view._zoom == 1.0
        for lamp in pile.config.fixtures:
            lamp.layer = "Sky"
        pile.config.stage_layers.append(StageLayer("Sky", 6.0))
        pile.view.update_from_config()
        pile.view.set_active_layer("Ground")
        wheel(pile, modifiers=PLAIN)
        assert pile.view._zoom > 1.0

    def test_a_truss_below_dimmed_lamps_is_reached(self, pile):
        truss = pile.truss(x_m=1.0, y_m=1.0)
        pile.config.stage_layers.append(StageLayer("Sky", 6.0))
        for lamp in pile.config.fixtures:
            lamp.layer = "Sky"
        pile.view.update_from_config()
        pile.view.set_active_layer(truss.layer)
        pile.drag(HERE, (1.0, 2.0))
        assert (truss.x, truss.y) == pytest.approx((1.0, 2.0))
        assert pile.place("PAR 2") == HERE

    def test_a_frame_can_start_on_a_dimmed_lamp(self, pile):
        pile.lamp("PAR 6").layer = "Ground"
        pile.view.update_from_config()
        pile.view.set_active_layer("Ground")
        pile.drag(HERE, (3.0, -3.0))
        assert pile.selected() == ["PAR 6"]
        assert pile.place("PAR 2") == HERE

    def test_the_tooltip_names_all_of_them(self, pile, monkeypatch):
        shown = []
        monkeypatch.setattr(QToolTip, "showText", staticmethod(
            lambda _place, text, *_: shown.append(text)))
        for place in (HERE, (2.0, -2.0)):
            point, viewport = pile.at(*place), pile.view.viewport()
            QApplication.sendEvent(viewport, QHelpEvent(
                QEvent.Type.ToolTip, point, viewport.mapToGlobal(point)))
        assert shown == ["PAR 2 · 6 m · 1 of 3 here\n"
                         "PAR 3 · 4 m · 2 of 3 here\n"
                         "PAR 1 · 2 m · 3 of 3 here", "PAR 6\n1.001 · 0 m"]


class TestWhatIsWritten:
    def test_a_number_and_one_name(self, pile):
        assert picture(pile) == ([("PAR 2", 3)], ["PAR 2"])
        pile.click(*HERE)
        pile.click(*HERE)       # the name of the selected one
        assert picture(pile) == ([("PAR 2", 3)], ["PAR 3"])

    def test_nothing_beside_each_other(self, plan):     # noqa: F811
        """20 cm can be told apart, across the edge of a cell too."""
        for x in (0.0, 0.09, 0.1, 0.19):
            for n, y in enumerate((1.0, 1.0, 1.25)):
                lamp = plan.lamp(f"PAR {n + 1}")
                lamp.x, lamp.y = x + (0.21 if n == 1 else 0.0), y
            plan.view.update_from_config()
            assert picture(plan) == ([], ["PAR 1", "PAR 2", "PAR 3"])
            plan.lamp("PAR 2").x = x + 0.15
            plan.view.update_from_config()
            assert picture(plan)[0] == [("PAR 2", 2)]

    def test_hidden_ones_do_not_count(self, pile):
        pile.config.stage_layers.append(StageLayer("Off", 6.0, visible=False))
        pile.lamp("PAR 2").layer = "Off"
        pile.view.update_from_config()
        assert picture(pile) == ([("PAR 3", 2)], ["PAR 2", "PAR 3"])

    def test_dimmed_ones_are_one_lamp_and_do_not_count(self, pile):
        pile.config.stage_layers.append(StageLayer("Sky", 6.0))
        pile.lamp("PAR 2").layer = pile.lamp("PAR 3").layer = "Sky"
        pile.lamp("PAR 1").layer = "Ground"
        pile.view.update_from_config()
        pile.view.set_active_layer("Ground")
        assert picture(pile) == ([], ["PAR 1"])
        pile.view.set_active_layer("Sky")
        assert picture(pile) == ([("PAR 2", 2)], ["PAR 2"])
        pile.config.stage_layers.append(StageLayer("Empty", 1.0))
        pile.view.set_active_layer("Empty")
        pile.view.grab()
        # On each other they would be as clear as the others.
        assert [item.fixture_name for item in pile.view.fixtures.values()
                if item.left_out] == ["PAR 1", "PAR 3"]

    def test_the_number_is_inside_the_item_and_beside_the_hook(
            self, plan):    # noqa: F811
        for kind in ("PAR", "MH", "BAR"):
            for yaw in range(0, 360, 15):
                item = FixtureItem("X", kind, "#ffffff")
                item.pitch, item.rotation_angle = 90.0, yaw
                for larger in (1.0, 1.7, 5.0):
                    item.count_scale = larger
                    number = item._count_rect(12)
                    assert item.boundingRect().contains(number)
                    assert not number.intersects(item._hook_rect())

    @pytest.mark.parametrize("width", [240, 640, 1000])
    def test_the_number_can_be_read_on_a_small_plan(self, pile, width):
        view = pile.view
        view.resize(width, width * 7 // 10)
        view.grab()
        for zoom in (1.0, 0.5, 6.0):
            view.scale(zoom, zoom)
            view.grab()
            top = view.fixtures["PAR 2"]
            box = view.mapFromScene(top.mapToScene(
                top._count_rect(3))).boundingRect()
            assert box.height() >= FixtureItem.COUNT
            assert top.count_scale == pytest.approx(
                max(1.0, 1 / view.transform().m11()))
        assert view.fixtures["PAR 6"].count_scale == 1.0
