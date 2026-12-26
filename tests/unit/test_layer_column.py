"""The LAYER column of the table on the Fixtures tab, and what new lamps do
there while a layer is active on the Stage tab (stage 8 of
docs/stage-setup-plan.md). With undo and through the window:
tests/e2e/test_fixtures_undo.py.
"""

import pytest
from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import QApplication, QMenu

from config.models import (
    Configuration, Fixture, FixtureGroup, FixtureMode, StageElement,
    StageLayer)
from gui.tabs.fixtures_tab import (
    COL_FIXTURE, COL_LAYER, COLUMN_WIDTHS, FIXTURE_WIDTH, FixturesTab)


def lamp(n, layer="", **more):
    return Fixture(universe=1, address=1 + 4 * n, manufacturer="M", model="X",
                   name=f"PAR {n}", groups=["Pars"], type="PAR",
                   current_mode="Std", x=float(n), y=0.0, layer=layer,
                   available_modes=[FixtureMode(name="Std", channels=4)],
                   **more)


@pytest.fixture
def tab(qapp):
    lamps = [lamp(0), lamp(1, "Ground"), lamp(2, "Truss 1", docked_to="t",
                                               z=4.0,
                                               z_uses_group_default=False)]
    tab = FixturesTab(Configuration(
        fixtures=lamps, groups={"Pars": FixtureGroup(
            "Pars", list(lamps), default_z_height=2.5)},
        stage_layers=[StageLayer("Truss 1", 4.0), StageLayer("Ground", 0.0),
                      StageLayer("B&O", 2.0)],
        stage_elements=[StageElement(
            "truss-straight", width=6.0, depth=0.3, label="Truss 1",
            layer="Truss 1", element_id="t", z_height=4.0)]), None)
    tab.update_from_config()
    tab.resize(1280, 500)
    tab.show()
    QApplication.processEvents()
    yield tab
    tab.close()
    tab.deleteLater()


def column(tab):
    return [tab.table.item(row, COL_LAYER).text()
            for row in range(tab.table.rowCount())]


def entries(menu):
    return [(a.text(), a.isChecked()) for a in menu.actions()
            if not a.isSeparator()]


def layer_menu(tab):
    """The submenu of the right-click menu, and what holds it."""
    menu = tab._build_table_context_menu()
    return menu, next(a for a in menu.actions()
                      if "to layer" in a.text())


def places(tab):
    return [(f.layer, f.docked_to, f.get_effective_z(
        tab.config.groups["Pars"])) for f in tab.config.fixtures]


class TestChoosing:
    def test_shows_the_layers(self, tab):
        assert column(tab) == ["", "Ground", "Truss 1"]

    def test_from_the_menu_for_all_selected_rows(self, tab):
        tab._select_rows([0, 2])
        menu, action = layer_menu(tab)
        assert action.text() == "Assign 2 to layer"
        assert entries(action.menu()) == [
            ("Ground (0 m)", False), ("B&&O (2 m)", False),
            ("Truss 1 (4 m)", False), ("None", False)]
        action.menu().actions()[1].trigger()
        assert column(tab) == ["B&O", "Ground", "B&O"]
        assert places(tab) == [
            ("B&O", "", 2.0), ("Ground", "", 2.5), ("B&O", "", 2.0)]
        assert tab._selected_fixture_rows() == [0, 2]
        assert tab.rig_undo.stack.count() == 1
        assert tab.rig_undo.stack.undoText() == "Set layer of 2 fixtures"

    def test_the_present_one_is_checked_and_no_step(self, tab):
        tab._select_rows([1])
        menu, action = layer_menu(tab)
        assert action.text() == "Assign to layer"
        assert [text for text, on in entries(action.menu()) if on] == [
            "Ground (0 m)"]
        tab._select_rows([0])
        menu, action = layer_menu(tab)
        assert entries(action.menu())[-1] == ("None", True)
        action.menu().actions()[-1].trigger()
        assert tab.rig_undo.stack.count() == 0

    def test_none_takes_it_off_and_leaves_the_height(self, tab):
        tab._select_rows([2])
        menu, action = layer_menu(tab)
        action.menu().actions()[-1].trigger()
        assert places(tab)[2] == ("", "", 4.0)

    def test_on_the_layer_of_its_truss_it_keeps_hanging(self, tab):
        tab._select_rows([1, 2])
        menu, action = layer_menu(tab)
        action.menu().actions()[2].trigger()
        assert places(tab)[1:] == [("Truss 1", "", 4.0), ("Truss 1", "t", 4.0)]

    def test_hidden_ones_are_struck_out(self, tab):
        tab.config.get_stage_layer("B&O").visible = False
        tab._select_rows([0])
        menu, action = layer_menu(tab)
        assert [a.text() for a in action.menu().actions()
                if a.font().strikeOut()] == ["B&&O (2 m)"]

    def test_a_double_click_on_the_cell(self, tab, monkeypatch):
        opened = []
        monkeypatch.setattr(QMenu, "exec", lambda menu, *_: (
            opened.append(entries(menu)), menu.actions()[0].trigger()))
        viewport = tab.table.viewport()
        for col in (COL_LAYER, COL_FIXTURE):
            point = QPointF(tab.table.visualItemRect(
                tab.table.item(0, col)).center())
            for kind in (QEvent.Type.MouseButtonPress,
                         QEvent.Type.MouseButtonRelease,
                         QEvent.Type.MouseButtonDblClick):
                QApplication.sendEvent(viewport, QMouseEvent(
                    kind, point, QPointF(viewport.mapToGlobal(
                        point.toPoint())), Qt.MouseButton.LeftButton,
                    Qt.MouseButton.LeftButton,
                    Qt.KeyboardModifier.NoModifier))
        assert len(opened) == 1 and column(tab)[0] == "Ground"

    def test_without_layers_there_is_nothing_to_choose(self, tab):
        tab.config.stage_layers.clear()
        menu = tab._build_table_context_menu()
        assert not any("to layer" in a.text() for a in menu.actions())
        tab.table.cellDoubleClicked.emit(0, COL_LAYER)      # no QMenu.exec


class TestTheLook:
    def test_a_hidden_layer_is_struck_out(self, tab):
        tab.config.get_stage_layer("Ground").visible = False
        tab._refresh_layer_column()
        cells = [tab.table.item(row, COL_LAYER) for row in range(3)]
        assert [c.font().strikeOut() for c in cells] == [False, True, False]
        assert cells[1].foreground().color() != cells[2].foreground().color()
        assert cells[1].toolTip() == "Ground\nHidden, its DMX goes on."
        tab._refresh_all_row_visuals()
        assert cells[1].foreground().color() != cells[2].foreground().color()

    @pytest.mark.parametrize("width", [1280, 1400, 1700])
    def test_the_columns_fit_the_window(self, tab, width):
        tab.resize(width, 500)
        QApplication.processEvents()
        table = tab.table
        assert table.horizontalScrollBar().maximum() == 0
        widths = {c: table.columnWidth(c) for c in COLUMN_WIDTHS}
        assert table.columnWidth(COL_FIXTURE) >= min(
            FIXTURE_WIDTH, table.viewport().width() - sum(widths.values()))
        assert table.columnWidth(COL_FIXTURE) > 100
        assert all(least <= widths[c] <= most
                   for c, (most, least) in COLUMN_WIDTHS.items())
        if width == 1700:
            assert all(widths[c] == most
                       for c, (most, _) in COLUMN_WIDTHS.items())

    def test_a_width_of_the_user_stays(self, tab):
        tab.table.horizontalHeader().resizeSection(COL_LAYER, 77)
        tab.resize(1700, 500)
        QApplication.processEvents()
        assert tab.table.columnWidth(COL_LAYER) == 77


class TestNewLamps:
    def test_a_copy_goes_on_the_active_layer(self, tab):
        tab.active_layer = lambda: "Truss 1"
        for row, name in enumerate(("PAR 0", "PAR 1", "PAR 2")):
            tab._select_rows([row])
            tab.duplicate_btn.click()
            copy = tab.config.fixtures[-1]
            # One on no layer can be hung on the active truss as it is.
            assert (copy.layer, copy.docked_to, copy.z) == (
                ("", "", copy.z) if row == 0 else ("Truss 1", "", 4.0)), name
        tab.active_layer = lambda: "B&O"
        tab._select_rows([0])
        tab.duplicate_btn.click()
        assert (tab.config.fixtures[-1].layer,
                tab.config.fixtures[-1].z) == ("B&O", 2.0)

    def test_a_copy_that_comes_off_a_tower_keeps_its_height(self, tab):
        """As on the plan: test_active_layer.py."""
        tab.config.stage_elements[0].kind = "truss-tower"
        tab.config.fixtures[2].z = 1.5
        tab.active_layer = lambda: "Truss 1"
        tab._select_rows([2])
        tab.duplicate_btn.click()
        copy = tab.config.fixtures[-1]
        assert (copy.layer, copy.docked_to, copy.z) == ("Truss 1", "", 1.5)

    def test_with_all_it_is_as_before(self, tab):
        for row, layer in enumerate(("", "Ground")):
            tab._select_rows([row])
            tab.duplicate_btn.click()
            assert tab.config.fixtures[-1].layer == layer
