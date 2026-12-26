"""What happens on the plan of the Stage tab while one layer is active: a new
truss, a lamp that leaves the layer, lamps on no layer, copies.

Stage 8 of docs/stage-setup-plan.md, finding 25. The Fixtures tab:
tests/unit/test_layer_column.py; with undo: tests/e2e/test_stage_undo.py.
"""

import pytest
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest

from config.models import Configuration, StageLayer
from gui.stage_items import GHOST_OPACITY, LOOSE_OPACITY
from tests.unit.test_stage_mouse import (     # noqa: F401 (fixtures)
    _lamp, menus, plan, right_click)
from utils.stage_layers import locks


@pytest.fixture
def rig(plan):      # noqa: F811
    """PAR 3 hangs on Truss 1, which is active. PAR 1 is on Ground, the
    others on no layer."""
    plan.truss()
    plan.drag((-1.0, -2.0), (-1.0, 1.0))
    plan.lamp("PAR 1").layer = "Ground"
    plan.view.update_from_config()
    plan.view.set_active_layer("Truss 1")
    return plan


def look(plan, name):       # noqa: F811
    item = plan.view.fixtures[name]
    assert item.ghosted == (item.opacity() == pytest.approx(
        GHOST_OPACITY, abs=0.01))
    return ("locked" if item.ghosted else "half" if item.opacity()
            == pytest.approx(LOOSE_OPACITY, abs=0.01) else "free")


class TestANewTruss:
    def test_its_layer_becomes_the_active_one(self, rig):
        truss = rig.view.add_stage_element("truss-circle")
        assert rig.view.active_layer == truss.layer == "Truss 2"
        assert rig.selected() == ["StageElementItem"]
        assert look(rig, "PAR 3") == "locked"

    def test_with_all_it_stays_all(self, rig):
        rig.view.set_active_layer(None)
        rig.view.add_stage_element("truss-straight")
        assert rig.view.active_layer is None

    def test_another_element_goes_on_the_active_layer(self, rig):
        riser = rig.view.add_stage_element("riser")
        assert rig.view.active_layer == riser.layer == "Truss 1"


class TestALampThatLeavesTheLayer:
    def test_pulled_off_it_can_be_pulled_again(self, rig):
        rig.drag((-1.0, 1.0), (-1.0, -1.0))
        lamp = rig.lamp("PAR 3")
        assert (lamp.docked_to, lamp.layer) == ("", "")
        assert look(rig, "PAR 3") == "free"
        assert rig.selected() == ["PAR 3"]
        rig.drag((-1.0, -1.0), (0.0, -1.0))
        assert rig.place("PAR 3") == (0.0, -1.0)
        assert look(rig, "PAR 3") == "free"

    def test_to_another_layer_until_something_else_is_selected(
            self, rig, menus):      # noqa: F811
        menus.pick = "Ground (0 m)"
        right_click(rig, -1.0, 1.0)
        assert rig.lamp("PAR 3").layer == "Ground"
        assert look(rig, "PAR 3") == "free"
        rig.click(4.0, -1.0)        # nothing there
        assert rig.selected() == [] and look(rig, "PAR 3") == "free"
        rig.drag((-1.0, 1.0), (-1.0, 0.0), modifiers=Qt.KeyboardModifier
                 .AltModifier)
        assert rig.place("PAR 3") == (-1.0, 0.0)
        rig.click(1.0, -2.0)
        assert rig.selected() == ["PAR 5"]
        assert look(rig, "PAR 3") == "locked"

    def test_two_of_them_stay_free_together(self, rig):
        rig.drag((0.0, -2.0), (1.0, 1.0))       # PAR 4 hangs too
        for name in ("PAR 3", "PAR 4"):
            rig.view.fixtures[name].setSelected(True)
        rig.view.assign_selected_to_layer("Ground")
        rig.click(1.0, 1.0)
        assert rig.selected() == ["PAR 4"]
        assert look(rig, "PAR 3") == look(rig, "PAR 4") == "free"

    def test_a_truss_that_is_put_on_another_layer(
            self, rig, menus):      # noqa: F811
        menus.pick = "Ground"
        right_click(rig, 2.0, 1.0)
        truss = rig.view.stage_element_items[0]
        assert truss.element.layer == "Ground" and not truss.ghosted
        assert look(rig, "PAR 3") == "free"
        rig.click(1.0, -2.0)    # no truss is on the layer now: locked too
        assert rig.selected() == []

    def test_the_active_layer_is_chosen_anew(self, rig):
        rig.view.assign_selected_to_layer("Ground")
        rig.view.set_active_layer("Truss 1")
        rig.view.fixtures["PAR 3"].setSelected(True)
        rig.view.assign_selected_to_layer("Ground")
        assert look(rig, "PAR 3") == "free"
        rig.view.set_active_layer("Truss 1")
        assert look(rig, "PAR 3") == "locked" and rig.selected() == []

    def test_it_stays_free_when_the_plan_is_built_anew(self, rig):
        rig.view.fixtures["PAR 3"].setSelected(True)
        rig.view.assign_selected_to_layer("Ground")
        rig.view.update_from_config()
        assert look(rig, "PAR 3") == "free"

    def test_another_project_knows_nothing_of_it(self, rig):
        rig.view.fixtures["PAR 3"].setSelected(True)
        rig.view.assign_selected_to_layer("Ground")
        rig.view.set_config(Configuration(
            fixtures=[_lamp("PAR 3", 0.0, 0.0)],
            stage_layers=[StageLayer("Truss 1", 4.0)]))
        assert rig.view.active_layer is None
        assert look(rig, "PAR 3") == "free"
        assert rig.view._still_free == []


class TestALampOnNoLayer:
    def test_is_half_visible_and_can_be_hung(self, rig):
        assert [look(rig, f"PAR {n}") for n in (1, 2, 3)] == [
            "locked", "half", "free"]
        rig.drag((-2.0, -2.0), (0.0, 1.0))
        lamp = rig.lamp("PAR 2")
        assert (lamp.layer, bool(lamp.docked_to), lamp.z) == (
            "Truss 1", True, 4.0)
        assert look(rig, "PAR 2") == "free"

    def test_several_from_the_menu(self, rig, menus):       # noqa: F811
        for n in (2, 4, 5):
            rig.view.fixtures[f"PAR {n}"].setSelected(True)
        menus.pick = "Spread along Truss 1"
        right_click(rig, 0.0, -2.0)
        assert [rig.lamp(f"PAR {n}").layer for n in (2, 4, 5)] \
            == ["Truss 1"] * 3

    def test_is_locked_without_a_truss_to_hang_on(self, rig):
        rig.view.set_active_layer("Ground")
        assert [look(rig, f"PAR {n}") for n in (1, 2, 3)] == [
            "free", "locked", "locked"]
        rig.drag((-2.0, -2.0), (0.0, 0.0))
        assert rig.place("PAR 2") == (-2.0, -2.0)

    def test_is_locked_when_the_truss_goes(self, rig):
        rig.view.remove_stage_element(rig.view.stage_element_items[0])
        assert rig.view.active_layer == "Truss 1"       # PAR 3 is on it
        assert look(rig, "PAR 2") == "locked"

    def test_put_on_another_layer_it_stays_free_for_now(self, rig):
        rig.view.fixtures["PAR 2"].setSelected(True)
        rig.view.assign_selected_to_layer("Ground")
        assert look(rig, "PAR 2") == "free"
        rig.click(-1.0, 1.0)
        assert look(rig, "PAR 2") == "locked"

    def test_select_all_leaves_it_out(self, rig):
        rig.view.setFocus()
        QTest.keyClick(rig.view, Qt.Key.Key_A,
                       Qt.KeyboardModifier.ControlModifier)
        assert rig.selected() == ["PAR 3"]
        rig.view.set_active_layer(None)
        QTest.keyClick(rig.view, Qt.Key.Key_A,
                       Qt.KeyboardModifier.ControlModifier)
        assert len(rig.selected()) == 6


class TestCopies:
    def copy(self, rig, name, x_m=0.0, y_m=-1.0):
        from gui import stage_arrange
        return stage_arrange.duplicate(
            rig.view, [rig.view.fixtures[name]], 1, x_m, y_m)[0]

    def test_keep_no_layer_where_that_locks_nothing(self, rig):
        copy = self.copy(rig, "PAR 2", y_m=1.0)
        assert copy.layer == "" and rig.selected() == ["PAR 2 (Copy)"]

    def test_go_on_the_active_layer_where_it_would(self, rig):
        """The original is only free for the moment."""
        rig.view.fixtures["PAR 3"].setSelected(True)
        rig.view.assign_selected_to_layer("Ground")
        copy = self.copy(rig, "PAR 3")
        assert (copy.layer, copy.docked_to, copy.z) == ("Truss 1", "", 4.0)
        assert rig.selected() == ["PAR 3 (Copy)"]

    @pytest.mark.parametrize("y_m", [0.0, -1.0])
    def test_of_a_lamp_that_hangs_on_a_truss_of_another_layer(self, rig, y_m):
        """Free for the moment: beside it on the truss it would hang and be
        locked, off the truss it would be on no layer."""
        rig.config.stage_layers.append(StageLayer("Low", 1.0))
        rig.view.set_active_layer("Low")
        rig.view._still_free = [rig.lamp("PAR 3")]
        rig.view._show_layers()
        copy = self.copy(rig, "PAR 3", 0.5, y_m)
        assert (copy.layer, copy.docked_to, copy.z) == ("Low", "", 1.0)

    def test_that_come_off_a_tower_keep_their_height(self, rig):
        tower = rig.view.add_stage_element_at("truss-tower", 3.0, -2.0)
        lamp = rig.lamp("PAR 6")
        lamp.x, lamp.y, lamp.docked_to = 3.0, -2.0, tower.element_id
        lamp.layer, lamp.z, lamp.z_uses_group_default = tower.layer, 1.5, False
        rig.view.update_from_config()
        copy = self.copy(rig, "PAR 6", y_m=1.5)
        assert (copy.layer, copy.docked_to, copy.z) == (tower.layer, "", 1.5)

    def test_that_come_off_the_truss_stay_on_the_layer(self, rig):
        copy = self.copy(rig, "PAR 3")
        assert (copy.layer, copy.docked_to) == ("Truss 1", "")

    def test_with_all_they_keep_theirs(self, rig):
        rig.view.set_active_layer(None)
        assert self.copy(rig, "PAR 1").layer == "Ground"
        assert self.copy(rig, "PAR 2").layer == ""


def test_the_rule_in_one_place(rig):
    config = rig.config
    assert [locks(config, None, name) for name in ("", "Ground")] == [
        False, False]
    assert [locks(config, "Truss 1", name)
            for name in ("", "Ground", "Truss 1")] == [False, True, False]
    assert [locks(config, "Ground", name)
            for name in ("", "Ground", "Truss 1")] == [True, False, True]
