"""Lamps on corners, circles and towers: they hang where the metal is, go
along it, and on a tower keep a height of their own. And the dialogs for the
sizes of trusses.

Stage 7 of docs/stage-setup-plan.md, findings 24 and 49. Straight trusses are
in test_truss_docking.py, test_truss_and_lamps.py and test_stage_arrange.py,
the undo of all of it in tests/e2e/test_stage_undo.py."""

from math import cos, hypot, pi, radians, sin

import pytest
from PyQt6.QtCore import QPoint, QPointF, Qt
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtWidgets import QApplication, QLabel

from config.models import Configuration, StageElement, StageLayer
from gui import stage_arrange, stage_move
from gui.dialogs.element_size_dialog import ElementSizeDialog
from gui.stage_move import on_truss, place_on
from tests.unit.test_stage_arrange import (     # noqa: F401 (fixtures)
    DOWN, LEFT_KEY, RIGHT_KEY, SHIFT, UP, choose, hung_on, places, press,
    said)
from tests.unit.test_stage_group_drag import hold, lit, select
from tests.unit.test_stage_mouse import (       # noqa: F401 (fixtures)
    ALT, Plan, _lamp, menus, plan, right_click)
from utils.stage_element_catalog import height_set
from utils.truss_shape import shape_of

#: Of the centre line of a ring of 3 m.
R = 1.35
C = 0.5 ** 0.5
#: Of a tower at 0/0.5, beside the symbols of lamps on its right half.
RIM = (-0.28, 0.5)


def add(plan, kind, x=0.0, y=0.5, **values):
    element = plan.view.add_stage_element_at(kind, x, y)
    plan.view.stage_element_items[-1].set_geometry(**values)
    return element


def ring(plan, **more):
    return add(plan, "truss-circle", **more)


def corner(plan, **more):
    """Two arms of 3 m, the joint at the back left."""
    return add(plan, "truss-corner", **{"width": 3.0, "depth": 3.0, **more})


def put_on(plan, element, *places_m, z=4.0):
    """PAR 1, PAR 2, ... hang there, without the mouse."""
    for n, (x, y) in enumerate(places_m):
        lamp = plan.lamp(f"PAR {n + 1}")
        lamp.x, lamp.y, lamp.z = x, y, z
        lamp.docked_to, lamp.layer = element.element_id, element.layer
        lamp.z_uses_group_default = False
    plan.view.update_from_config()


def off_the_ring(plan, element, name):
    lamp = plan.lamp(name)
    return abs(hypot(lamp.x - element.x, lamp.y - element.y)
               - (element.width / 2 - 0.15))


def wheel(plan, name, notches=1):
    lamp = plan.lamp(name)
    point = QPointF(plan.at(lamp.x, lamp.y))
    viewport = plan.view.viewport()
    for _ in range(abs(notches)):
        QApplication.sendEvent(viewport, QWheelEvent(
            point, QPointF(viewport.mapToGlobal(point.toPoint())), QPoint(),
            QPoint(0, 120 if notches > 0 else -120),
            Qt.MouseButton.NoButton, SHIFT, Qt.ScrollPhase.NoScrollPhase,
            False))


@pytest.fixture
def fill(monkeypatch):
    """The size dialog is filled like this; ``fill.title`` and ``fill.texts``
    are what it said."""
    class Fill:
        values, ok, title, texts = {}, True, None, ()

    it = Fill()

    def run(dialog):
        it.title = dialog.windowTitle()
        it.texts = [label.text() for label in dialog.findChildren(QLabel)]
        for name, value in it.values.items():
            field = getattr(dialog, name if name == "arms_differ"
                            else f"{name}_field")
            (field.setChecked if isinstance(value, bool)
             else field.setValue)(value)
        return dialog.DialogCode(int(it.ok))
    monkeypatch.setattr(ElementSizeDialog, "exec", run)
    return it


class TestCatching:
    @pytest.mark.parametrize("kind, start, goal", [
        ("truss-circle", (1.0, 1.5), (R * C, 0.5 + R * C)),
        ("truss-circle", (0.0, 2.0), (0.0, 1.85)),
        ("truss-corner", (0.0, 2.0), (0.0, 1.85)),
        ("truss-corner", (-1.5, 0.0), (-1.35, 0.0)),
        # Outside the joint, and beyond the end of an arm.
        ("truss-corner", (-1.6, 2.2), (-1.35, 1.85)),
        ("truss-corner", (1.7, 1.9), (1.5, 1.85)),
        ("truss-tower", (0.1, 0.6), (0.1, 0.6)),
        ("truss-tower", (0.4, 0.5), (0.25, 0.5))])
    def test_it_goes_to_the_nearest_metal(self, plan, kind, start, goal):
        plan.view.set_snap_to_grid(False)
        size = {} if kind == "truss-tower" else {"width": 3.0, "depth": 3.0}
        element = add(plan, kind, **size)
        plan.drag((-3.0, -2.0), start)
        lamp = plan.lamp("PAR 1")
        assert lamp.docked_to == element.element_id
        # The hand is on whole pixels.
        assert (lamp.x, lamp.y) == pytest.approx(goal, abs=0.02)

    @pytest.mark.parametrize("kind", ["truss-circle", "truss-corner"])
    @pytest.mark.parametrize("rotation", [0, 45, 90, 200])
    def test_not_in_the_empty_middle_or_corner(self, plan, kind, rotation):
        """The middle of the box: 1.35 m from the ring and from both arms."""
        add(plan, kind, width=3.0, depth=3.0, rotation=rotation)
        hold(plan, (-3.0, -2.0), (0.0, 0.5))
        assert lit(plan) == []
        plan.release(plan.at(0.0, 0.5))
        assert hung_on(plan)[0] == ""
        assert (plan.place("PAR 1"), plan.lamp("PAR 1").z) == ((0, .5), 0)

    def test_a_turned_corner(self, plan):
        """By 90 degrees the joint is at the back right: metal there, none
        at the front left."""
        corner(plan, rotation=90.0)
        plan.drag((-3.0, -2.0), (1.5, 1.0))
        plan.drag((-2.0, -2.0), (-1.0, -0.5))
        assert hung_on(plan)[:2] == ["Truss 1", ""]
        assert plan.place("PAR 1") == (1.35, 1.0)

    def test_pulled_from_the_ring_into_its_middle(self, plan):
        element = ring(plan)
        put_on(plan, element, (0.0, 0.5 + R))
        plan.drag((0.0, 0.5 + R), (0.0, 0.5))
        lamp = plan.lamp("PAR 1")
        assert (lamp.docked_to, lamp.layer, lamp.z) == ("", "", 4.0)

    def test_several_on_a_ring(self, plan):
        element = ring(plan, y=-0.5)
        select(plan, "PAR 3", "PAR 4", "PAR 5")
        plan.drag((0.0, -2.0), (0.0, -1.5))
        assert hung_on(plan)[2:5] == ["Truss 1"] * 3
        assert all(off_the_ring(plan, element, f"PAR {n}") < 1e-6
                   for n in (3, 4, 5))

    def test_a_truss_before_the_tower_it_lies_on(self, plan):
        """The goal post: on the line the truss counts, beside it the
        tower. The tower was placed last and is on top."""
        plan.view.set_snap_to_grid(False)
        plan.truss(0.0, 0.5, 4.0)
        add(plan, "truss-tower", x=2.0)
        plan.drag((-3.0, -2.0), (1.9, 0.5))
        plan.drag((-2.0, -2.0), (1.9, 0.7))
        assert hung_on(plan)[:2] == ["Truss 1", "Truss 2"]

    @staticmethod
    def goal_post(plan, rotation=0.0):
        """A truss of 4 m, a tower at each end of it."""
        plan.view.set_snap_to_grid(False)
        plan.truss(0.0, 0.5, 4.0, rotation)
        for side in (-1.75, 1.75):
            add(plan, "truss-tower", x=side * cos(radians(rotation)),
                y=0.5 - side * sin(radians(rotation)), rotation=rotation)

    @pytest.mark.parametrize("rotation", [0.0, 30.0])
    @pytest.mark.parametrize("aside", [0.004, 0.01, 0.05, 0.14, -0.14])
    def test_over_the_metal_of_the_truss_it_counts(self, plan, rotation,
                                                   aside):
        """Not only on its centre line: a pixel of the hand is 12 mm."""
        self.goal_post(plan, rotation)
        truss = plan.view.stage_element_items[0]
        stage_move.put(plan.view, {plan.view.fixtures["PAR 1"]:
                                   place_on(truss, 1.8, aside)})
        assert hung_on(plan)[0] == "Truss 1"
        assert plan.lamp("PAR 1").z == 4.0

    @pytest.mark.parametrize("aside", [0.056, 0.2])
    def test_a_row_ends_on_one_line(self, plan, aside):
        """At 20 cm the outer ones are over the towers and beside the metal
        of the truss."""
        self.goal_post(plan)
        for n in range(5):
            plan.config.fixtures[n].x = -1.8 + 0.9 * n
        plan.view.update_from_config()
        select(plan, *[f"PAR {n}" for n in range(1, 6)])
        plan.drag((0.0, -2.0), (0.0, 0.5 + aside))
        assert hung_on(plan)[:5] == ["Truss 1"] * 5
        assert {(round(f.y, 6), f.z) for f in plan.config.fixtures[:5]} == {
            (0.5, 4.0)}

    def test_beyond_the_end_of_the_truss_the_tower_counts(self, plan):
        plan.view.set_snap_to_grid(False)
        plan.truss(0.0, 0.5, 4.0)
        add(plan, "truss-tower", x=2.0)
        plan.drag((-3.0, -2.0), (2.15, 0.5))
        assert hung_on(plan)[0] == "Truss 2"

    def test_what_hangs_stays_on_its_own_one(self, plan):
        """Slid along the truss over the tower, and moved on the tower
        below the truss."""
        self.goal_post(plan)
        put_on(plan, plan.config.stage_elements[0], (0.0, 0.5))
        tower = plan.config.stage_elements[2]
        lamp = plan.lamp("PAR 2")
        lamp.x, lamp.y, lamp.z = 1.9, 0.5, 1.0
        lamp.docked_to, lamp.layer = tower.element_id, tower.layer
        plan.view.update_from_config()
        plan.drag((1.9, 0.5), (1.6, 0.52))
        plan.drag((0.0, 0.5), (1.75, 0.52))
        assert hung_on(plan)[:2] == ["Truss 1", "Truss 3"]
        assert plan.lamp("PAR 2").z == 1.0

    def test_outside_the_joint_several_do_not_end_on_one_point(self, plan):
        names = "PAR 1", "PAR 2", "PAR 3"
        plan.view.set_snap_to_grid(False)
        corner(plan)
        for name, place in zip(names, ((-1.75, -2.0), (-1.4, -2.0),
                                       (-1.4, -2.35))):
            lamp = plan.lamp(name)
            lamp.x, lamp.y = place
        plan.view.update_from_config()
        select(plan, *names)
        plan.drag((-1.75, -2.0), (-1.75, 2.25))
        assert len(set(places(plan, *names))) == 3

    def test_along_an_arm_the_one_at_the_joint_hangs_too(self, plan):
        plan.view.set_snap_to_grid(False)
        corner(plan)
        for n in range(3):
            plan.config.fixtures[n].x = -1.45 + n * 0.9
        plan.view.update_from_config()
        select(plan, "PAR 1", "PAR 2", "PAR 3")
        plan.drag((-1.45, -2.0), (-1.45, 1.92))
        assert hung_on(plan)[:3] == ["Truss 1"] * 3


class TestAnOldProject:
    """Lamps that count as hung on a ring or corner, but are not on it."""

    @pytest.fixture
    def old(self, plan, tmp_path):
        element = ring(plan)
        put_on(plan, element, (0.0, 0.5), (0.4, 0.3), (0.0, 0.5 + R))
        path = str(tmp_path / "old.lms")
        plan.config.save(path)
        plan.config = Configuration.load(path)
        plan.view.set_config(plan.config)
        return plan

    def test_opening_and_saving_moves_nothing(self, old, tmp_path):
        old.view.save_positions_to_config()
        path = str(tmp_path / "again.lms")
        old.config.save(path)
        lamps = Configuration.load(path).fixtures
        assert [(f.x, f.y) for f in lamps[:3]] == [
            (0.0, 0.5), (0.4, 0.3), (0.0, 0.5 + R)]
        assert all(f.docked_to for f in lamps[:3])

    def test_a_click_and_the_neighbours_move_nothing(self, old):
        old.click(0.4, 0.3)
        old.drag((0.0, 0.5 + R), (1.0, 1.5))
        assert places(old, "PAR 1", "PAR 2") == [(0.0, 0.5), (0.4, 0.3)]
        assert hung_on(old)[:3] == ["Truss 1"] * 3

    def test_they_go_with_the_truss(self, old):
        old.drag((-R, 0.5), (-R + 1.0, 0.5))
        assert places(old, "PAR 1", "PAR 2") == [(1.0, 0.5), (1.4, 0.3)]

    def test_really_moved_one_comes_off_or_goes_to_the_metal(self, old):
        old.view.set_snap_to_grid(False)
        old.drag((0.4, 0.3), (0.5, 0.0))
        old.drag((0.0, 0.5), (0.0, 1.7))
        assert hung_on(old)[:2] == ["Truss 1", ""]
        assert old.place("PAR 1") == (0.0, 1.85)

    def test_another_size_leaves_them_while_it_is_around_them(
            self, old, menus, fill):
        menus.pick, fill.values = "Diameter...", {"width": 2.0}
        right_click(old, -R, 0.5)
        assert places(old, "PAR 1", "PAR 2", "PAR 3") == [
            (0.0, 0.5), (0.4, 0.3), (0.0, 1.35)]


class TestArrowKeysOnMetal:
    def test_around_a_ring_to_its_side_and_no_further(self, plan, said):
        element = ring(plan)
        put_on(plan, element, (0.0, 0.5 + R))
        select(plan, "PAR 1")
        press(plan, RIGHT_KEY)
        lamp = plan.lamp("PAR 1")
        assert lamp.x > 0.45 and off_the_ring(plan, element, "PAR 1") < 1e-6
        press(plan, *[RIGHT_KEY] * 3)
        assert not said
        press(plan, *[RIGHT_KEY] * 3)       # it is there, and does not swing
        assert plan.place("PAR 1") == (1.35, 0.5) and said
        press(plan, *[DOWN] * 9)
        assert plan.place("PAR 1") == (0.0, -0.85)
        assert hung_on(plan)[0] == "Truss 1"

    @pytest.mark.parametrize("key, x, y", [
        (RIGHT_KEY, 1, 0), (LEFT_KEY, -1, 0), (UP, 0, 1), (DOWN, 0, -1)])
    @pytest.mark.parametrize("rotation", [0, 45, 270])
    def test_in_the_direction_that_was_pressed(self, plan, key, x, y,
                                               rotation):
        element = ring(plan, rotation=rotation)
        put_on(plan, element, (R * C, 0.5 + R * C))
        select(plan, "PAR 1")
        press(plan, *[key] * 9)
        assert plan.place("PAR 1") == pytest.approx(
            (R * x, 0.5 + R * y), abs=0.011)

    def test_several_on_a_ring_keep_their_distances(self, plan):
        element = ring(plan)
        put_on(plan, element, (-R * C, 0.5 + R * C), (R * C, 0.5 + R * C))
        select(plan, "PAR 1", "PAR 2")
        press(plan, *[RIGHT_KEY] * 9)       # their middle at the right
        assert places(plan, "PAR 1", "PAR 2") == [
            (round(R * C, 2), round(0.5 + R * C, 2)),
            (round(R * C, 2), round(0.5 - R * C, 2))]

    def test_all_around_a_ring_they_stay(self, plan, said):
        put_on(plan, ring(plan), (R, 0.5), (-R, 0.5))
        select(plan, "PAR 1", "PAR 2")
        press(plan, UP)
        assert places(plan, "PAR 1", "PAR 2") == [(R, 0.5), (-R, 0.5)]
        assert said

    def test_around_the_joint_of_a_corner(self, plan):
        put_on(plan, corner(plan), (-1.35, 1.0))
        select(plan, "PAR 1")
        press(plan, RIGHT_KEY)              # across the arm
        assert plan.place("PAR 1") == (-1.35, 1.0)
        press(plan, UP, UP, UP)
        assert plan.place("PAR 1") == (-1.35, 1.85)
        press(plan, RIGHT_KEY)
        assert plan.place("PAR 1") == (-0.85, 1.85)
        press(plan, *[RIGHT_KEY] * 9)
        assert plan.place("PAR 1") == (1.5, 1.85)

    def test_over_the_joint_when_both_arms_run_that_way(self, plan):
        """Turned by 45 degrees the joint is at the back, one arm to each
        side."""
        element = corner(plan, rotation=45.0)
        put_on(plan, element, (0.0, 0.5))
        select(plan, "PAR 1")
        plan.view.set_snap_to_grid(False)
        plan.drag((0.0, 0.5), (-1.0, 1.4))
        assert hung_on(plan)[0] == "Truss 1"
        press(plan, *[RIGHT_KEY] * 20)
        end = plan.lamp("PAR 1")
        assert end.x == pytest.approx(2.01, abs=0.02)
        assert end.y == pytest.approx(0.39, abs=0.02)

    def test_one_on_each_arm_stay(self, plan, said):
        put_on(plan, corner(plan), (0.0, 1.85), (-1.35, 0.0))
        select(plan, "PAR 1", "PAR 2")
        press(plan, RIGHT_KEY)
        assert places(plan, "PAR 1", "PAR 2") == [(0.0, 1.85), (-1.35, 0.0)]
        assert said

    def test_on_a_tower_up_to_the_edge(self, plan, said):
        put_on(plan, add(plan, "truss-tower"), (0.0, 0.5), (0.2, 0.5))
        select(plan, "PAR 1", "PAR 2")
        press(plan, RIGHT_KEY)
        assert places(plan, "PAR 1", "PAR 2") == [(0.05, 0.5), (0.25, 0.5)]
        assert not said
        press(plan, UP)
        assert places(plan, "PAR 1", "PAR 2") == [(0.05, 0.75), (0.25, 0.75)]
        assert hung_on(plan)[:2] == ["Truss 1"] * 2


class TestTypedPlaces:
    def type(self, plan, axis, value, *names):
        from gui import stage_arrange
        select(plan, *names)
        stage_arrange.set_place(
            plan.view, plan.view.get_selected_fixtures(), axis, value)

    def test_the_point_of_the_ring_with_that_x(self, plan):
        element = ring(plan)
        put_on(plan, element, (0.0, 0.5 + R), (0.0, 0.5 - R))
        self.type(plan, "x", 1.0, "PAR 1")
        self.type(plan, "x", 1.0, "PAR 2")
        aside = (R * R - 1.0) ** 0.5
        assert places(plan, "PAR 1", "PAR 2") == [
            (1.0, round(0.5 + aside, 2)), (1.0, round(0.5 - aside, 2))]
        self.type(plan, "x", 3.0, "PAR 1")
        assert plan.place("PAR 1")[0] == 3.0 and hung_on(plan)[0] == ""

    @pytest.mark.parametrize("axis, sign", [
        ("x", 1), ("x", -1), ("y", 1), ("y", -1)])
    def test_a_little_beyond_the_ring_it_is_its_side(self, plan, said, axis,
                                                     sign):
        """Half the diameter is the number to type; the line of the lamps is
        15 cm further in."""
        element = ring(plan, rotation=30.0)
        middle = 0.0 if axis == "x" else 0.5
        for beyond in (1.36, 1.5, 1.79):
            put_on(plan, element, (R * C, 0.5 + R * C))
            self.type(plan, axis, middle + sign * beyond, "PAR 1")
            assert hung_on(plan)[0] == "Truss 1"
            side = (sign * R, 0.5) if axis == "x" else (0.0, 0.5 + sign * R)
            assert plan.place("PAR 1") == pytest.approx(side, abs=0.006)
        assert not said
        self.type(plan, axis, middle + sign * 1.6, "PAR 1")
        assert said         # it is there already
        self.type(plan, axis, middle + sign * 1.82, "PAR 1")
        assert hung_on(plan)[0] == ""

    def test_along_the_arm_of_a_corner(self, plan):
        put_on(plan, corner(plan), (0.0, 1.85), (-1.35, 1.0))
        self.type(plan, "x", 1.0, "PAR 1")
        self.type(plan, "y", -0.5, "PAR 2")
        assert places(plan, "PAR 1", "PAR 2") == [(1.0, 1.85), (-1.35, -0.5)]
        assert hung_on(plan)[:2] == ["Truss 1"] * 2

    def test_on_a_tower(self, plan):
        put_on(plan, add(plan, "truss-tower"), (0.0, 0.5), z=2.0)
        self.type(plan, "x", 0.1, "PAR 1")
        assert (plan.place("PAR 1"), plan.lamp("PAR 1").z) == ((.1, .5), 2.0)
        assert hung_on(plan)[0] == "Truss 1"


class TestSpreading:
    def spread(self, plan, menus, *names, entry="Spread along Truss 1"):
        select(plan, *names)
        choose(plan, menus, names[0], entry)

    @pytest.mark.parametrize("rotation", [0, 45, 90])
    def test_around_a_ring_without_a_doubled_end(self, plan, menus, rotation):
        """One at the back, the others clockwise in their order."""
        ring(plan, rotation=rotation)
        self.spread(plan, menus, *[f"PAR {n}" for n in range(1, 5)])
        assert places(plan)[:4] == [
            (0.0, 1.85), (1.35, 0.5), (0.0, -0.85), (-1.35, 0.5)]
        assert hung_on(plan)[:4] == ["Truss 1"] * 4
        # Once more nothing moves.
        self.spread(plan, menus, *[f"PAR {n}" for n in range(1, 5)])
        assert places(plan)[:4] == [
            (0.0, 1.85), (1.35, 0.5), (0.0, -0.85), (-1.35, 0.5)]

    def test_those_that_hang_keep_their_order(self, plan, menus):
        put_on(plan, ring(plan), (-0.1, 1.846), (1.35, 0.4), (1.0, 1.4))
        self.spread(plan, menus, "PAR 1", "PAR 2", "PAR 3")
        assert plan.place("PAR 1") == (0.0, 1.85)
        assert plan.lamp("PAR 3").x > 0 > plan.lamp("PAR 2").x

    def test_from_the_menu_of_the_ring(self, plan, menus):
        put_on(plan, ring(plan), (0.0, 1.85), (0.5, 1.75))
        menus.pick = "Spread fixtures evenly"
        right_click(plan, -R, 0.5)
        assert places(plan, "PAR 1", "PAR 2") == [(0.0, 1.85), (0.0, -0.85)]

    def test_over_both_arms(self, plan, menus):
        """5.7 m of metal, three lamps: 0.95, 2.85 and 4.75 m along it. The
        middle one is on the joint; the left one of a row goes to the
        front."""
        corner(plan)
        self.spread(plan, menus, "PAR 1", "PAR 2", "PAR 3")
        assert places(plan, "PAR 1", "PAR 2", "PAR 3") == [
            (-1.35, -0.05), (-1.35, 1.85), (0.55, 1.85)]

    @pytest.mark.parametrize("width, depth, rotation, ways", [
        (4.0, 2.0, 0.0, (2.99, 3.91, 4.53, 5.65)),
        (4.0, 2.0, 180.0, (4.25, 4.58, 4.79, 5.17)),
        (2.0, 5.0, 135.0, (0.02, 0.81, 1.35, 1.71))])
    def test_on_unequal_arms_those_that_hang_keep_their_order(
            self, plan, width, depth, rotation, ways):
        element = corner(plan, width=width, depth=depth, rotation=rotation)
        shape = shape_of(element)
        item = plan.view.stage_element_items[-1]
        put_on(plan, element, *[plan.view.pixels_to_meters(p.x(), p.y())
                                for p in (place_on(item, *shape.at(way))
                                          for way in ways)])
        item = plan.view.stage_element_items[-1]
        lamps = [plan.view.fixtures[f"PAR {n}"] for n in range(1, 5)]
        stage_arrange.spread_along(plan.view, item, lamps)
        now = [shape.along(*on_truss(item, lamp.pos())) for lamp in lamps]
        assert now == pytest.approx(
            [shape.length * (n + 0.5) / 4 for n in range(4)], abs=0.01)

    def test_around_those_that_stay(self, plan, menus, said):
        element = ring(plan)
        put_on(plan, element, (0.0, 1.85))
        self.spread(plan, menus, "PAR 2", "PAR 3")
        lamps = [plan.lamp(f"PAR {n}") for n in (1, 2, 3)]
        assert plan.place("PAR 1") == (0.0, 1.85)
        assert min(hypot(a.x - b.x, a.y - b.y) for a in lamps for b in lamps
                   if a is not b) > 1.0
        assert not said

    def test_not_enough_room_counts_the_metal(self, plan, menus, said):
        ring(plan, width=0.8, depth=0.8)
        self.spread(plan, menus, *[f"PAR {n}" for n in range(1, 7)])
        length = pi * (0.8 - 0.8 / 3)
        assert said == ["Not enough room on Truss 1: 6 fixtures need 1.8 m, "
                        f"it has {round(length, 2):g} m."]

    def test_evenly_between_the_outer_ones(self, plan, menus):
        """The widest gap of the ring stays open."""
        put_on(plan, ring(plan), (-R, 0.5), (-R * 0.9949, 0.5 + R * 0.1),
               (R, 0.5))
        self.spread(plan, menus, "PAR 1", "PAR 2", "PAR 3",
                    entry="Spread evenly")
        assert places(plan, "PAR 1", "PAR 2", "PAR 3") == [
            (-1.35, 0.5), (0.0, 1.85), (1.35, 0.5)]

    def test_no_tower_is_offered(self, plan, menus):
        put_on(plan, add(plan, "truss-tower"), (0.1, 0.5), (0.2, 0.5))
        right_click(plan, *RIM)
        assert "Spread fixtures evenly" not in menus[-1]
        assert "Truss Height..." not in menus[-1]
        assert "Tower Size..." in menus[-1]


class TestATower:
    @pytest.fixture
    def tower(self, plan):
        return add(plan, "truss-tower")

    @pytest.mark.parametrize("before, after", [
        (0.0, 0.0), (2.5, 2.5), (4.0, 4.0), (6.0, 4.0), (-0.5, 0.0)])
    def test_a_lamp_keeps_its_height(self, plan, tower, before, after):
        plan.view.fixtures["PAR 1"].z_height = before
        plan.view.save_positions_to_config()
        said = []
        plan.view.drag_note.connect(said.append)
        plan.drag((-3.0, -2.0), (0.0, 0.5))
        lamp = plan.lamp("PAR 1")
        assert (lamp.z, lamp.docked_to) == (after, tower.element_id)
        assert not lamp.z_uses_group_default
        assert f"Hangs on Truss 1 at {after:g} m" in said

    def test_several_at_their_own_heights(self, plan, tower):
        put_on(plan, tower, (0.0, 0.5), z=1.0)
        plan.lamp("PAR 2").z = 3.0
        plan.view.update_from_config()
        plan.view.set_snap_to_grid(False)
        plan.drag((-2.0, -2.0), (0.2, 0.5))
        assert [plan.lamp(f"PAR {n}").z for n in (1, 2)] == [1.0, 3.0]
        assert hung_on(plan)[:2] == ["Truss 1"] * 2

    def test_the_wheel_stays_between_floor_and_top(self, plan, tower, said):
        put_on(plan, tower, (0.0, 0.5), z=3.85)
        wheel(plan, "PAR 1")
        assert plan.lamp("PAR 1").z == pytest.approx(3.95)
        assert not said
        wheel(plan, "PAR 1", 2)
        assert plan.lamp("PAR 1").z == 4.0
        assert said[-1] == "Truss 1 is 4 m high."
        wheel(plan, "PAR 1", -50)
        assert plan.lamp("PAR 1").z == 0.0
        assert hung_on(plan)[0] == "Truss 1"

    def test_the_wheel_over_several(self, plan, tower):
        put_on(plan, tower, (0.0, 0.5), z=3.95)
        select(plan, "PAR 1", "PAR 6")
        wheel(plan, "PAR 1")
        assert (plan.lamp("PAR 1").z, plan.lamp("PAR 6").z) == (4.0, 0.1)

    def test_a_lower_one_brings_them_down(self, plan, tower, menus, fill,
                                          said):
        put_on(plan, tower, (0.1, 0.5), (0.2, 0.5), (0.2, 0.3), z=4.0)
        plan.lamp("PAR 1").z, plan.lamp("PAR 2").z = 1.0, 2.0
        plan.view.update_from_config()
        menus.pick, fill.values = "Tower Size...", {"height": 2.0}
        right_click(plan, *RIM)
        assert [plan.lamp(f"PAR {n}").z for n in (1, 2, 3)] == [1, 2, 2]
        assert said == ["1 fixture(s) on Truss 1 moved down to its top."]
        assert plan.config.get_stage_layer("Truss 1").z_height == 2.0
        fill.values = {"height": 6.0}
        menus.pick = "Tower Size..."
        right_click(plan, *RIM)
        assert tower.z_height == 6.0 and len(said) == 1
        assert [plan.lamp(f"PAR {n}").z for n in (1, 2, 3)] == [1, 2, 2]

    def test_it_can_be_grabbed_below_a_lamp_in_its_middle(self, plan, tower):
        put_on(plan, tower, (0.0, 0.5))
        assert plan.hit(0.0, 0.5) == "PAR 1"
        for x, y in ((-0.38, 0.5), (0.38, 0.5), (0.0, 0.12), (0.0, 0.88)):
            assert plan.hit(x, y) == "truss-tower"

    def test_its_layer_chosen_again_keeps_the_height(self, plan, tower):
        put_on(plan, tower, (0.0, 0.5), z=1.5)
        select(plan, "PAR 1")
        plan.view.assign_selected_to_layer("Truss 1")
        assert plan.lamp("PAR 1").z == 1.5 and hung_on(plan)[0] == "Truss 1"
        plan.view.assign_selected_to_layer("Ground")
        assert plan.lamp("PAR 1").z == 0.0 and hung_on(plan)[0] == ""

    def test_a_copy_has_the_height_of_its_original(self, plan, tower):
        from gui import stage_arrange
        put_on(plan, tower, (0.0, 0.5), z=1.5)
        copy, = stage_arrange.duplicate(
            plan.view, [plan.view.fixtures["PAR 1"]], 1, 0.2, 0.0)
        assert (copy.z, copy.docked_to) == (1.5, tower.element_id)

    def test_a_layer_on_the_floor_leaves_it_its_height(self, qapp):
        """At 0 m it would hold no lamp above the floor."""
        from gui.tabs.stage_tab import StageTab
        config = Configuration(stage_layers=[StageLayer("L", 4.0)])
        config.stage_elements = [StageElement(
            "truss-tower", layer="L", element_id="t", z_height=4.0)]
        tab = StageTab(config, parent=None)
        try:
            tab._change_layer(config.stage_layers[0], "L", 0.0)
            assert config.stage_elements[0].z_height == 4.0
            tab._change_layer(config.stage_layers[0], "L", 4.0)
            tab._change_layer(config.stage_layers[0], "L", 3.0)
            assert config.stage_elements[0].z_height == 3.0
        finally:
            tab.deleteLater()

    def test_another_angle_leaves_a_lamp_above_the_top(self, qapp):
        """The dialog writes angle and height; only a new height counts."""
        from gui.tabs.stage_tab import StageTab
        config = Configuration(fixtures=[_lamp("PAR 1", 0.0, 0.5)])
        lamp, = config.fixtures
        config.stage_elements = [StageElement(
            "truss-tower", y=0.5, label="T", element_id="t", z_height=4.0)]
        lamp.docked_to, lamp.z, lamp.z_uses_group_default = "t", 6.0, False
        tab = StageTab(config, parent=None)
        try:
            tab.stage_view.set_config(config)
            item = tab.stage_view.fixtures["PAR 1"]
            values = {"mounting": "custom", "yaw": 45.0, "pitch": 0.0,
                      "roll": 0.0, "z_height": 6.0}
            tab._apply_orientation_to_fixtures([item], values)
            assert (lamp.yaw, lamp.z) == (45.0, 6.0)
            tab._apply_orientation_to_fixtures([item], {
                **values, "z_height": 5.0})
            assert lamp.z == 4.0
        finally:
            tab.deleteLater()

    def test_so_does_the_pre_flight(self):
        config = Configuration(fixtures=[_lamp("PAR 1", 0.0, 0.5)])
        lamp, = config.fixtures
        config.stage_elements = [StageElement(
            "truss-tower", element_id="t", z_height=4.0)]
        lamp.docked_to = "t"
        assert height_set(config, lamp, 6.0, 6.0) == 6.0
        assert height_set(config, lamp, 6.0, 5.0) == 4.0
        lamp.docked_to = ""
        assert height_set(config, lamp, 6.0, 5.0) == 5.0

    def test_an_old_lamp_above_the_top_stays_there(self, plan, tower):
        put_on(plan, tower, (0.0, 0.5), z=7.0)
        plan.view.save_positions_to_config()
        plan.view.set_truss_height(tower, 5.0)
        assert plan.lamp("PAR 1").z == 7.0

    def test_the_heights_on_the_plot(self, plan, tower, monkeypatch):
        from PyQt6.QtGui import QPainter
        from gui.stage_plot import StagePlotRenderer
        put_on(plan, tower, (0.0, 0.5), z=1.5)
        texts, draw = [], QPainter.drawText

        def spy(painter, *args):
            texts.append(args[-1])
            return draw(painter, *args)
        monkeypatch.setattr(QPainter, "drawText", spy)
        renderer = StagePlotRenderer(plan.config)
        monkeypatch.setattr(renderer, "_save", lambda *a: None)
        renderer.render("x.png", dpi=60)
        assert "Truss 1 · Top 4 m" in texts
        assert any("H 1.5 m" in str(text) for text in texts)


class TestSizes:
    def edit(self, plan, menus, fill, entry, at, ok=True, **values):
        menus.pick, fill.values, fill.ok = entry, values, ok
        right_click(plan, *at)

    def test_the_arms_of_a_corner_keep_the_joint(self, plan, menus, fill,
                                                 said):
        element = corner(plan)
        put_on(plan, element, (0.0, 1.85), (1.4, 1.85), (-1.35, 0.5))
        self.edit(plan, menus, fill, "Arm Length...", (-0.5, 1.85), width=2.0)
        assert fill.title == "Arm Length"
        assert (element.width, element.depth) == (2.0, 2.0)
        assert (element.x, element.y) == pytest.approx((-0.5, 1.0))
        assert places(plan, "PAR 1", "PAR 2", "PAR 3") == [
            (0.0, 1.85), (0.5, 1.85), (-1.35, 0.5)]
        assert said == ["1 fixture(s) moved to the end of the truss."]

    def test_arms_of_different_length(self, plan, menus, fill):
        element = corner(plan, depth=2.0)
        put_on(plan, element, (0.0, 1.35))
        self.edit(plan, menus, fill, "Arm Length...", (0.8, 1.35), width=4.0)
        assert (element.width, element.depth) == (4.0, 2.0)
        assert plan.place("PAR 1") == (0.0, 1.35)
        self.edit(plan, menus, fill, "Arm Length...", (0.8, 1.35),
                  arms_differ=False)
        assert (element.width, element.depth) == (4.0, 4.0)

    @pytest.mark.parametrize("diameter", [2.0, 5.0])
    def test_the_lamps_go_with_a_ring(self, plan, menus, fill, said,
                                      diameter):
        element = ring(plan)
        put_on(plan, element, (0.0, 1.85), (R * C, 0.5 + R * C))
        self.edit(plan, menus, fill, "Diameter...", (-R, 0.5), width=diameter)
        assert (element.width, element.depth) == (diameter, diameter)
        r = diameter / 2 - 0.15
        assert places(plan, "PAR 1", "PAR 2") == [
            (0.0, round(0.5 + r, 2)),
            (round(r * C, 2), round(0.5 + r * C, 2))]
        assert not said

    def test_ok_without_a_change_moves_nothing(self, plan, menus, fill):
        """Lamps of an old project, 10 cm beside the line of the ring; with
        another size they stay as far beside it."""
        put_on(plan, ring(plan), (0.0, 1.95), (1.25, 0.5))
        self.edit(plan, menus, fill, "Diameter...", (-R, 0.5))
        assert places(plan, "PAR 1", "PAR 2") == [(0.0, 1.95), (1.25, 0.5)]
        self.edit(plan, menus, fill, "Diameter...", (-R, 0.5), width=5.0)
        assert places(plan, "PAR 1", "PAR 2") == [(0.0, 2.95), (2.25, 0.5)]

    def test_the_fields_do_not_hide_the_size_of_the_dialog(self, qapp):
        for kind in ("riser", "truss-tower"):
            dialog = ElementSizeDialog(StageElement(kind))
            assert dialog.width() > 0 and dialog.height() > 0
            dialog.deleteLater()

    def test_an_oval_stays_one_until_it_is_edited(self, plan, menus, fill,
                                                  tmp_path):
        element = ring(plan, depth=2.0)
        plan.config.save(str(tmp_path / "a.lms"))
        loaded = Configuration.load(str(tmp_path / "a.lms"))
        assert loaded.stage_elements[0].depth == 2.0
        self.edit(plan, menus, fill, "Diameter...", (-R, 0.5), ok=False)
        assert "This circle is an oval of 3 x 2 m. OK makes it round." \
            in fill.texts
        assert element.depth == 2.0
        self.edit(plan, menus, fill, "Diameter...", (-R, 0.5))
        assert (element.width, element.depth) == (3.0, 3.0)
        self.edit(plan, menus, fill, "Diameter...", (-R, 0.5))
        assert not any("oval" in text for text in fill.texts)

    def test_a_smaller_tower_keeps_its_lamps_on_it(self, plan, menus, fill,
                                                   said):
        put_on(plan, add(plan, "truss-tower"), (0.1, 0.5), (0.25, 0.5))
        self.edit(plan, menus, fill, "Tower Size...", RIM, width=0.3)
        assert places(plan, "PAR 1", "PAR 2") == [(0.1, 0.5), (0.15, 0.5)]
        assert said == ["1 fixture(s) moved onto the truss."]

    def test_a_number_that_is_not_touched_stays(self, qapp):
        element = StageElement("riser", width=1.2345, depth=2.0)
        dialog = ElementSizeDialog(element)
        dialog.depth_field.setValue(3.0)
        assert dialog.size() == (1.2345, 3.0, None)
        dialog.deleteLater()

    @pytest.mark.parametrize("kind, labels", [
        ("truss-straight", ["Length:"]),
        ("truss-corner", ["Arm length:", "Second arm:"]),
        ("truss-circle", ["Diameter:"]),
        ("truss-tower", ["Profile:", "Height:"]),
        ("backdrop", ["Width:", "Depth:"])])
    def test_the_words(self, qapp, kind, labels):
        dialog = ElementSizeDialog(StageElement(kind))
        assert [x.text() for x in dialog.findChildren(QLabel)] == labels
        dialog.deleteLater()
