"""A truss and its lamps are one thing: they turn, shrink, rise, change the
layer and are renamed together, and deleting a truss asks first.

Stage 2 of docs/stage-setup-plan.md, findings 9, 20 and 47. The mouse and
the menus are those of test_stage_mouse.py; the 3D direction is the one of
the renderer's own model matrix and camera.
"""

import math

import glm
import pytest
from PyQt6.QtWidgets import QInputDialog, QMessageBox

from config.models import (Configuration, FixtureGroup, MatrixGrid,
                           StageElement)
from gui.dialogs.element_size_dialog import ElementSizeDialog
from gui.widgets import decimal_spin_box
from tests.unit.test_layer_picker import layer_names
from tests.unit.test_stage_mouse import (  # noqa: F401 (fixtures)
    Plan, _lamp, menus, plan, right_click)
from utils.matrix_grid import build_grid
from utils.orientation import (MOUNTING_PRESET_ANGLES,
                               migrate_orientation_angles, turn_orientation)

LEFT_45, RIGHT_45 = "Rotate -45\N{DEGREE SIGN}", "Rotate +45\N{DEGREE SIGN}"
YES, NO = QMessageBox.StandardButton.Yes, QMessageBox.StandardButton.No


@pytest.fixture
def ask(monkeypatch):
    """Answers for the input dialogs and questions; ``ask.seen`` has the
    texts of the questions and warnings."""
    class Ask:
        number, text, answer, seen, defaults = 0.0, "", NO, [], []

    ask = Ask()
    ask.seen, ask.defaults = [], []
    monkeypatch.setattr(decimal_spin_box, "get_double", lambda *a, **k: (
        ask.defaults.append(a[3]) or (ask.number, True)))
    monkeypatch.setattr(ElementSizeDialog, "exec", lambda dialog: (
        dialog.width_field.setValue(ask.number), dialog.DialogCode.Accepted)[1])
    monkeypatch.setattr(QInputDialog, "getText",
                        lambda *a, **k: (ask.text, True))

    def question(_parent, _title, text, _buttons, default):
        assert default == NO
        ask.seen.append(text)
        return ask.answer

    monkeypatch.setattr(QMessageBox, "question", question)
    monkeypatch.setattr(QMessageBox, "warning",
                        lambda _parent, _title, text: ask.seen.append(text))
    return ask


@pytest.fixture
def choose(plan, menus):
    """Right-click the truss at a place and choose an entry."""
    def run(entry, x_m, y_m=1.0):
        assert plan.hit(x_m, y_m) == "truss-straight"
        menus.pick = entry
        right_click(plan, x_m, y_m)
        menus.pick = None
    return run


def hang(plan, *places, y_m=1.0):
    """Drag PAR 1, PAR 2, ... onto the truss at these X."""
    for n, x_m in enumerate(places):
        plan.drag((n - 3.0, -2.0), (x_m, y_m))
        assert plan.lamp(f"PAR {n + 1}").docked_to


def in_3d(lamp, *axis):
    """Where an axis of the body points in the 3D view: right, up and
    towards the audience."""
    from visualizer.renderer.camera import DISPLAY_FLIP
    from visualizer.renderer.composable_fixtures import FixtureRenderer

    class Placed:
        position = {"x": lamp.x, "y": lamp.y, "z": lamp.z}
        yaw, pitch, roll = lamp.get_effective_orientation(None)[1:]
    model = FixtureRenderer.get_model_matrix(Placed)
    return glm.vec3(DISPLAY_FLIP * model * glm.vec4(*axis, 0.0))


def place_in_3d(lamp):
    from visualizer.renderer.camera import DISPLAY_FLIP
    return glm.vec3(DISPLAY_FLIP * glm.vec4(lamp.x, lamp.z, lamp.y, 1.0))


class TestTurning:
    def test_the_lamps_stay_on_the_truss(self, plan, choose):
        plan.truss()
        hang(plan, -2.0, 0.0, 3.0)
        choose(RIGHT_45, 1.0)
        c = math.sqrt(0.5)      # clockwise: the right end comes forward
        assert plan.place("PAR 1") == pytest.approx((-2 * c, 1 + 2 * c), abs=.01)
        assert plan.place("PAR 2") == pytest.approx((0.0, 1.0), abs=.01)
        assert plan.place("PAR 3") == pytest.approx((3 * c, 1 - 3 * c), abs=.01)
        assert plan.place("PAR 4") == (0.0, -2.0)       # not on the truss
        assert plan.lamp("PAR 4").yaw == 0

    def test_eight_turns_bring_everything_back(self, plan, choose):
        plan.truss()
        for lamp in plan.config.fixtures[:2]:
            lamp.mounting, lamp.pitch = "hanging", 90.0
        plan.view.update_from_config()
        hang(plan, -2.0, 2.0)
        for _ in range(8):
            choose(LEFT_45, 0.0)
        assert plan.place("PAR 1") == (-2.0, 1.0)
        assert plan.place("PAR 2") == (2.0, 1.0)
        assert [plan.lamp("PAR 1").yaw, plan.lamp("PAR 1").pitch] \
            == [0.0, 90.0]

    @pytest.mark.parametrize("entry", [LEFT_45, RIGHT_45])
    @pytest.mark.parametrize("mounting", MOUNTING_PRESET_ANGLES)
    def test_the_3d_view_shows_them_turned_with_the_truss(
            self, plan, choose, mounting, entry):
        """Both axes of the body turn by the angle the truss turns by, as
        seen there: the truss is the line between two of its lamps."""
        plan.truss()
        for lamp in plan.config.fixtures[:2]:
            lamp.mounting = mounting
            lamp.yaw, lamp.pitch, lamp.roll = MOUNTING_PRESET_ANGLES[mounting]
            lamp.orientation_uses_group_default = False
        plan.view.update_from_config()
        hang(plan, -2.0, 2.0)
        one, two = plan.config.fixtures[:2]

        def look():
            line = glm.normalize(place_in_3d(two) - place_in_3d(one))
            return line, in_3d(one, 1, 0, 0), in_3d(one, 0, 0, 1)

        line, *axes = look()
        choose(entry, 0.0)
        turned_line, *turned_axes = look()
        assert glm.dot(line, turned_line) == pytest.approx(math.sqrt(0.5),
                                                           abs=0.01)
        angle = math.atan2(glm.cross(line, turned_line).y,
                           glm.dot(line, turned_line))
        turn = glm.rotate(glm.mat4(1.0), angle, glm.vec3(0, 1, 0))
        for axis, turned in zip(axes, turned_axes):
            assert tuple(glm.vec3(turn * glm.vec4(axis, 0.0))) == \
                pytest.approx(tuple(turned), abs=0.01)

    def test_the_pose_of_the_group_is_turned_too(self, plan, choose):
        """The lamp had none of its own: it gets one, the group keeps its."""
        group = plan.config.groups["G"] = FixtureGroup(
            "G", plan.config.fixtures, default_mounting="wall_back",
            default_yaw=180.0, default_pitch=0.0, default_roll=0.0)
        plan.view.update_from_config()
        plan.truss()
        hang(plan, 1.0)
        choose(RIGHT_45, 0.0)
        assert plan.lamp("PAR 1").get_effective_orientation(group) == (
            "wall_back", -135.0, 0.0, 0.0)
        assert plan.lamp("PAR 2").get_effective_orientation(group) == (
            "wall_back", 180.0, 0.0, 0.0)

    @pytest.mark.parametrize("mounting", MOUNTING_PRESET_ANGLES)
    def test_loading_does_not_turn_them_back(self, mounting):
        """Config load repairs angles that old versions wrote, all zeros
        among them. No turn by 45 degrees may end at such a value."""
        pose = (mounting, *MOUNTING_PRESET_ANGLES[mounting])
        for _ in range(8):
            pose = turn_orientation(*pose, 45)
            assert migrate_orientation_angles(*pose) == pose[1:]
        assert pose == (mounting, *MOUNTING_PRESET_ANGLES[mounting])

    def test_a_lamp_without_angles_hangs_before_it_turns(self):
        """All zeros mean "not set" and load as the preset."""
        assert turn_orientation("hanging", 0, 0, 0, 45) == (
            "hanging", 45.0, 90.0, 0.0)

    def test_the_matrix_grid_keeps_the_order(self, plan, choose):
        """The effects run on along the truss, with rows by height. (The
        automatic rows go by depth, where a slanted truss has one per
        lamp.)"""
        plan.truss()
        hang(plan, 2.0, -3.0, 0.0)

        def columns():
            group = FixtureGroup("G", plan.config.fixtures[:3],
                                 matrix=MatrixGrid(rows_from="height"))
            return [cell.col for cell in build_grid(plan.config, group).cells]

        before = columns()
        assert before == [2, 0, 1]
        choose(RIGHT_45, 1.0)
        assert columns() == before


class TestResizing:
    @pytest.fixture
    def said(self, plan):
        messages = []
        plan.view.notice.connect(messages.append)
        return messages

    def test_lamps_beyond_the_new_end_move_there(
            self, plan, choose, ask, said):
        plan.truss()
        hang(plan, -3.0, -1.0, 2.5, 3.5)
        ask.number = 4.0
        choose("Truss Length...", 0.0)
        assert [plan.place(f"PAR {n}") for n in range(1, 5)] == [
            (-2.0, 1.0), (-1.0, 1.0), (2.0, 1.0), (2.0, 1.0)]
        assert said == ["3 fixture(s) moved to the end of the truss."]
        assert all(plan.lamp(f"PAR {n}").docked_to for n in range(1, 5))

    def test_on_a_turned_truss(self, plan, choose, ask, said):
        plan.truss()
        hang(plan, -3.0, 1.0)
        choose(RIGHT_45, 0.0)
        ask.number = 4.0
        choose("Truss Length...", 0.0)
        c = math.sqrt(0.5)
        assert plan.place("PAR 1") == pytest.approx((-2 * c, 1 + 2 * c), abs=.01)
        assert plan.place("PAR 2") == pytest.approx((c, 1 - c), abs=.01)
        assert said == ["1 fixture(s) moved to the end of the truss."]

    def test_a_lamp_beside_the_truss_moves_onto_its_end(
            self, plan, choose, ask, said):
        """A project from before v1.6: the truss was turned, its lamps
        stayed in the old line."""
        truss = plan.truss()
        hang(plan, -3.0, 0.0)
        truss.rotation = 90.0
        plan.view.update_from_config()
        ask.number = 4.0
        plan.lamp("PAR 1").y = 4.0      # 3 m along the truss, 3 m beside it
        plan.view.update_from_config()
        choose("Truss Length...", 0.0, 0.0)
        assert plan.place("PAR 1") == pytest.approx((0.0, 3.0), abs=.01)
        assert plan.place("PAR 2") == pytest.approx((0.0, 1.0), abs=.01)
        assert said == ["1 fixture(s) moved to the end of the truss."]

    @pytest.mark.parametrize("length", [8.0, 12.0, 7.0])
    def test_nobody_moves_while_there_is_room(
            self, plan, choose, ask, said, length):
        plan.truss()
        hang(plan, -3.5, 2.0)
        ask.number = length
        choose("Truss Length...", 0.0)
        assert plan.place("PAR 1") == (-3.5, 1.0)
        assert plan.place("PAR 2") == (2.0, 1.0)
        assert said == []


class TestHeight:
    def test_the_truss_has_it_and_its_lamps_take_it(
            self, plan, choose, ask):
        truss = plan.truss()
        hang(plan, 1.0)
        plan.lamp("PAR 2").layer = "Truss 1"    # by hand, not on the truss
        plan.view.update_from_config()
        ask.number = 5.5
        choose("Truss Height...", 0.0)
        assert ask.defaults == [4.0]
        assert truss.z_height == plan.lamp("PAR 1").z == 5.5
        assert plan.config.get_stage_layer("Truss 1").z_height == 5.5
        assert plan.lamp("PAR 2").z == 0.0

    @pytest.mark.parametrize("entry", ["(none)", "Ground"])
    def test_without_its_layer(self, plan, choose, ask, entry):
        """The height was the one of the layer: without one, the question
        came and the answer did nothing."""
        truss = plan.truss()
        hang(plan, 1.0)
        choose(entry, 0.0)
        layer = "" if entry == "(none)" else entry
        assert truss.layer == plan.lamp("PAR 1").layer == layer
        assert truss.z_height == plan.lamp("PAR 1").z == 4.0
        ask.number = 6.0
        choose("Truss Height...", 0.0)
        plan.drag((-2.0, -2.0), (-1.0, 1.0))
        for name in ("PAR 1", "PAR 2"):
            lamp = plan.lamp(name)
            assert (lamp.z, lamp.layer, lamp.docked_to) == (
                6.0, layer, truss.element_id)
        # The layer is not that of the truss alone: it stays at its height.
        assert plan.config.get_stage_layer("Ground").z_height == 0.0
        # And the layer of its truss, chosen again, is no other layer.
        plan.view.assign_selected_to_layer(layer)
        assert plan.lamp("PAR 2").z == 6.0 and plan.lamp("PAR 2").docked_to

    def test_two_trusses_on_one_layer(self, plan, choose, ask):
        first, second = plan.truss(), plan.truss(y_m=2.5)
        second.layer = first.layer
        ask.number = 6.0
        choose("Truss Height...", 0.0)
        assert (first.z_height, second.z_height) == (6.0, 4.0)
        assert plan.config.get_stage_layer("Truss 1").z_height == 4.0

    def test_every_truss_has_one_and_nothing_else(self):
        assert StageElement(kind="truss-tower").z_height == 4.0
        assert StageElement(kind="truss-straight", z_height=2.5).z_height == 2.5
        assert StageElement(kind="riser").z_height is None

    def test_it_is_saved(self, plan, tmp_path):
        plan.view.set_truss_height(plan.truss(), 5.25)
        path = str(tmp_path / "rig.lms")
        plan.config.save(path)
        loaded = Configuration.load(path)
        assert loaded.stage_elements == plan.config.stage_elements
        assert loaded.stage_elements[0].z_height == 5.25


class TestNames:
    def test_a_truss_and_its_layer_are_renamed_together(
            self, plan, choose, ask):
        truss = plan.truss()
        hang(plan, 1.0)
        plan.view.set_active_layer("Truss 1")
        ask.text = " Front Truss "
        choose("Set Label...", 0.0)
        assert truss.label == truss.layer == "Front Truss"
        assert plan.lamp("PAR 1").layer == "Front Truss"
        assert [layer.name for layer in plan.config.stage_layers] == [
            "Ground", "Front Truss"]
        assert plan.view.active_layer == "Front Truss"
        assert not plan.view.fixtures["PAR 1"].ghosted
        plan.click(1.0, 1.0)    # writes the plan back
        assert plan.lamp("PAR 1").layer == "Front Truss"

    def test_a_name_that_is_taken(self, plan, choose, ask):
        truss = plan.truss()
        ask.text = "Ground"
        choose("Set Label...", 0.0)
        assert truss.label == truss.layer == "Truss 1"
        assert len(ask.seen) == 1 and "'Ground' already exists" in ask.seen[0]

    @pytest.mark.parametrize("label, layer", [("", "Truss 1"),
                                              ("Own", "Truss 1")])
    def test_names_that_differ_stay_apart(self, plan, choose, ask, label,
                                          layer):
        """An empty label is no name for a layer."""
        truss = plan.truss()
        if label:
            truss.label = "Another"
        ask.text = label
        choose("Set Label...", 0.0)
        assert (truss.label, truss.layer) == (label, layer)
        plan.view.rename_layer("Truss 1", "Front")
        assert (truss.label, truss.layer) == (label, "Front")

    def test_the_layer_renamed_and_the_next_truss(self, plan):
        first = plan.truss()
        plan.view.rename_layer("Truss 1", "Front")
        assert first.label == "Front"
        first.label = "Truss 1"
        assert plan.truss().label == "Truss 2"


class TestDeleting:
    def test_without_lamps_the_layer_goes_too(self, plan, choose, ask):
        plan.truss()
        plan.view.set_active_layer("Truss 1")
        choose("Delete element", 0.0)
        assert ask.seen == [] and plan.config.stage_elements == []
        assert [layer.name for layer in plan.config.stage_layers] == ["Ground"]
        assert plan.view.active_layer is None
        assert not any(i.ghosted for i in plan.view.fixtures.values())

    def test_with_lamps_it_asks(self, plan, choose, ask):
        truss = plan.truss()
        hang(plan, 1.0, 3.0)
        choose("Delete element", 0.0)
        assert len(ask.seen) == 1
        assert ask.seen[0].startswith("Truss 1 carries 2 fixture(s).")
        assert plan.config.stage_elements == [truss]
        assert plan.lamp("PAR 1").docked_to == truss.element_id
        ask.answer = YES
        choose("Delete element", 0.0)
        lamp = plan.lamp("PAR 1")
        assert plan.config.stage_elements == []
        # They are on the layer still, so it stays.
        assert (lamp.docked_to, lamp.layer, lamp.z) == ("", "Truss 1", 4.0)
        assert plan.config.get_stage_layer("Truss 1") is not None

    def test_a_layer_somebody_made_or_uses_stays(self, plan, choose, ask):
        truss = plan.truss()
        plan.view.add_stage_element("riser").layer = "Truss 1"
        choose("Delete element", 1.5)
        assert plan.config.get_stage_layer("Truss 1") is not None
        truss = plan.truss()
        plan.view.set_element_layer(plan.view.stage_element_items[-1],
                                    "Ground")
        assert truss.layer == "Ground"
        choose("Delete element", 1.5)
        assert plan.config.get_stage_layer("Ground") is not None


class TestTheTab:
    """The layers of the Stage tab, seen from both sides."""

    @pytest.fixture
    def tab(self, qapp):
        from gui.tabs.stage_tab import StageTab
        config = Configuration(fixtures=[
            _lamp(f"PAR {n + 1}", n - 3.0, -2.0) for n in range(3)])
        tab = StageTab(config, parent=None)
        tab.update_from_config()
        truss = tab.stage_view.add_stage_element("truss-straight")
        one, two, _three = config.fixtures
        one.docked_to, one.layer, one.z = truss.element_id, "Truss 1", 4.0
        two.layer = "Truss 1"
        for lamp in (one, two):
            lamp.z_uses_group_default = False
        tab.update_from_config()
        tab.layer_list.setCurrentRow(0)
        yield tab
        tab.deleteLater()

    def rows(self, tab):
        return ([tab.layer_list.item(n).text()
                 for n in range(tab.layer_list.count())],
                layer_names(tab))

    def test_the_list_follows_what_the_truss_does(self, tab):
        view = tab.stage_view
        item = view.stage_element_items[0]
        view.rename_stage_element(item, "Front")
        view.set_truss_height(item.element, 5.5)
        assert self.rows(tab) == (["Front (5.5 m)"], ["Front"])
        view.fixtures["PAR 1"].layer = view.fixtures["PAR 2"].layer = ""
        view.save_positions_to_config()
        view.remove_stage_element(item)
        assert self.rows(tab) == ([], [])

    @pytest.mark.parametrize("own, expected", [
        (4.0, [6.0, 6.0, 6.0, 6.0]),    # truss, its lamp, the other, layer
        (5.0, [5.0, 4.0, 6.0, 6.0])])
    def test_another_height_of_the_layer(self, tab, monkeypatch, own,
                                         expected):
        """A truss never parts from its lamps, and keeps a height of its
        own."""
        config = tab.config
        truss = config.stage_elements[0]
        truss.z_height = own
        monkeypatch.setattr(tab, "_layer_dialog",
                            lambda *a, **k: ("High", 6.0))
        tab._edit_layer()
        assert [truss.z_height, config.fixtures[0].z, config.fixtures[1].z,
                config.stage_layers[0].z_height] == expected
        assert truss.label == truss.layer == config.fixtures[0].layer == "High"

    @pytest.mark.parametrize("own, expected", [(4.0, 6.0), (5.0, 4.0)])
    def test_a_lamp_of_another_layer_goes_with_its_truss(
            self, tab, monkeypatch, own, expected):
        """A project from before v1.6: putting a docked lamp on another
        layer left it hanging on the truss."""
        tab.config.stage_elements[0].z_height = own
        tab.config.fixtures[0].layer = ""
        monkeypatch.setattr(tab, "_layer_dialog",
                            lambda *a, **k: ("Truss 1", 6.0))
        tab._edit_layer()
        assert tab.config.fixtures[0].z == expected
        assert tab.config.fixtures[0].layer == ""

    def test_deleting_the_layer_counts_and_keeps_the_truss(self, tab, ask):
        truss, (one, two, _) = tab.config.stage_elements[0], tab.config.fixtures
        tab._remove_layer()
        assert "2 fixture(s) and 1 stage element(s)" in ask.seen[0]
        assert truss.layer == "Truss 1"
        ask.answer = YES
        tab.layer_list.setCurrentRow(0)
        tab._remove_layer()
        assert (truss.layer, one.layer, two.layer) == ("", "", "")
        assert (truss.z_height, one.z) == (4.0, 4.0)
        tab.stage_view.set_truss_height(truss, 7.0)
        assert (truss.z_height, one.z, two.z) == (7.0, 7.0, 0.0)
