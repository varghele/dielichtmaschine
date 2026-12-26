"""Several selected rows on the Fixtures tab: Delete, Duplicate, mode,
universe, role (stage 10 of docs/stage-setup-plan.md). With undo and through
the window: tests/e2e/test_fixtures_undo.py. The addresses:
test_repatch.py."""

import pytest
from PyQt6.QtCore import QPoint, QPointF, Qt
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMainWindow, QMessageBox

from config.models import (
    Configuration, Fixture, FixtureGroup, FixtureMode, StageElement,
    StageLayer)
from gui.tabs.fixtures_tab import (
    COL_ADDRESS, COL_MODE, COL_NUM, COL_UNI, FixturesTab)
from gui.widgets.number_field import NumberField
from utils.fixture_copies import add_copy
from utils.free_places import place_copies

CTRL = Qt.KeyboardModifier.ControlModifier


def lamp(name, address, model="PAR ", modes=(("8", 8), ("51", 51)), **more):
    more.setdefault("groups", ["Pars"])
    return Fixture(universe=more.pop("universe", 1), address=address,
                   manufacturer="M", model=model, name=name, type="PAR",
                   current_mode=modes[0][0],
                   available_modes=[FixtureMode(*mode) for mode in modes],
                   **more)


@pytest.fixture
def rig():
    lamps = [*(lamp(f"P{n}", 1 + 8 * n, x=float(n)) for n in range(4)),
             lamp("Head", 41, "Head", (("8", 8), ("Big", 20)),
                  groups=["Heads"], y=2.0),
             lamp("Loose", 61, "Other", (("8", 8),), groups=[], y=2.0, x=2.0)]
    return Configuration(fixtures=lamps, groups={
        "Pars": FixtureGroup("Pars", lamps[:4], lighting_role="wash"),
        "Heads": FixtureGroup("Heads", [lamps[4]])})


@pytest.fixture
def tab(qapp, rig):
    window = QMainWindow()
    tab = FixturesTab(rig, window)
    window.setCentralWidget(tab)
    window.resize(1280, 720)
    window.show()
    QApplication.processEvents()
    yield tab
    window.close()
    window.deleteLater()


@pytest.fixture
def asked(monkeypatch):
    """What was asked; ``asked.answer`` is given."""
    class Asked(list):
        answer = QMessageBox.StandardButton.Yes

    asked = Asked()

    def question(_parent, title, text, _buttons, default):
        assert default == QMessageBox.StandardButton.No
        asked.append((title, text))
        return asked.answer
    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    return asked


def patch(tab):
    return [(f.universe, f.address, f.current_mode)
            for f in tab.config.fixtures]


def said(tab):
    return tab.window().statusBar().currentMessage()


def cells(tab, column):
    return [tab.table.item(row, column).text()
            for row in range(tab.table.rowCount())]


class TestDelete:
    @pytest.mark.parametrize("how", ["button", "key", "menu"])
    def test_all_that_are_selected_with_one_question(self, tab, asked, how):
        tab._select_rows([0, 2, 4])
        if how == "button":
            tab.remove_btn.click()
        elif how == "key":
            QTest.keyClick(tab.table, Qt.Key.Key_Delete)
        else:
            menu = tab._build_table_context_menu()
            next(a for a in menu.actions()
                 if a.text() == "Delete 3 fixtures").trigger()
        assert [title for title, _text in asked] == ["Delete Fixtures?"]
        assert "3 fixtures" in asked[0][1]
        assert [f.name for f in tab.config.fixtures] == ["P1", "P3", "Loose"]
        assert "Heads" not in tab.config.groups
        # The next one is selected, not the first of the list.
        assert tab._selected_fixture_rows() == [0]

    def test_no_leaves_everything(self, tab, asked):
        asked.answer = QMessageBox.StandardButton.No
        tab._select_rows([1])
        tab.remove_btn.click()
        assert asked[0][0] == "Delete Fixture?" and "P1" in asked[0][1]
        assert len(tab.config.fixtures) == 6
        assert tab.rig_undo.stack.count() == 0

    def test_not_while_a_cell_is_edited(self, tab, asked):
        tab._select_rows([1])
        tab.table.editItem(tab.table.item(1, COL_NUM))
        field = tab.table.findChild(NumberField)
        QTest.keyClicks(field, "5")
        for target in (field, tab.table):
            QTest.keyClick(target, Qt.Key.Key_Delete)
            QTest.keyClick(target, Qt.Key.Key_D, CTRL)
        assert not asked and len(tab.config.fixtures) == 6

    def test_equal_lamps_are_told_apart(self, tab, asked):
        """Two lamps with the same values: the selected one goes."""
        import copy
        twin = copy.deepcopy(tab.config.fixtures[0])
        tab.config.fixtures.append(twin)
        tab.save_to_config()
        tab.update_from_config(force=True)
        first = tab.config.fixtures[0]
        tab._select_rows([6])
        tab.remove_btn.click()
        assert tab.config.fixtures[0] is first
        assert not any(f is twin for f in tab.config.fixtures)


class TestDuplicate:
    @pytest.mark.parametrize("how", ["button", "key", "menu"])
    def test_all_that_are_selected(self, tab, how):
        tab._select_rows([1, 2, 4])
        if how == "button":
            tab.duplicate_btn.click()
        elif how == "key":
            QTest.keyClick(tab.table, Qt.Key.Key_D, CTRL)
        else:
            menu = tab._build_table_context_menu()
            next(a for a in menu.actions()
                 if a.text() == "Duplicate 3 fixtures").trigger()
        copies = tab.config.fixtures[6:]
        assert [(f.name, f.address, f.groups) for f in copies] == [
            ("P1 (Copy)", 33, ["Pars"]), ("P2 (Copy)", 49, ["Pars"]),
            ("Head (Copy)", 69, ["Heads"])]
        assert tab._selected_fixture_rows() == [6, 7, 8]
        assert tab.rig_undo.stack.count() == 1
        # All half a metre to the right.
        assert [(f.x, f.y) for f in copies] == [
            (1.5, 0.0), (2.5, 0.0), (0.5, 2.0)]

    def test_nothing_selected(self, tab, asked):
        tab.table.clearSelection()
        QTest.keyClick(tab.table, Qt.Key.Key_D, CTRL)
        QTest.keyClick(tab.table, Qt.Key.Key_Delete)
        assert len(tab.config.fixtures) == 6 and not asked

    def test_a_full_truss(self, tab):
        config = tab.config
        config.stage_layers = [StageLayer("T", 4.0)]
        config.stage_elements = [StageElement(
            "truss-straight", y=-2.0, width=0.3, depth=0.3, layer="T",
            element_id="t", z_height=4.0)]
        lamp = config.fixtures[0]
        lamp.x, lamp.y, lamp.z, lamp.docked_to, lamp.layer = (
            0.0, -2.0, 4.0, "t", "T")
        tab._select_rows([0])
        tab.duplicate_btn.click()
        copy = config.fixtures[-1]
        assert (copy.docked_to, copy.layer) == ("", "")
        assert (copy.x, copy.y) == (0.5, -2.0)
        assert said(tab) == "Copies that hang on no truss: 1"


class TestPlacesOfCopies:
    """utils/free_places.place_copies"""

    def copies(self, lamps, truss=None, stage=(10, 6)):
        config = Configuration(
            fixtures=list(lamps), stage_elements=[truss] if truss else [],
            stage_width=stage[0], stage_height=stage[1])
        pairs = [(add_copy(config, one), one) for one in lamps]
        place_copies(config, pairs)
        places = [(f.x, f.y, f.z) for f in config.fixtures]
        for n, (x, y, z) in enumerate(places):
            for other in places[:n]:
                assert abs(x - other[0]) + abs(y - other[1]) \
                    + abs(z - other[2]) >= 0.2 - 1e-6
        return [copy for copy, _one in pairs]

    def hung(self, *places):
        return [lamp(f"H{n}", 1 + 8 * n, x=x, y=y, z=z, docked_to="t",
                     layer="T", z_uses_group_default=False)
                for n, (x, y, z) in enumerate(places)]

    def test_a_tight_row_goes_behind(self):
        copies = self.copies([lamp(str(n), 1, x=n / 2, y=-1.0)
                              for n in range(4)])
        assert [(f.x, f.y) for f in copies] == [
            (n / 2, -0.5) for n in range(4)]

    def test_a_pile_is_spread(self):
        pile = [lamp(str(n), 1) for n in range(5)]
        config = Configuration(fixtures=list(pile))
        pairs = [(add_copy(config, one), one) for one in pile]
        place_copies(config, pairs)
        assert len({(f.x, f.y) for f, _one in pairs} | {(0.0, 0.0)}) == 6

    def test_not_over_the_edge_of_the_stage(self):
        copies = self.copies([lamp("a", 1, x=5.0, y=3.0)])
        assert [(f.x, f.y) for f in copies] == [(4.5, 3.0)]
        # But a side lamp stays beside the stage.
        copies = self.copies([lamp("a", 1, x=6.0, y=0.0)])
        assert [(f.x, f.y) for f in copies] == [(5.5, 0.0)]

    @pytest.mark.parametrize("rotation, place", [
        (0.0, (0.5, 0.0)), (180.0, (0.5, 0.0)), (90.0, (0.0, -0.5)),
        (30.0, (0.433, -0.25))])
    def test_along_a_truss(self, rotation, place):
        truss = StageElement("truss-straight", width=6.0, depth=0.3,
                             element_id="t", z_height=4.0, layer="T",
                             rotation=rotation)
        copy, = self.copies(self.hung((0.0, 0.0, 4.0)), truss)
        assert (copy.docked_to, copy.z) == ("t", 4.0)
        assert copy.x == pytest.approx(place[0], abs=1e-3)
        assert copy.y == pytest.approx(place[1], abs=1e-3)

    def test_an_evenly_filled_truss(self):
        """Between the lamps, one that would hang beyond the end elsewhere."""
        truss = StageElement("truss-straight", width=6.0, depth=0.3,
                             element_id="t", z_height=4.0, layer="T")
        copies = self.copies(self.hung(*(
            (n - 2.5, 0.0, 4.0) for n in range(6))), truss)
        assert [f.x for f in copies] == [n - 2.0 for n in range(6)]
        assert {f.docked_to for f in copies} == {"t"}

    @pytest.mark.parametrize("kind", ["truss-corner", "truss-circle"])
    def test_on_the_metal(self, kind):
        from utils.truss_shape import shape_of
        truss = StageElement(kind, width=3.0, depth=3.0, element_id="t",
                             z_height=4.0, layer="T")
        shape = shape_of(truss)
        copies = self.copies(self.hung(*(
            (x, -y, 4.0) for x, y in map(shape.at, (0.0, 1.0, 2.7)))), truss)
        for copy in copies:
            assert copy.docked_to == "t"
            assert shape.off(copy.x, -copy.y) < 1e-3

    def test_down_a_tower(self):
        tower = StageElement("truss-tower", x=2.0, width=0.3, depth=0.3,
                             element_id="t", z_height=3.0, layer="T")
        copies = self.copies(self.hung((2.0, 0.0, 3.0), (2.0, 0.0, 2.5)),
                             tower)
        assert [(f.x, f.y, f.z, f.docked_to) for f in copies] == [
            (2.0, 0.0, 2.0, "t"), (2.0, 0.0, 1.5, "t")]


class TestMode:
    def test_for_all_with_free_addresses(self, tab):
        tab._select_rows([0, 1, 2, 3])
        assert tab.insp_mode.currentText() == "8 (8ch)"
        tab.insp_mode.setCurrentIndex(1)
        assert patch(tab)[:4] == [
            (1, 69, "51"), (1, 120, "51"), (1, 171, "51"), (1, 222, "51")]
        assert patch(tab)[4:] == [(1, 41, "8"), (1, 61, "8")]
        assert cells(tab, COL_MODE)[:5] == ["51 CH"] * 4 + ["8 CH"]
        assert cells(tab, COL_ADDRESS)[0] == "069-119"
        assert "New address for 4 fixture(s)" in said(tab)
        assert not tab.conflict_label.isVisible()

    def test_a_row_outside_the_selection_alone(self, tab):
        tab._select_rows([0, 1])
        tab._select_rows([3])
        tab.insp_mode.setCurrentIndex(1)
        assert [mode for _u, _a, mode in patch(tab)] == [
            "8", "8", "8", "51", "8", "8"]

    def test_others_do_not_have_it(self, tab):
        """A mode of the same name of another model is another mode."""
        tab._select_rows([0, 1, 4, 5])
        combo = tab.insp_mode
        assert combo.currentIndex() == -1
        assert [combo.itemText(n) for n in range(combo.count())] == [
            "8 (8ch) · PAR ", "51 (51ch) · PAR ", "8 (8ch) · Head",
            "Big (20ch) · Head", "8 (8ch) · Other"]
        combo.setCurrentIndex(3)
        assert patch(tab) == [
            (1, 1, "8"), (1, 9, "8"), (1, 17, "8"), (1, 25, "8"),
            (1, 41, "Big"), (1, 61, "8")]
        assert said(tab).startswith("3 fixture(s) do not have this mode")
        # It has it already: nothing happens, but the app says why.
        tab.window().statusBar().clearMessage()
        tab.insp_mode.setCurrentIndex(3)
        assert said(tab).startswith("3 fixture(s) do not have this mode")
        assert tab.insp_mode.currentIndex() == -1
        assert tab.rig_undo.stack.count() == 1

    def test_a_lamp_of_the_model_without_it(self, tab):
        tab.config.fixtures[1].available_modes.pop()
        tab._select_rows([0, 1])
        tab.insp_mode.setCurrentIndex(1)
        assert [mode for *_, mode in patch(tab)[:2]] == ["51", "8"]
        assert "1 fixture(s) do not have this mode" in said(tab)

    def test_no_room(self, tab):
        tab.config.fixtures.append(lamp("Full", 100, "Big", (("m", 413),)))
        tab.update_from_config(force=True)
        before = patch(tab)
        tab._select_rows([0, 1, 2, 3])
        tab.insp_mode.setCurrentIndex(1)
        assert patch(tab) == before
        assert tab.insp_mode.currentText() == "8 (8ch)"
        assert said(tab) == ("Nothing was changed: no room for 204 channels "
                             "in universe 1.")
        assert tab.rig_undo.stack.count() == 0


class TestUniverse:
    def test_for_all_with_free_addresses(self, tab):
        tab.config.fixtures[5].universe = 2
        tab.config.fixtures[5].address = 5
        tab.update_from_config(force=True)
        tab._select_rows([0, 1, 5])
        assert tab.insp_universe.text() == "-"
        tab.insp_universe.setValue(2)
        assert patch(tab)[:2] == [(2, 13, "8"), (2, 21, "8")]
        assert patch(tab)[5] == (2, 5, "8")
        assert cells(tab, COL_UNI) == ["U2", "U2", "U1", "U1", "U1", "U2"]
        assert 2 in tab.config.universes

    def test_typed_it_counts_when_it_is_finished(self, tab):
        """On the way to 12 nothing goes through universe 1."""
        tab.config.fixtures[0].universe = 3
        tab.update_from_config(force=True)
        tab._select_rows([0])
        field = tab.insp_universe
        field.selectAll()
        QTest.keyClicks(field, "12")
        assert patch(tab)[0][0] == 3
        tab.take_typed()        # a save
        assert patch(tab)[0][0] == 12
        assert set(tab.config.universes) == {1, 12}
        assert tab.rig_undo.stack.count() == 1

    def test_passing_a_universe_leaves_no_mark(self, tab):
        """With the arrow over a universe where the address is taken."""
        tab.config.fixtures[5].universe = 2
        tab.config.fixtures[5].address = 1
        tab.update_from_config(force=True)
        tab.save_to_config()
        tab._select_rows([0])
        tab.insp_universe.stepUp()
        assert patch(tab)[0] == (2, 9, "8")
        tab.insp_universe.stepUp()
        assert patch(tab)[0] == (3, 1, "8")
        # An address typed since counts.
        tab.insp_address.setValue(100)
        tab.insp_universe.stepDown()
        assert patch(tab)[0] == (2, 100, "8")

    def test_no_room(self, tab):
        tab.config.fixtures.append(
            lamp("Full", 1, "Big", (("m", 500),), universe=2))
        tab.update_from_config(force=True)
        tab._select_rows([0, 1])
        before = patch(tab)
        tab.insp_universe.setValue(2)
        assert patch(tab) == before
        assert tab.insp_universe.value() == 1
        assert "no room for 16 channels in universe 2" in said(tab)

    def test_the_arrows_go_past_a_full_one(self, tab):
        for universe in (2, 3):
            tab.config.fixtures.append(
                lamp("Full", 1, "Big", (("m", 512),), universe=universe))
        tab.update_from_config(force=True)
        tab._select_rows([0])
        tab.insp_universe.stepUp()
        assert patch(tab)[0] == (4, 1, "8")
        assert said(tab) == "Left out, no room: U2-U3."
        tab.insp_universe.stepDown()
        assert patch(tab)[0] == (1, 1, "8")

    def test_the_arrows_with_no_room_anywhere(self, tab):
        tab.config.fixtures += [
            lamp("Full", 1, "Big", (("m", 512),), universe=universe)
            for universe in range(2, 17)]
        tab.update_from_config(force=True)
        tab._select_rows([0])
        before = patch(tab)
        tab.insp_universe.stepUp()
        assert patch(tab) == before and tab.insp_universe.value() == 1
        assert "no room for 8 channels in universe 2" in said(tab)

    def test_no_way_to_universe_0(self, tab):
        """It took the ArtNet number of universe 1, for good."""
        from utils.artnet.arbiter import universe_mapping_from_config
        tab.save_to_config()
        tab._select_rows([0])
        before = patch(tab)
        field = tab.insp_universe
        field.stepDown()
        field.selectAll()
        QTest.keyClicks(field, "0")
        QTest.keyClick(field, Qt.Key.Key_Return)
        assert patch(tab) == before and set(tab.config.universes) == {1}
        assert universe_mapping_from_config(tab.config) == {1: 0}

    def test_a_lamp_in_universe_0_is_shown(self, tab):
        tab.config.fixtures[0].universe = 0
        tab.update_from_config(force=True)
        tab._select_rows([0])
        assert tab.insp_universe.text() == "0"
        tab._select_rows([0, 1])
        assert tab.insp_universe.text() == "-"
        tab._select_rows([0])
        tab.insp_universe.stepUp()
        assert patch(tab)[0][0] == 1
        tab.insp_universe.stepDown()
        assert patch(tab)[0][0] == 1

    def test_a_walk_leaves_no_universe_behind(self, tab):
        """An empty one on the way took the number of universe 3, and each
        step of the walk needed an undo of its own."""
        from config.models import Universe
        from utils.artnet.arbiter import universe_mapping_from_config
        tab.config.universes = {uid: Universe(uid, str(uid), {
            "plugin": "ArtNet", "line": "0", "parameters": {
                "ip": "127.0.0.5", "subnet": "0", "universe": wire}})
            for uid, wire in ((1, "0"), (3, "1"))}
        before = dict(tab.config.universes)
        tab._select_rows([0, 1])
        for _ in range(2):
            tab.insp_universe.stepUp()
        assert universe_mapping_from_config(tab.config) == {1: 0, 3: 1}
        for _ in range(4):
            tab.insp_universe.stepUp()
        assert set(tab.config.universes) == {1, 3, 7}
        assert tab.rig_undo.stack.count() == 1
        tab.rig_undo.undo()
        assert tab.config.universes == before
        assert patch(tab)[:2] == [(1, 1, "8"), (1, 9, "8")]
        tab.rig_undo.redo()
        assert set(tab.config.universes) == {1, 3, 7}
        assert patch(tab)[:2] == [(7, 1, "8"), (7, 9, "8")]

    def test_a_walk_and_back_is_no_step(self, tab):
        tab.save_to_config()
        tab._select_rows([0])
        for step in ("stepUp", "stepUp", "stepDown", "stepDown"):
            getattr(tab.insp_universe, step)()
        assert patch(tab)[0] == (1, 1, "8")
        assert set(tab.config.universes) == {1}
        assert tab.rig_undo.stack.count() == 0

    def test_a_universe_that_was_there_stays(self, tab):
        """Also when it is empty and only passed."""
        from config.models import Universe
        tab.config.universes[2] = Universe(2, "Spare", {"plugin": "ArtNet"})
        tab._select_rows([0])
        for _ in range(2):
            tab.insp_universe.stepUp()
        assert set(tab.config.universes) == {1, 2, 3}

    def test_a_high_universe_is_shown(self, tab):
        tab.config.fixtures[0].universe = 20
        tab.update_from_config(force=True)
        tab._select_rows([0])
        assert tab.insp_universe.value() == 20


class TestRole:
    def test_for_the_groups_of_all(self, tab):
        tab._select_rows([0, 1, 4, 5])
        assert tab.insp_role.currentIndex() == -1
        tab.insp_role.setCurrentText("key")
        assert {name: group.lighting_role for name, group
                in tab.config.groups.items()} == {
            "Pars": "key", "Heads": "key"}
        assert said(tab) == ("1 fixture(s) are in no group and have no "
                             "role.")
        assert tab.rig_undo.stack.count() == 1

    def test_a_lamp_without_a_group_shows_no_role(self, tab):
        """No group had to change, and the box showed the role for both."""
        tab._select_rows([0, 5])
        assert tab.insp_role.currentIndex() == -1
        tab.insp_role.setCurrentText("wash")
        assert tab.insp_role.currentIndex() == -1
        assert "1 fixture(s) are in no group" in said(tab)


class TestTheKeysAfterwards:
    """The rows were outlined, but a button had the focus: Del and Ctrl+D did
    nothing."""

    @pytest.fixture(autouse=True)
    def with_focus(self, tab):
        tab.window().activateWindow()
        assert QTest.qWaitForWindowActive(tab.window())

    def test_after_the_duplicate_button(self, tab, asked):
        tab._select_rows([1])
        tab.duplicate_btn.setFocus()
        tab.duplicate_btn.click()
        QTest.keyClick(tab.window().focusWidget(), Qt.Key.Key_Delete)
        assert "P1 (Copy)" in asked[0][1]
        assert len(tab.config.fixtures) == 6

    def test_after_the_delete_button(self, tab, asked):
        tab._select_rows([1])
        tab.remove_btn.setFocus()
        tab.remove_btn.click()
        QTest.keyClick(tab.window().focusWidget(), Qt.Key.Key_D, CTRL)
        assert tab.config.fixtures[-1].name == "P2 (Copy)"

    def test_after_adding(self, tab, monkeypatch):
        """The new ones are selected, as copies are."""
        from PyQt6.QtWidgets import QDialog
        from gui.dialogs import fixture_browser_dialog as browser
        from tests.unit.test_fixture_browser import PAR_QXF

        monkeypatch.setattr(browser.FixtureBrowserDialog, "exec",
                            lambda self: QDialog.DialogCode.Accepted)
        monkeypatch.setattr(browser.FixtureBrowserDialog, "selection",
                            lambda self: (PAR_QXF, 2, None))
        tab.add_btn.setFocus()
        tab._add_fixture()
        assert tab._selected_fixture_rows() == [6, 7]
        QTest.keyClick(tab.window().focusWidget(), Qt.Key.Key_D, CTRL)
        assert len(tab.config.fixtures) == 10


class TestTheInspector:
    @pytest.mark.parametrize("name", [
        "insp_mode", "insp_universe", "insp_address", "insp_group",
        "insp_role"])
    def test_the_wheel_changes_nothing_by_the_way(self, tab, name):
        """Scrolled over without a click, it changed all selected fixtures.
        With the focus the wheel still works."""
        tab.window().activateWindow()
        assert QTest.qWaitForWindowActive(tab.window())
        tab.config.fixtures[0].universe = 3
        tab.update_from_config(force=True)
        tab._select_rows([0])
        field = getattr(tab, name)

        def turn(notches):
            middle = QPointF(field.rect().center())
            QApplication.sendEvent(field, QWheelEvent(
                middle, QPointF(field.mapToGlobal(middle)), QPoint(),
                QPoint(0, 120 * notches), Qt.MouseButton.NoButton,
                Qt.KeyboardModifier.NoModifier,
                Qt.ScrollPhase.NoScrollPhase, False))

        def state():
            return patch(tab), {name: group.lighting_role for name, group
                                in tab.config.groups.items()}, [
                list(f.groups) for f in tab.config.fixtures]
        assert not field.focusPolicy() & Qt.FocusPolicy.WheelFocus \
            & ~Qt.FocusPolicy.StrongFocus
        tab.table.setFocus()
        before = state()
        for notches in (-1, 1, 1):
            turn(notches)
        assert state() == before
        field.setFocus()
        turn(1)
        if state() == before:       # the first entry already
            turn(-1)
        assert state() != before

    def test_the_status_bar_stays_on_a_small_screen(self, tab):
        """Two rows of capabilities made the window higher than 720 pixels,
        and what the app answers stands at its lower edge."""
        from gui.widgets.chip import Chip
        from tests.unit.test_fixture_browser import SPOT_QXF
        tab._add_fixtures_from_qxf(SPOT_QXF, 1)
        for text in ("PAN/TILT", "GOBO", "SHUTTER", "PRISM", "COLOUR WHEEL",
                     "RGBW", "ZOOM", "FOCUS", "FROST", "IRIS"):
            tab._caps_flow.addWidget(Chip(text, variant="neutral"))
        QApplication.processEvents()
        # Two rows, however large the font of this computer is.
        assert len({chip.y() for chip in
                    tab._caps_container.findChildren(Chip)}) >= 2
        # The shell above and below the tab takes 145 pixels.
        assert tab.minimumSizeHint().height() <= 720 - 145 - 40
        # What the inspector cannot show is there to scroll to.
        tab.window().resize(1280, 400)
        QApplication.processEvents()
        area = tab.inspector_area
        assert area.verticalScrollBar().maximum() > 0
        assert tab.remove_btn.visibleRegion().contains(
            tab.remove_btn.rect().center())

    def test_what_they_share(self, tab):
        tab._select_rows([0, 1])
        assert tab.inspector_title.text() == "2 FIXTURES"
        assert tab.insp_position.text() == "X -   Y 0.00   Z 3.00 m"
        assert not tab.insp_name.isEnabled()
        assert not tab.insp_address.isEnabled()
        assert tab.insp_address.text() == "-"
        assert tab.insp_universe.value() == 1
        assert tab.insp_role.currentText() == "wash"
        tab._select_rows([1])
        assert tab.insp_name.text() == "P1" and tab.insp_name.isEnabled()
        assert tab.insp_address.value() == 9
        assert tab.insp_address.minimum() == 1

    def test_a_field_with_the_cursor_follows_the_selection(self, tab):
        """A click on a group takes no focus: the modes stayed those of the
        fixture before, and one was chosen for the other."""
        tab._select_rows([0])
        tab.window().activateWindow()
        tab.insp_mode.setFocus()
        tab._on_group_row_clicked("Heads")
        assert tab.insp_mode.itemText(1) == "Big (20ch)"

    def test_the_primary_group_of_all(self, tab):
        tab.config.fixtures[0].groups.append("Heads")
        tab._update_groups()
        tab._select_rows([0, 1, 5])
        assert tab.insp_group.currentIndex() == -1
        tab.insp_group.setCurrentText("Heads")
        assert [tab.config.fixtures[n].groups for n in (0, 1, 5)] == [
            ["Heads"]] * 3
