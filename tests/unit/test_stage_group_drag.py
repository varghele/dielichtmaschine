"""Dragging several things on the plan of the Stage tab, and what shows
where a lamp will hang (stage 6 of docs/stage-setup-plan.md, findings 14, 15
and 23; gui/stage_move.py). Real mouse and key events go to the plan."""

import random

import pytest
from PyQt6.QtCore import QEvent, QLineF, QPoint, QPointF, Qt
from PyQt6.QtGui import QImage, QPainter, QTransform
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMenu

from config.models import Configuration, StageLayer
from tests.unit.test_stage_mouse import (     # noqa: F401 (plan)
    ALT, LEFT, NONE, _lamp, plan)


def select(plan, *names):
    plan.view.scene.clearSelection()
    for item in (*plan.view.fixtures.values(), *plan.view.spots.values(),
                 *plan.view.stage_element_items):
        name = getattr(item, "fixture_name", None) or getattr(
            item, "name", None) or item.element.label or item.element.kind
        if name in names:
            item.setSelected(True)


def hold(plan, *way):
    """Press at the first place and go to the others, without letting go."""
    points = [plan.at(*place) for place in way]
    plan.press(points[0])
    for start, end in zip(points, points[1:]):
        for n in range(1, 9):
            plan.move(start + (end - start) * n / 8)
    return points[-1]


def lit(plan):
    return [item.element.label for item in plan.view.stage_element_items
            if item._catching]


def whole(plan):
    return [(o.x, o.y) for o in (*plan.config.fixtures,
                                 *plan.config.spots.values(),
                                 *plan.config.stage_elements)]


@pytest.fixture
def notes(plan):    # noqa: F811
    seen = [""]
    plan.view.drag_note.connect(seen.append)
    return seen


class TestTheWholeSelectionMoves:
    @pytest.mark.parametrize("snap", [True, False])
    def test_by_one_distance(self, plan, snap):
        """Only the grabbed one goes to the grid; the others may be off
        it and stay so."""
        plan.view.set_snap_to_grid(snap)
        plan.lamp("PAR 2").x, plan.lamp("PAR 2").y = -1.87, -1.61
        plan.view.update_from_config()
        plan.view.add_spot(2.2, 1.3)
        riser = plan.view.add_stage_element_at("riser", -3.3, 1.1)
        before = whole(plan)
        select(plan, "PAR 1", "PAR 2", "PAR 4", "Spot1", "riser")
        plan.drag((-3.0, -2.0), (-1.6, -1.2), (-1.92, -0.93))
        way = (1.0, 1.0) if snap else (1.08, 1.07)
        moved = [(b[0] - a[0], b[1] - a[1])
                 for a, b in zip(before, whole(plan))]
        for name, went in zip(
                [f.name for f in plan.config.fixtures] + ["Spot1", "riser"],
                moved):
            goes = name in ("PAR 1", "PAR 2", "PAR 4", "Spot1", "riser")
            assert went == pytest.approx(way if goes else (0, 0), abs=0.02)
            if goes:        # not a hair of difference between them
                assert went == pytest.approx(moved[0], abs=1e-9)
        assert riser.x == pytest.approx(-3.3 + moved[0][0])
        assert len(plan.selected()) == 5

    @pytest.mark.parametrize("grab, name", [
        ((1.0, 1.0), "Spot1"), ((-3.0, 1.0), "riser")])
    def test_grabbed_at_a_mark_or_an_element(self, plan, grab, name):
        plan.view.add_spot(1.0, 1.0)
        plan.view.add_stage_element_at("riser", -3.0, 1.0)
        select(plan, "PAR 1", "Spot1", "riser")
        before = whole(plan)
        plan.drag(grab, (grab[0] + 0.5, grab[1] - 1.0))
        moved = [round(b[0] - a[0], 3) for a, b in zip(before, whole(plan))]
        assert moved == [0.5, 0, 0, 0, 0, 0, 0.5, 0.5]

    def test_one_that_is_not_selected_goes_alone(self, plan):
        select(plan, "PAR 1", "PAR 2")
        plan.drag((0.0, -2.0), (0.0, 0.0))
        assert plan.selected() == ["PAR 4"]
        assert [plan.place(f"PAR {n}")[1] for n in (1, 2, 4)] == [-2, -2, 0]

    def test_a_long_way_round_changes_no_distance(self, plan):
        plan.view.set_snap_to_grid(False)
        select(plan, *(f"PAR {n}" for n in range(1, 7)))
        rng = random.Random(6)
        way = [(rng.uniform(-3, 3), rng.uniform(-2, 2)) for _ in range(40)]
        plan.drag((-3.0, -2.0), *way)
        first = plan.config.fixtures[0]
        assert [f.x - first.x for f in plan.config.fixtures] \
            == pytest.approx(list(range(6)), abs=1e-9)
        assert len({round(f.y, 9) for f in plan.config.fixtures}) == 1

    def test_away_and_back_keeps_the_selection(self, plan):
        """Qt takes a release at the place of the press for a click."""
        before = whole(plan)
        select(plan, "PAR 1", "PAR 2")
        plan.drag((-3.0, -2.0), (0.0, 0.0), (-3.0, -2.0))
        assert plan.selected() == ["PAR 1", "PAR 2"]
        assert whole(plan) == [pytest.approx(place) for place in before]

    def test_a_click_on_one_of_several_selects_that_one(self, plan):
        select(plan, "PAR 1", "PAR 2")
        plan.click(-3.0, -2.0)
        assert plan.selected() == ["PAR 1"]

    @pytest.mark.parametrize("how", ["locked", "hidden"])
    def test_what_is_out_of_reach_stays(self, plan, how):
        plan.config.stage_layers.append(StageLayer("Top", 4.0))
        for n, lamp in enumerate(plan.config.fixtures):
            lamp.layer = "Ground" if n % 2 else "Top"
        plan.view.update_from_config()
        select(plan, *(f"PAR {n}" for n in range(1, 7)))
        if how == "locked":
            plan.view.set_active_layer("Top")
        else:
            plan.config.get_stage_layer("Ground").visible = False
            plan.view.apply_layer_visibility()
        plan.drag((-3.0, -2.0), (-3.0, 0.0))
        assert [f.y for f in plan.config.fixtures] == pytest.approx(
            [0.0, -2.0] * 3)


class TestATrussInTheSelection:
    def hang(self, plan, *names):
        truss = plan.truss()
        for name in names:
            x, y = plan.place(name)
            plan.drag((x, y), (x, 1.0))
            assert plan.lamp(name).docked_to == truss.element_id
        return truss

    @pytest.mark.parametrize("grab", [(2.0, 1.0), (-1.0, 1.0)])
    def test_takes_its_lamps_along_once(self, plan, grab):
        """Selected or not, and grabbed at the truss or at a lamp."""
        truss = self.hang(plan, "PAR 2", "PAR 3")
        select(plan, "Truss 1", "PAR 3", "PAR 6")
        plan.drag(grab, (grab[0] + 0.5, grab[1] + 1.0))
        assert (truss.x, truss.y) == (0.5, 2.0)
        assert [plan.place(f"PAR {n}") for n in (1, 2, 3, 6)] == [
            (-3.0, -2.0), (-1.5, 2.0), (-0.5, 2.0), (2.5, -1.0)]
        assert [bool(f.docked_to) for f in plan.config.fixtures] == [
            False, True, True, False, False, False]

    def test_its_lamps_do_not_change_to_a_truss_they_pass(self, plan):
        first = self.hang(plan, "PAR 3")
        plan.truss(y_m=2.0)
        select(plan, "Truss 1", "PAR 3")
        plan.drag((2.0, 1.0), (2.0, 2.0))
        assert plan.lamp("PAR 3").docked_to == first.element_id

    def test_does_not_catch_a_lamp_that_goes_with_it(self, plan, notes):
        """The lamp stood on the floor below it before, too."""
        plan.truss(y_m=-2.0)
        select(plan, "Truss 1", "PAR 1", "PAR 2")
        end = hold(plan, (0.5, -2.0), (0.5, 0.0))
        assert lit(plan) == [] and notes[-1] == ""
        plan.release(end)
        assert plan.place("PAR 1") == (-3.0, 0.0)
        assert plan.lamp("PAR 1").docked_to == ""

    def test_the_lamps_go_along_also_when_they_are_locked(self, plan):
        """A truss and its lamps are one thing."""
        truss = self.hang(plan, "PAR 2")
        plan.lamp("PAR 2").layer = "Ground"
        plan.view.update_from_config()
        plan.view.set_active_layer(truss.layer)
        plan.drag((2.0, 1.0), (2.0, 0.0))
        assert plan.place("PAR 2") == (-2.0, 0.0)


class TestDockingOfAGroup:
    def test_each_lamp_is_looked_at(self, plan):
        """Four of six are over the truss, one of them hung on another."""
        truss = plan.truss(x_m=-1.0, length=4.0)
        other = plan.truss(x_m=0.0, y_m=-2.0, length=1.0)
        plan.drag((0.0, -2.0), (0.0, -1.0), (0.0, -2.0))
        plan.drag((1.0, -2.0), (1.0, 2.0))      # PAR 5 is elsewhere
        assert plan.lamp("PAR 4").docked_to == other.element_id
        select(plan, *(f"PAR {n}" for n in range(1, 7)))
        plan.drag((-3.0, -2.0), (-3.0, 1.0))
        on = [f.docked_to == truss.element_id for f in plan.config.fixtures]
        assert on == [True, True, True, True, False, False]
        assert [f.z for f in plan.config.fixtures[:4]] == [4.0] * 4
        assert plan.place("PAR 6") == (2.0, 1.0)

    def test_those_that_leave_come_off(self, plan):
        truss = plan.truss()
        select(plan, *(f"PAR {n}" for n in range(1, 7)))
        plan.drag((-3.0, -2.0), (-3.0, 1.0))
        assert all(f.docked_to == truss.element_id
                   for f in plan.config.fixtures)
        plan.drag((-3.0, 1.0), (0.0, 1.0))      # to the right, past the end
        assert [bool(f.docked_to) for f in plan.config.fixtures] == [
            True] * 5 + [False]
        assert plan.lamp("PAR 6").layer == ""
        plan.drag((0.0, 1.0), (0.0, -1.0))
        assert not any(f.docked_to for f in plan.config.fixtures)

    def test_beyond_the_end_they_keep_their_distances(self, plan):
        """A single lamp goes back to the end, several would lie there on
        each other."""
        plan.truss(length=4.0)
        for n, lamp in enumerate(plan.config.fixtures[:4]):
            lamp.x, lamp.y = 1.0 + 0.5 * n, -1.0
        plan.view.update_from_config()
        plan.config.fixtures[4].x = plan.config.fixtures[5].x = -4.0
        names = ["PAR 1", "PAR 2", "PAR 3", "PAR 4"]
        select(plan, *names)
        plan.drag((1.0, -1.0), (1.0, 1.0))
        assert [plan.place(n) for n in names] == [
            (1.0, 1.0), (1.5, 1.0), (2.0, 1.0), (2.5, 1.0)]
        assert [bool(plan.lamp(n).docked_to) for n in names] == [
            True, True, True, False]
        select(plan, "PAR 2", "PAR 3")
        plan.view.set_snap_to_grid(False)
        plan.drag((1.5, 1.0), (1.7, 1.0))
        a, b = plan.lamp("PAR 2"), plan.lamp("PAR 3")
        assert b.x - a.x == pytest.approx(0.5)
        assert a.docked_to and not b.docked_to
        select(plan, "PAR 1")
        plan.drag((1.0, 1.0), (1.0, -1.0), (2.2, 1.0))
        assert plan.place("PAR 1") == (2.0, 1.0)
        assert plan.lamp("PAR 1").docked_to

    def test_alt_lets_all_of_them_pass(self, plan):
        plan.truss()
        select(plan, "PAR 1", "PAR 2")
        plan.drag((-3.0, -2.0), (-3.0, 1.0), modifiers=ALT)
        assert not any(f.docked_to for f in plan.config.fixtures)
        assert plan.place("PAR 2") == (-2.0, 1.0)


class TestTheNearestTruss:
    def test_not_the_oldest(self, plan):
        plan.view.set_snap_to_grid(False)
        first, second = plan.truss(y_m=1.0), plan.truss(y_m=1.4)
        for x, y, nearest in ((-1.0, 1.05, first), (0.0, 1.35, second)):
            name = plan.hit(x, -2.0)
            plan.drag((x, -2.0), (x, y))
            assert plan.lamp(name).docked_to == nearest.element_id
            assert plan.lamp(name).y == pytest.approx(nearest.y, abs=1e-6)

    def test_of_two_on_one_line_the_one_on_top(self, plan):
        plan.truss()
        top = plan.truss()
        plan.drag((-1.0, -2.0), (-1.0, 1.0))
        assert plan.lamp("PAR 3").docked_to == top.element_id

    def test_but_a_lamp_stays_on_its_own(self, plan):
        """Along its truss, over the crossing of another."""
        first = plan.truss()
        plan.drag((-1.0, -2.0), (-1.0, 1.0))
        plan.truss(x_m=1.0, rotation=90.0)
        plan.truss()        # and one exactly on it
        plan.drag((-1.0, 1.0), (1.0, 1.0))
        assert plan.lamp("PAR 3").docked_to == first.element_id

    def test_a_straight_one_before_the_corner_at_its_end(self, plan):
        straight = plan.truss(x_m=0.0, length=4.0)
        plan.view.add_stage_element_at("truss-corner", 2.5, 1.0)
        plan.drag((2.0, -2.0), (2.0, 1.0))
        assert plan.lamp("PAR 6").docked_to == straight.element_id


class TestSeeingIt:
    def test_the_truss_the_line_and_the_height(self, plan, notes):
        plan.view.set_snap_to_grid(False)
        plan.truss()
        plan.truss(y_m=-0.5)
        lamp, item = plan.lamp("PAR 3"), plan.view.fixtures["PAR 3"]
        end = hold(plan, (-1.0, -2.0), (-1.0, 0.8))
        assert lit(plan) == ["Truss 1"]
        assert notes[-1] == "Hangs on Truss 1 at 4 m"
        assert lamp.y == pytest.approx(1.0) and item.shown("z_height") == 4.0
        assert lamp.docked_to == ""         # not before the release
        plan.move(plan.at(-1.0, 0.25))
        assert lit(plan) == [] and notes[-1] == ""
        assert lamp.y == pytest.approx(0.25, abs=0.02)
        assert item.shown("z_height") == 0.0
        plan.move(end)
        plan.release(end)
        assert lit(plan) == [] and notes[-1] == "" and not item._preview
        assert lamp.docked_to

    def test_several_lamps_and_trusses(self, plan, notes):
        plan.truss(x_m=-2.0, length=2.0)
        plan.truss(x_m=1.5, length=1.4)
        plan.view.set_truss_height(plan.config.stage_elements[1], 5.5)
        select(plan, *(f"PAR {n}" for n in range(1, 7)))
        hold(plan, (-3.0, -2.0), (-3.0, 1.0))
        assert lit(plan) == ["Truss 1", "Truss 2"]
        assert notes[-1] == ("3 hang on Truss 1 at 4 m · "
                             "2 hang on Truss 2 at 5.5 m")

    def test_a_lamp_that_is_pulled_off(self, plan):
        plan.truss()
        plan.drag((-1.0, -2.0), (-1.0, 1.0))
        item = plan.view.fixtures["PAR 3"]
        hold(plan, (-1.0, 1.0), (-1.0, 0.0))
        assert item.shown("docked_to") == item.shown("layer") == ""
        assert item.docked_to and item.shown("z_height") == 4.0

    def test_alt_during_the_drag(self, plan, notes):
        """The key alone, without a move of the mouse."""
        plan.view.set_snap_to_grid(False)
        plan.truss()
        lamp = plan.lamp("PAR 3")
        end = hold(plan, (-1.0, -2.0), (-1.0, 0.8))
        QTest.keyPress(plan.view, Qt.Key.Key_Alt)
        assert lit(plan) == [] and notes[-1] == ""
        assert lamp.y == pytest.approx(0.8, abs=0.02)
        QTest.keyRelease(plan.view, Qt.Key.Key_Alt)
        assert lit(plan) == ["Truss 1"]
        assert lamp.y == pytest.approx(1.0)
        plan.send(QEvent.Type.MouseMove, end + QPoint(2, 0), NONE, LEFT, ALT)
        assert lit(plan) == []
        plan.release(end, ALT)
        assert lamp.docked_to == "" and notes[-1] == ""

    @pytest.mark.parametrize("why", ["hidden", "locked"])
    def test_a_truss_that_catches_nothing_stays_dark(self, plan, notes, why):
        truss = plan.truss()
        if why == "hidden":
            plan.config.get_stage_layer(truss.layer).visible = False
            plan.view.apply_layer_visibility()
        else:
            plan.lamp("PAR 3").layer = "Ground"
            plan.view.set_active_layer("Ground")
        hold(plan, (-1.0, -2.0), (-1.0, 1.0))
        assert lit(plan) == [] and notes[-1] == ""

    @pytest.mark.parametrize("seed", range(12))
    def test_it_is_what_the_release_does(self, plan, notes, seed):
        """Any trusses, any place, with and without Alt."""
        rng = random.Random(seed)
        plan.view.set_snap_to_grid(rng.random() < 0.5)
        for kind in ("truss-straight", "truss-straight", "truss-circle",
                     "truss-tower", "truss-corner", "truss-straight"):
            element = plan.view.add_stage_element_at(
                kind, rng.uniform(-3, 3), rng.uniform(-1.5, 2))
            plan.view.set_truss_height(element, rng.choice([3.0, 4.5, 6.0]))
            plan.view.stage_element_items[-1].set_geometry(
                rotation=rng.choice([0, 30, 45, 90]))
        plan.config.get_stage_layer("Truss 2").visible = False
        plan.view.update_from_config()
        for _ in range(4):
            select(plan, *rng.sample([f"PAR {n}" for n in range(1, 7)], 4))
            grabbed = plan.view.get_selected_fixtures()[0]
            grabbed.setZValue(9)        # some lie on each other by now
            start = plan.place(grabbed.fixture_name)
            end = hold(plan, start, (rng.uniform(-3, 3), rng.uniform(-2, 2)))
            alt = rng.random() < 0.3
            if alt:
                QTest.keyPress(plan.view, Qt.Key.Key_Alt)

            def shown():
                return [(i.pos(), *(i.shown(name) for name in (
                    "docked_to", "layer", "z_height")))
                    for i in plan.view.fixtures.values()]
            before, caught = shown(), lit(plan)
            assert plan.view._drag is not None
            hangs = {i.docked_to for i in plan.view.fixtures.values()}
            plan.release(end, ALT if alt else Qt.KeyboardModifier.NoModifier)
            if alt:
                QTest.keyRelease(plan.view, Qt.Key.Key_Alt)
            assert shown() == before
            assert [(f.docked_to, f.layer, f.z) for f in
                    plan.config.fixtures] == [b[1:] for b in before]
            new = {f.docked_to for f in plan.config.fixtures} - hangs
            assert {e.label for e in plan.config.stage_elements
                    if e.element_id in new} <= set(caught)
            assert not (alt and caught)
            grabbed.setZValue(0)


class TestTheEndOfADrag:
    @pytest.fixture
    def held(self, plan, notes):    # noqa: F811
        """Three lamps over a truss, one of them hung before, and a mark."""
        plan.truss()
        plan.view.add_spot(0.0, 0.0)
        plan.drag((0.0, -2.0), (0.0, 1.0))
        plan.lamp("PAR 2").x = -2.345678901
        plan.view.update_from_config()
        select(plan, "PAR 1", "PAR 2", "PAR 4", "Spot1")
        plan.before = whole(plan)
        plan.end = hold(plan, (-3.0, -2.0), (-3.0, 1.0))
        assert lit(plan) == ["Truss 1"] and notes[-1]
        return plan

    def test_esc_puts_everything_back(self, held, notes):
        steps = held.view.rig_undo.stack.count()
        QTest.keyClick(held.view, Qt.Key.Key_Escape)
        assert whole(held) == held.before       # to the last digit
        assert lit(held) == [] and notes[-1] == ""
        assert not held.view.rig_undo.busy()
        held.move(held.at(2.0, 2.0))            # the button is still down
        held.release(held.at(2.0, 2.0))
        assert whole(held) == held.before
        assert held.view.rig_undo.stack.count() == steps
        assert [bool(f.docked_to) for f in held.config.fixtures] == [
            False, False, False, True, False, False]
        held.drag((-3.0, -2.0), (-3.0, -1.0))   # and it can go on
        assert held.place("PAR 1") == (-3.0, -1.0)

    def test_esc_before_the_drag_distance_is_left_alone(self, plan):
        plan.press(plan.at(-3.0, -2.0))
        QTest.keyClick(plan.view, Qt.Key.Key_Escape)
        plan.release(plan.at(-3.0, -2.0))
        assert plan.place("PAR 1") == (-3.0, -2.0)

    @pytest.mark.parametrize("how", ["dialog", "menu", "layer"])
    def test_what_ends_it_does_what_is_shown(
            self, held, notes, how, monkeypatch):
        monkeypatch.setattr(QMenu, "exec", lambda *a: None)
        if how == "dialog":
            QApplication.sendEvent(
                held.view, QEvent(QEvent.Type.WindowBlocked))
        elif how == "menu":
            held.view.end_drag()
        else:
            held.view.set_active_layer("Ground")
        assert lit(held) == [] and notes[-1] == ""
        assert [bool(held.lamp(f"PAR {n}").docked_to) for n in (1, 2)] == [
            True, True]
        assert not held.view.rig_undo.busy()
        assert held.view._drag is None

    def test_a_dialog_while_alt_is_held(self, held):
        QTest.keyPress(held.view, Qt.Key.Key_Alt)
        QApplication.sendEvent(held.view, QEvent(QEvent.Type.WindowBlocked))
        QTest.keyRelease(held.view, Qt.Key.Key_Alt)
        assert not any(f.docked_to for f in held.config.fixtures)

    def test_a_plan_built_anew(self, held, notes):
        held.view.update_from_config()
        assert lit(held) == [] and notes[-1] == ""
        held.release(held.end)
        assert not held.view.rig_undo.busy()

    def test_the_truss_is_deleted_under_it(self, held, notes):
        held.view.remove_stage_element(held.view.stage_element_items[0])
        held.move(held.at(-3.0, 0.5))
        assert notes[-1] == ""
        held.release(held.at(-3.0, 0.5))
        assert not any(f.docked_to for f in held.config.fixtures)


class TestTheHook:
    def picture(self, item):
        image = QImage(160, 160, QImage.Format.Format_ARGB32)
        image.fill(0)
        painter = QPainter(image)
        painter.translate(80, 80)
        item.paint(painter, None, None)
        painter.end()
        return image

    @pytest.mark.parametrize("kind", ["PAR", "MH", "WASH", "BAR", "SUNSTRIP",
                                      "PIXELBAR", "FOO"])
    @pytest.mark.parametrize("yaw", [0.0, 30.0, 45.0, 90.0, 180.0, 250.0])
    def test_only_on_a_lamp_that_hangs_and_clear_of_its_sign(
            self, plan, kind, yaw):
        """It changes nothing but the place of the hook, inside the outline
        the scene knows, and away from the front and the middle."""
        plan.config.fixtures = [_lamp(
            "A", 0.0, 0.0, kind, yaw=yaw, pitch=90.0,
            orientation_uses_group_default=False)]
        plan.view.update_from_config()
        item = plan.view.fixtures["A"]
        bare = self.picture(item)
        item.docked_to = "truss"
        hung = self.picture(item)
        place = item._hook_rect().adjusted(-2, -2, 1, 1)
        changed = [QPointF(x - 80, y - 80) for x in range(160)
                   for y in range(160) if bare.pixel(x, y) != hung.pixel(x, y)]
        assert len(changed) > 30
        assert all(place.contains(point) for point in changed)
        assert item.boundingRect().contains(item._hook_rect())
        assert not place.contains(QPointF(0, 0))
        angle = item._paint_rotation() - (
            90.0 if kind in ("BAR", "SUNSTRIP", "PIXELBAR") else 0.0)
        for far in range(4, 20):    # the tick
            assert not place.contains(
                QTransform().rotate(angle).map(QPointF(far, 0)))
        item.set_preview({"docked_to": ""})     # on its way off
        assert self.picture(item) == bare

    @pytest.mark.parametrize("kind", ["PAR", "MH", "WASH"])
    @pytest.mark.parametrize("yaw", [0.0, 30.0, 45.0, 90.0, 180.0, 250.0])
    def test_nearer_to_its_lamp_than_to_the_next(self, plan, kind, yaw):
        """Lamps half a metre apart, on a truss that runs any way."""
        plan.config.fixtures = [_lamp(
            "A", 0.0, 0.0, kind, yaw=yaw, pitch=90.0,
            orientation_uses_group_default=False)]
        plan.view.update_from_config()
        hook = plan.view.fixtures["A"]._hook_rect().center()
        next_to_it = 0.5 * plan.view.pixels_per_meter
        assert QLineF(QPointF(), hook).length() < 0.6 * next_to_it
        for x, y in ((-1, 0), (1, 0)):
            assert abs(hook.x()) < abs(hook.x() - x * next_to_it)

    def test_the_plot_has_none(self, qapp, tmp_path):
        from gui.stage_plot import StagePlotRenderer
        pages = []
        for docked_to in ("", "t"):
            path = tmp_path / f"plot{docked_to}.png"
            StagePlotRenderer(Configuration(fixtures=[_lamp(
                "A", 0.0, 0.0, docked_to=docked_to)]), title="x").render(
                    str(path), paper="A4", dpi=60)
            pages.append(path.read_bytes())
        assert pages[0] == pages[1]


class TestANewElement:
    def test_stands_beside_the_last_one_and_is_selected(self, plan):
        view = plan.view
        for kind in ("truss-straight", "truss-straight", "amp", "riser"):
            element = view.add_stage_element(kind)
            assert view.selected_models() == [element]
        boxes = [item.sceneBoundingRect().adjusted(5, 5, -5, -19)
                 if item.element.label else
                 item.sceneBoundingRect().adjusted(5, 5, -5, -5)
                 for item in view.stage_element_items]
        stage = view.scene.sceneRect().adjusted(40, 40, -40, -40)
        for n, box in enumerate(boxes):
            assert stage.contains(box)
            assert not any(box.intersects(other) for other in boxes[:n])

    def test_dropped_it_is_where_it_was_dropped(self, plan):
        from tests.unit.test_stage_drag_drop import drop_at_meters
        plan.view.add_stage_element("riser")
        drop_at_meters(plan.view, "amp", 2.0, 1.0)
        amp = plan.config.stage_elements[-1]
        assert (amp.x, amp.y) == (2.0, 1.0)
        assert plan.view.selected_models() == [amp]


def test_a_drag_of_many_asks_for_the_theme_once(plan, monkeypatch):
    """Not for every lamp: that alone took 75 ms for a plan of 480."""
    from gui import theme_style
    plan.view.grab()
    asked = []
    real = theme_style.active_theme_name
    monkeypatch.setattr(
        theme_style, "active_theme_name", lambda: (
            asked.append(theme_style._held), real())[1])
    plan.view.viewport().repaint()
    assert asked[:1] == [None] and set(asked[1:]) <= {"dark", "light"}
    assert theme_style._held is None
