"""What the mouse does on the plan of the Stage tab: what you touch is what
changes, and a mere click changes nothing.

Stage 1 of docs/stage-setup-plan.md, findings 2, 3, 4, 12, 13, 21 and parts
of 20 and 22. Real mouse events go to the viewport; the same with the mouse
of a virtual screen is in tests/desk/test_stage_window.py.
"""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QContextMenuEvent, QMouseEvent
from PyQt6.QtWidgets import QApplication, QMenu

from config.models import Configuration, Fixture, FixtureMode, StageLayer
from gui.stage_items import FixtureItem

LEFT, RIGHT = Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton
NONE = Qt.MouseButton.NoButton
PLAIN = Qt.KeyboardModifier.NoModifier
ALT = Qt.KeyboardModifier.AltModifier


class Plan:
    """The plan and a hand on the mouse, in metres of the stage."""

    def __init__(self, view, config):
        self.view, self.config = view, config

    def at(self, x_m, y_m) -> QPoint:
        return self.view.mapFromScene(
            QPointF(*self.view.meters_to_pixels(x_m, y_m)))

    def hit(self, x_m, y_m):
        """What a click there would touch: a name, a kind or None."""
        item = self.view.itemAt(self.at(x_m, y_m))
        return getattr(item, "fixture_name", None) or getattr(
            item, "name", None) or getattr(
                getattr(item, "element", None), "kind", None)

    def send(self, kind, point, button, buttons, modifiers=PLAIN):
        viewport = self.view.viewport()
        QApplication.sendEvent(viewport, QMouseEvent(
            kind, QPointF(point), QPointF(viewport.mapToGlobal(point)),
            button, buttons, modifiers))

    def press(self, point, modifiers=PLAIN):
        self.send(QEvent.Type.MouseButtonPress, point, LEFT, LEFT, modifiers)

    def move(self, point):
        self.send(QEvent.Type.MouseMove, point, NONE, LEFT)

    def release(self, point, modifiers=PLAIN):
        self.send(QEvent.Type.MouseButtonRelease, point, LEFT, NONE,
                  modifiers)

    def click(self, x_m, y_m, wobble=0):
        point = self.at(x_m, y_m)
        self.press(point)
        for n in range(wobble):
            self.move(point + QPoint(n + 1, 0))
        self.release(point + QPoint(wobble, 0))

    def drag(self, *way, modifiers=PLAIN):
        """Press at the first place, go through the others, let go."""
        points = [self.at(*place) for place in way]
        self.press(points[0])
        for start, end in zip(points, points[1:]):
            for n in range(1, 9):
                self.move(start + (end - start) * n / 8)
        self.release(points[-1], modifiers)

    def truss(self, x_m=0.0, y_m=1.0, length=8.0, rotation=0.0):
        element = self.view.add_stage_element_at("truss-straight", x_m, y_m)
        self.view.stage_element_items[-1].set_geometry(
            width=length, rotation=rotation)
        return element

    def lamp(self, name):
        return next(f for f in self.config.fixtures if f.name == name)

    def place(self, name):
        lamp = self.lamp(name)
        return round(lamp.x, 2), round(lamp.y, 2)

    def selected(self):
        return sorted(item.fixture_name if isinstance(item, FixtureItem)
                      else type(item).__name__
                      for item in self.view.scene.selectedItems())


def _lamp(name, x, y, kind="PAR", **more):
    return Fixture(universe=1, address=1, manufacturer="M", model="X",
                   name=name, groups=["G"], current_mode="Std",
                   available_modes=[FixtureMode(name="Std", channels=4)],
                   type=kind, x=x, y=y, **more)


@pytest.fixture
def plan(qapp):
    from gui.StageView import StageView
    config = Configuration(
        fixtures=[_lamp(f"PAR {n + 1}", n - 3.0, -2.0) for n in range(6)],
        stage_layers=[StageLayer(name="Ground", z_height=0.0)])
    view = StageView()
    view.resize(1000, 700)
    view.set_config(config)
    view.show()
    qapp.processEvents()
    view.fit_to_stage()
    yield Plan(view, config)
    view.hide()
    view.deleteLater()


@pytest.fixture
def menus(monkeypatch):
    """The entries of every menu that opens; ``menus.pick`` is chosen."""
    class Menus(list):
        pick = None

    opened = Menus()

    def run(menu, *_):
        actions = [a for a in menu.actions() if not a.isSeparator()]
        opened.append([a.text() for a in actions if a.isEnabled()])
        for action in list(actions):
            actions += action.menu().actions() if action.menu() else []
        return next((a for a in actions if a.text() == opened.pick), None)

    monkeypatch.setattr(QMenu, "exec", run)
    return opened


def right_click(plan, x_m, y_m):
    """As X11 delivers it: the press, the menu event, the release."""
    point, viewport = plan.at(x_m, y_m), plan.view.viewport()
    plan.send(QEvent.Type.MouseButtonPress, point, RIGHT, RIGHT)
    QApplication.sendEvent(viewport, QContextMenuEvent(
        QContextMenuEvent.Reason.Mouse, point, viewport.mapToGlobal(point)))
    plan.send(QEvent.Type.MouseButtonRelease, point, RIGHT, NONE)


class TestAClickChangesNothing:
    @pytest.mark.parametrize("wobble", [0, 5])
    def test_a_lamp_on_the_floor_below_a_truss_stays_there(
            self, plan, wobble):
        plan.truss(y_m=-2.0)
        lamp = plan.lamp("PAR 2")
        before = (lamp.x, lamp.y, lamp.z, lamp.layer)
        plan.click(lamp.x, lamp.y, wobble)
        assert plan.selected() == ["PAR 2"]
        assert lamp.docked_to == ""
        assert (lamp.x, lamp.y, lamp.z, lamp.layer) == before

    @pytest.mark.parametrize("snap", [True, False])
    def test_a_wobble_beside_the_grid(self, plan, snap):
        """Neither the grid nor the mouse may pull at anything before the
        drag distance, also not in the click after a real drag."""
        plan.view.set_snap_to_grid(snap)
        truss = plan.truss(y_m=0.1)
        plan.view.add_spot(3.1, 2.1)
        lamp, mark = plan.lamp("PAR 2"), plan.config.spots["Spot1"]
        lamp.x, lamp.y = -2.1, 0.1
        plan.view.update_from_config()
        for name, grab, drop in (("PAR 6", (2.0, -2.0), (2.0, -1.0)),
                                 ("mark", (3.1, 2.1), (4.1, 2.1)),
                                 ("truss", (3.0, 0.1), (3.0, -0.4))):
            for _ in range(2):      # before a drag, and after it
                before = [(o.x, o.y) for o in (lamp, mark, truss)]
                plan.click(-2.1, 0.1, wobble=5)
                plan.click(*grab, wobble=5)
                assert [(o.x, o.y) for o in (lamp, mark, truss)] == before
                assert lamp.docked_to == "", name
                plan.drag(grab, drop)
                grab = drop

    def test_a_docked_lamp_stays_docked_when_its_truss_was_turned(self, plan):
        truss = plan.truss()
        plan.drag((1.0, -2.0), (1.0, 1.0))
        assert plan.lamp("PAR 5").docked_to == truss.element_id
        plan.view.stage_element_items[0].set_geometry(rotation=45.0)
        plan.click(1.0, 1.0)
        assert plan.selected() == ["PAR 5"]
        assert plan.lamp("PAR 5").docked_to == truss.element_id

    def test_a_double_click(self, plan):
        plan.truss(y_m=-2.0)
        point = plan.at(-3.0, -2.0)
        plan.press(point)
        plan.release(point)
        plan.send(QEvent.Type.MouseButtonDblClick, point, LEFT, LEFT)
        plan.release(point)
        assert plan.lamp("PAR 1").docked_to == ""


class TestDocking:
    def test_a_dragged_lamp_is_hung(self, plan):
        truss = plan.truss()
        plan.drag((-1.0, -2.0), (-1.0, 1.0))
        lamp = plan.lamp("PAR 3")
        assert (lamp.docked_to, lamp.layer, lamp.z) == (
            truss.element_id, "Truss 1", 4.0)

    def test_away_and_back_to_the_same_place_is_a_drag(self, plan):
        truss = plan.truss(y_m=-2.0)
        plan.drag((-1.0, -2.0), (-1.0, 0.0), (-1.0, -2.0))
        assert plan.lamp("PAR 3").docked_to == truss.element_id

    def test_alt_lets_the_lamp_pass(self, plan):
        plan.truss()
        plan.drag((-1.0, -2.0), (-1.0, 1.0), modifiers=ALT)
        lamp = plan.lamp("PAR 3")
        assert (lamp.docked_to, lamp.layer) == ("", "")
        assert plan.place("PAR 3") == (-1.0, 1.0)

    def test_alt_takes_a_hung_lamp_off(self, plan):
        plan.truss()
        plan.drag((-1.0, -2.0), (-1.0, 1.0))
        plan.drag((-1.0, 1.0), (0.0, 1.0), modifiers=ALT)
        lamp = plan.lamp("PAR 3")
        assert (lamp.docked_to, lamp.layer, lamp.z) == ("", "", 4.0)

    def test_a_hidden_truss_catches_nothing(self, plan):
        plan.truss()
        plan.config.get_stage_layer("Truss 1").visible = False
        plan.view.apply_layer_visibility()
        plan.drag((-1.0, -2.0), (-1.0, 1.0))
        lamp = plan.lamp("PAR 3")
        assert (lamp.docked_to, lamp.layer) == ("", "")
        assert plan.place("PAR 3") == (-1.0, 1.0)

    def test_only_the_trusses_of_the_active_layer_catch(self, plan):
        first = plan.truss(y_m=1.0)
        second = plan.truss(y_m=1.0)    # exactly below the first
        for lamp in plan.config.fixtures:
            lamp.layer = "Ground"
        plan.lamp("PAR 4").layer = second.layer
        plan.view.update_from_config()

        plan.view.set_active_layer("Ground")
        plan.drag((-1.0, -2.0), (-1.0, 1.0))
        assert plan.lamp("PAR 3").docked_to == ""
        assert plan.lamp("PAR 3").layer == "Ground"

        plan.view.set_active_layer(second.layer)
        plan.drag((0.0, -2.0), (0.0, 1.0))
        assert plan.lamp("PAR 4").docked_to == second.element_id
        assert first.element_id != second.element_id

    def test_a_lamp_keeps_hanging_on_a_truss_that_was_hidden(self, plan):
        """The truss got another layer than its lamps, and that is hidden."""
        truss = plan.truss()
        plan.drag((-1.0, -2.0), (-1.0, 1.0))
        plan.config.stage_layers.append(StageLayer("Off", 4.0, visible=False))
        truss.layer = "Off"
        plan.view.apply_layer_visibility()
        plan.drag((-1.0, 1.0), (0.0, 1.0))
        assert plan.place("PAR 3") == (0.0, 1.0)
        assert plan.lamp("PAR 3").docked_to == truss.element_id
        plan.drag((0.0, 1.0), (0.0, -1.0))
        assert plan.lamp("PAR 3").docked_to == ""

    @pytest.mark.parametrize("layer, hangs", [
        ("Truss 1", True), ("Ground", False), ("", False)])
    def test_another_layer_takes_the_lamp_off_its_truss(
            self, plan, layer, hangs):
        """Else it went on moving with a truss it is not on any more."""
        truss = plan.truss()
        plan.drag((-1.0, -2.0), (-1.0, 1.0))
        plan.view.assign_selected_to_layer(layer)
        assert plan.lamp("PAR 3").layer == layer
        assert bool(plan.lamp("PAR 3").docked_to) is hangs
        plan.drag((3.0, 1.0), (3.0, 2.0))
        assert truss.y == pytest.approx(2.0)
        assert plan.place("PAR 3")[1] == (2.0 if hangs else 1.0)


class TestTheGrabbedPointStaysUnderTheMouse:
    @pytest.mark.parametrize("snap", [True, False])
    def test_a_truss_taken_near_its_end(self, plan, snap):
        plan.view.set_snap_to_grid(snap)
        truss = plan.truss()
        plan.drag((-1.0, -2.0), (-1.0, 1.0))
        plan.drag((3.7, 1.0), (3.7, 0.0))
        assert (truss.x, truss.y) == pytest.approx((0.0, 0.0), abs=0.03)
        assert plan.place("PAR 3") == pytest.approx((-1.0, 0.0), abs=0.03)

    def test_a_lamp_without_the_grid(self, plan):
        plan.view.set_snap_to_grid(False)
        plan.drag((-1.2, -1.85), (0.8, 0.15))
        assert plan.place("PAR 3") == pytest.approx((1.0, 0.0), abs=0.03)

    def test_a_lamp_goes_from_grid_point_to_grid_point(self, plan):
        plan.drag((-1.2, -1.85), (-0.3, -1.85))
        assert plan.place("PAR 3") == (0.0, -2.0)

    @pytest.mark.parametrize("snap", [True, False])
    def test_a_mark(self, plan, snap):
        plan.view.add_spot(0.0, 0.0)
        plan.view.set_snap_to_grid(snap)
        plan.click(0.25, 0.2)
        spot = plan.config.spots["Spot1"]
        assert (spot.x, spot.y) == pytest.approx((0.0, 0.0), abs=0.001)
        plan.drag((0.3, 0.2), (1.3, 0.2))
        assert (spot.x, spot.y) == pytest.approx((1.0, 0.0), abs=0.03)


class TestAClickHitsWhatIsDrawnThere:
    def test_the_neighbour_of_a_lamp_a_metre_away(self, plan):
        for n in range(6):
            assert plan.hit(n - 3.0, -2.0) == f"PAR {n + 1}"
        plan.click(-3.0, -2.0)
        assert plan.selected() == ["PAR 1"]

    def test_the_text_below_a_lamp_is_not_the_lamp(self, plan):
        plan.config.fixtures = [_lamp("A long name", 0.0, 0.0)]
        plan.view.update_from_config()
        assert plan.hit(0.0, 0.0) == "A long name"
        assert plan.hit(0.0, -0.5) is None
        assert plan.hit(0.8, 0.0) is None

    def test_a_truss_between_its_lamps(self, plan):
        truss = plan.truss()
        for n, x in enumerate((-3.0, -1.0, 1.0, 3.0)):
            start = plan.place(f"PAR {n + 1}")
            plan.drag(start, (x, 1.0))
            assert plan.lamp(f"PAR {n + 1}").docked_to == truss.element_id
        assert [plan.hit(x, 1.0) for x in (-3.0, -2.0, -1.0, 0.0, 2.0)] == [
            "PAR 1", "truss-straight", "PAR 2", "truss-straight",
            "truss-straight"]
        plan.drag((0.0, 1.0), (0.0, 2.0))
        assert truss.y == pytest.approx(2.0)
        assert [plan.lamp(f"PAR {n}").y for n in range(1, 5)] == \
            pytest.approx([2.0] * 4)

    def test_a_turned_truss_only_where_it_runs(self, plan):
        plan.truss(y_m=0.0, length=6.0, rotation=45.0)
        # Clockwise on the plan: from the back left to the front right.
        assert plan.hit(1.5, -1.5) == "truss-straight"
        assert plan.hit(-1.5, 1.5) == "truss-straight"
        assert plan.hit(1.5, 1.5) is None
        assert plan.hit(-1.5, -1.5) is None

    @pytest.mark.parametrize("yaw, hits, misses", [
        (0.0, (0.5, 0.0), (0.0, 0.5)), (90.0, (0.0, 0.5), (0.5, 0.0))])
    def test_a_bar_along_its_length(self, plan, yaw, hits, misses):
        plan.config.fixtures = [_lamp(
            "Bar", 0.0, 0.0, "BAR", yaw=yaw,
            orientation_uses_group_default=False)]
        plan.view.update_from_config()
        assert plan.hit(*hits) == "Bar"
        assert plan.hit(*misses) is None

    def test_the_corners_of_a_turned_lamp(self, plan):
        plan.config.fixtures = [_lamp(
            "Head", 0.0, 0.0, "MH", yaw=45.0,
            orientation_uses_group_default=False)]
        plan.view.update_from_config()
        for corner in ((0.0, 0.38), (0.0, -0.38), (0.38, 0.0)):
            assert plan.hit(*corner) == "Head"
        item = next(iter(plan.view.fixtures.values()))
        assert item.boundingRect().contains(
            item.shape().boundingRect().adjusted(0.1, 0.1, -0.1, -0.1))

    def test_the_label_of_a_mark_is_not_the_mark(self, plan):
        plan.view.add_spot(0.0, 0.0)
        assert plan.hit(0.0, 0.0) == "Spot1"
        assert plan.hit(0.0, -0.6) is None


class TestRightClick:
    LAMP = ["Set Orientation...", "Assign to Layer", "Duplicate...",
            "Select All Fixtures", "Deselect All"]

    @pytest.fixture
    def asked(self, plan):
        """The lamps Set Orientation... was chosen for."""
        lamps = []
        plan.view.set_orientation_requested.connect(
            lambda items: lamps.append([i.fixture_name for i in items]))
        return lamps

    def test_the_lamp_under_the_mouse_and_not_the_selected_one(
            self, plan, menus, asked):
        plan.click(-3.0, -2.0)
        menus.pick = "Set Orientation..."
        right_click(plan, 0.0, -2.0)
        assert menus == [self.LAMP]
        assert asked == [["PAR 4"]]
        assert plan.selected() == ["PAR 4"]

    def test_one_of_several_selected_keeps_them_all(
            self, plan, menus, asked):
        for name in ("PAR 1", "PAR 2"):
            plan.view.fixtures[name].setSelected(True)
        menus.pick = "Set Orientation..."
        right_click(plan, -2.0, -2.0)
        assert [sorted(names) for names in asked] == [["PAR 1", "PAR 2"]]

    def test_a_truss_while_a_lamp_is_selected(self, plan, menus):
        truss = plan.truss()
        plan.click(-3.0, -2.0)
        menus.pick = "Rotate +45\N{DEGREE SIGN}"
        right_click(plan, 2.0, 1.0)
        assert len(menus) == 1 and "Delete element" in menus[0]
        assert truss.rotation == 45
        assert plan.selected() == ["StageElementItem"]

    def test_the_empty_stage_offers_nothing_for_the_selected_lamp(
            self, plan, menus, asked):
        plan.click(-3.0, -2.0)
        right_click(plan, 4.0, 2.0)
        assert menus == [["Number all fixtures", "Select All Fixtures",
                          "Deselect All"]]
        assert plan.selected() == ["PAR 1"] and asked == []
        menus.pick = "Select All Fixtures"
        right_click(plan, 4.0, 2.0)
        assert len(plan.selected()) == 6

    def test_a_mark_is_selected(self, plan, menus):
        plan.view.add_spot(0.0, 0.0)
        plan.click(-3.0, -2.0)
        right_click(plan, 0.0, 0.0)
        assert plan.selected() == ["SpotItem"] and menus == []

    def test_a_locked_lamp_has_no_edit_menu(self, plan, menus, asked):
        plan.lamp("PAR 1").layer = "Ground"
        plan.view.update_from_config()
        plan.view.set_active_layer("Ground")
        plan.click(-3.0, -2.0)
        right_click(plan, 0.0, -2.0)
        assert menus == [["Number all fixtures", "Select All Fixtures",
                          "Deselect All"]]
        assert plan.selected() == ["PAR 1"]

    def test_a_lamp_in_the_place_of_a_locked_one(self, plan, menus, asked):
        for name in ("PAR 1", "PAR 2"):
            lamp = plan.lamp(name)
            lamp.x, lamp.y = 0.0, 1.0
        plan.lamp("PAR 1").layer = "Ground"
        plan.lamp("PAR 2").z = 9.0
        plan.lamp("PAR 2").z_uses_group_default = False
        plan.view.update_from_config()
        assert plan.hit(0.0, 1.0) == "PAR 2"
        plan.view.set_active_layer("Ground")
        assert plan.hit(0.0, 1.0) == "PAR 1"    # above the locked one now
        menus.pick = "Set Orientation..."
        right_click(plan, 0.0, 1.0)
        assert asked == [["PAR 1"]]

    def test_the_menu_key_asks_for_the_selection(self, plan, menus, asked):
        plan.click(-3.0, -2.0)
        menus.pick = "Set Orientation..."
        QApplication.sendEvent(plan.view.viewport(), QContextMenuEvent(
            QContextMenuEvent.Reason.Keyboard, plan.at(4.0, 2.0)))
        assert asked == [["PAR 1"]]


class TestSnapToGrid:
    def test_switching_it_moves_nothing(self, qapp):
        from gui.tabs.stage_tab import StageTab
        config = Configuration(fixtures=[_lamp("PAR 1", 0.13, 0.37)])
        tab = StageTab(config, parent=None)
        tab.update_from_config()
        changes = []
        tab.stage_view.fixtures_changed.connect(lambda: changes.append(1))
        tab.snap_to_grid.setChecked(True)
        for on in (False, True):
            tab.snap_to_grid.click()
            assert tab.stage_view.snap_enabled is on
        item = tab.stage_view.fixtures["PAR 1"]
        assert tab.stage_view.pixels_to_meters(
            item.pos().x(), item.pos().y()) == pytest.approx((0.13, 0.37))
        assert (config.fixtures[0].x, config.fixtures[0].y) == (0.13, 0.37)
        assert changes == []
        tab.deleteLater()
