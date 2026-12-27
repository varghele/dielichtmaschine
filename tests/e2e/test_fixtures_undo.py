"""Undo of everything that changes the project on the Fixtures tab
(gui/stage_undo.py, docs/stage-setup-plan.md), through the real MainWindow. The list is the one of the Stage tab: tests/e2e/test_stage_undo.py
has its rig, its hand and everything that is done on the plan."""
from __future__ import annotations

import pytest
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QMenu

from config.models import (
    Configuration, FixtureGroup, FixtureMode, MatrixGrid, primary_group)
from gui.tabs.fixtures_tab import (
    COL_ADDRESS, COL_FIXTURE, COL_GROUP, COL_LAYER, COL_MODE, COL_NUM,
    COL_UNI)
from gui.widgets.number_field import NumberField
from utils.dmx_conflicts import fixture_channel_count, lint_dmx_addresses
from tests.e2e.conftest import (
    MH_MODEL, PAR_MODEL, TAB_FIXTURES, TAB_STAGE, goto_tab)
from tests.e2e.test_output_follows_rig import (
    LEVEL, Wire, fake_audio_input, make_config, open_config, par, play,
    settle, start_auto, wait_for)
from tests.e2e.test_stage_undo import (     # noqa: F401 (fixtures)
    _lamp, at_work, key_in_menu, press_undo, rig, shows_the_project,
    slot_errors, whole, yes)


def rig_with_groups():
    """The rig of the Stage tab, and: lamps in two groups, a group with a
    grid and rows by hand, one with a single lamp, an empty one, a lamp in no
    group, one in a universe that was deleted, and a full universe."""
    config = rig()
    lamps = {f.name: f for f in config.fixtures}
    loose = _lamp("Loose", 4.0, -2.0, 60)
    loose.groups = []
    solo = _lamp("Solo", 4.0, -1.0, 70)
    solo.groups = ["Single"]
    dark = _lamp("Dark", 4.0, 0.0, 1)
    dark.groups, dark.universe = ["Pars"], 4
    last = _lamp("Last", 4.0, 1.0, 1)
    last.groups, last.universe = [], 3
    last.current_mode = last.available_modes[0].name = "Full"
    last.available_modes[0].channels = 512
    config.fixtures += [loose, solo, dark, last]
    config.groups["Pars"].fixtures.append(dark)
    surface = [lamps["Hung 2"], lamps["MH 1"], lamps["PAR 1"]]
    for lamp in surface:
        lamp.groups.append("Surface")
    config.groups["Surface"] = FixtureGroup(
        "Surface", surface, color="#123456", lighting_role="accent",
        export_intensity=170, matrix=MatrixGrid(rows={"MH 1": 2}))
    config.groups["Single"] = FixtureGroup(
        "Single", [solo], color="#654321", default_z_height=1.25)
    config.groups["Nobody"] = FixtureGroup("Nobody", [])
    config.ensure_universes_for_fixtures()
    config.remove_universe(4)
    return config


@pytest.fixture
def hand(main_window, tmp_path, dialogs, menus, inputs, yes,    # noqa: F811
         monkeypatch):
    def choose(menu, *_):
        chosen = menus._exec(menu)
        if chosen is not None:
            chosen.trigger()        # as the real one does
        return chosen
    monkeypatch.setattr(QMenu, "exec", choose)
    hand = at_work(main_window, tmp_path, rig_with_groups(), dialogs, menus,
                   inputs)
    goto_tab(main_window, TAB_FIXTURES)
    # The table is filled a moment after the tab is shown.
    assert wait_for(lambda: table(hand).table.rowCount() == 11)
    yield hand
    main_window.hide()


def table(hand):
    return hand.window.fixtures_tab


def select(hand, *names):
    tab = table(hand)
    tab._select_rows([row for row, f in enumerate(hand.config.fixtures)
                      if f.name in names])


def selected(hand):
    tab = table(hand)
    return [hand.config.fixtures[row].name
            for row in tab._selected_fixture_rows()]


def rename(hand, name, enter=True):
    field = table(hand).insp_name
    field.selectAll()
    QTest.keyClicks(field, name)
    if enter:
        QTest.keyClick(field, Qt.Key.Key_Return)


def renamed_elsewhere(hand, lamp, name):
    """By something that is no step."""
    old, lamp.name = lamp.name, name
    for group in hand.config.groups.values():
        group.fixture_renamed(old, name)
    table(hand).update_from_config(force=True)


def button(name, which):
    def act(hand):
        select(hand, name)
        getattr(table(hand), which).click()
    return act


def menu(name, entry):
    """Right-click the row and choose."""
    def act(hand):
        hand.menus.choose(entry)
        menu_at(hand, name)
    return act


def menu_at(hand, name):
    tab = table(hand)
    row = next(row for row, f in enumerate(hand.config.fixtures)
               if f.name == name)
    QApplication.processEvents()        # the rows get their places
    tab.table.customContextMenuRequested.emit(
        tab.table.visualItemRect(tab.table.item(row, COL_FIXTURE)).center())


def group_menu(name, entry):
    def act(hand):
        hand.menus.choose(entry)
        table(hand)._show_group_context_menu(name, QPoint(0, 0))
    return act


def assign(group, *names):
    """Assign to group in the menu of the selected rows ("" = Ungroup)."""
    def act(hand):
        select(hand, *names)
        table(hand)._assign_selected_to_group(group)
    return act


def layer(entry, *names):
    """Choose a layer in the menu of the selected rows."""
    def act(hand):
        select(hand, *names)
        hand.menus.choose(entry)
        cell = table(hand)._selected_fixture_row()
        table(hand).table.cellDoubleClicked.emit(cell, COL_LAYER)
    return act


def type_a_number(name, text):
    """Double-click the # cell and type."""
    def act(hand):
        tab = table(hand)
        select(hand, name)
        row = tab._selected_fixture_row()
        tab.table.cellDoubleClicked.emit(row, COL_NUM)
        field = tab.table.findChild(NumberField)
        QTest.keyClicks(field, text)
        QTest.keyClick(field, Qt.Key.Key_Return)
        QApplication.processEvents()
    return act


def on_the_active(name, act):
    """While a layer is active on the Stage tab."""
    def run(hand):
        hand.tab._set_active_layer(name)
        act(hand)
        assert {f.layer for f in hand.config.fixtures[11:]} == {name}
    return run


def add(model, count):
    """Add Fixture..., choose in the list and say how many."""
    def fill(dialog):
        rows = [dialog.list_widget.item(n)
                for n in range(dialog.list_widget.count())]
        dialog.list_widget.setCurrentItem(
            next(row for row in rows
                 if model.strip() in row.text().replace("-", " ")))
        dialog.quantity_spin.setValue(count)
        return QDialog.DialogCode.Accepted

    def act(hand):
        hand.dialogs.on("FixtureBrowserDialog", fill)
        table(hand).add_btn.click()
    return act


#: what: (the action, the name of its step)
ACTIONS = {
    "add a lamp": (add(PAR_MODEL, 1), f"Add {PAR_MODEL}"),
    "add lamps": (add(PAR_MODEL, 5), "Add 5 fixtures"),
    "add lamps into a new universe": (add(MH_MODEL, 64), "Add 64 fixtures"),
    "delete a lamp": (button("PAR 2", "remove_btn"), "Delete PAR 2"),
    "delete from the menu": (menu("Loose", "Delete"), "Delete Loose"),
    "delete a hung lamp in two groups": (
        button("Hung 2", "remove_btn"), "Delete Hung 2"),
    "delete a lamp of the grid": (button("MH 1", "remove_btn"), "Delete MH 1"),
    "delete the only lamp of a group": (
        button("Solo", "remove_btn"), "Delete Solo"),
    "delete the only lamp of a deleted universe": (
        button("Dark", "remove_btn"), "Delete Dark"),
    "duplicate a lamp": (button("PAR 1", "duplicate_btn"), "Duplicate PAR 1"),
    "duplicate from the menu": (
        menu("Hung 1", "Duplicate"), "Duplicate Hung 1"),
    "duplicate into a new universe": (
        button("Last", "duplicate_btn"), "Duplicate Last"),
    "delete a group": (group_menu("Pars", "Delete group"), "Delete Pars"),
    "delete a second group": (
        group_menu("Surface", "Delete group"), "Delete Surface"),
    "delete a group of one": (
        group_menu("Single", "Delete group"), "Delete Single"),
    "delete an empty group": (
        group_menu("Nobody", "Delete group"), "Delete Nobody"),
    "duplicate a group": (
        group_menu("Surface", "Duplicate group"), "Duplicate Surface"),
    "add a group": (
        lambda h: table(h)._create_group("Extra", "accent"), "Add Extra"),
    "assign to a group": (
        assign("Surface", "PAR 1", "PAR 3", "Loose"),
        "Set groups of 2 fixtures"),
    "take out of a group": (
        assign("Surface", "PAR 1", "MH 1"), "Set groups of 2 fixtures"),
    "assign to a new group": (
        lambda h: (h.inputs.answer("New Group", "Fresh"),
                   select(h, "PAR 2", "Loose"),
                   table(h)._assign_selected_to_new_group()),
        "Set groups of 2 fixtures"),
    "ungroup": (assign("", "Hung 2", "Loose"), "Set groups of Hung 2"),
    "the last lamp leaves its group": (
        assign("Single", "Solo"), "Set groups of Solo"),
    "make primary": (
        lambda h: (select(h, "PAR 1"),
                   table(h)._make_selected_primary("Surface")),
        "Set primary group of PAR 1"),
    "layer of a lamp": (
        layer("Empty (2 m)", "PAR 1"), "Set layer of PAR 1"),
    "layer of several lamps": (
        layer("Ground (0 m)", "PAR 1", "Hung 1", "MH 1"),
        "Set layer of 3 fixtures"),
    "no layer for a hung lamp": (
        layer("None", "Hung 2"), "Set layer of Hung 2"),
    "add lamps to the active layer": (
        on_the_active("Truss 1", add(PAR_MODEL, 3)), "Add 3 fixtures"),
    "duplicate to the active layer": (
        on_the_active("Truss 1", button("Hung 1", "duplicate_btn")),
        "Duplicate Hung 1"),
    "number selected lamps": (
        lambda h: (select(h, "PAR 1", "MH 1"),
                   h.menus.choose("Number 2 fixtures"),
                   menu_at(h, "MH 1")), "Number 2 fixtures"),
    "number all lamps": (
        menu("PAR 1", "Number all fixtures"), "Number 11 fixtures"),
    "type a number": (type_a_number("PAR 2", "12"), "Set number of PAR 2"),
    "duplicate a lamp with a number": (
        lambda h: (h.view.number_fixtures(h.config.fixtures),
                   h.undo_list.clear(), h.window._mark_config_clean(),
                   setattr(h, "before", whole(h.window)),
                   button("PAR 1", "duplicate_btn")(h)), "Duplicate PAR 1"),
    "primary group in the inspector": (
        lambda h: (select(h, "MH 1"),
                   table(h).insp_group.setCurrentText("Pars")),
        "Set primary group of MH 1"),
}


def two_modes(hand):
    """As if the PARs could do more than one mode from the start, two of
    them in a group with a role."""
    for lamp in hand.config.fixtures:
        if lamp.model == PAR_MODEL and lamp.name != "Last":
            lamp.available_modes = [
                *lamp.available_modes, FixtureMode("Wide", 40)]
    hand.config.groups["Pars"].lighting_role = "wash"
    table(hand).save_to_config()
    table(hand).update_from_config(force=True)
    hand.window._mark_config_clean()
    hand.before = whole(hand.window)


def set_mode(text, *names):
    def act(hand):
        two_modes(hand)
        select(hand, *names)
        combo = table(hand).insp_mode
        combo.setCurrentIndex(combo.findText(text))
    return act


def set_universe(number, *names):
    """Typed, as a user does it."""
    def act(hand):
        select(hand, *names)
        field = table(hand).insp_universe
        field.selectAll()
        QTest.keyClicks(field, str(number))
        QTest.keyClick(field, Qt.Key.Key_Return)
    return act


def set_role(role, *names):
    def act(hand):
        two_modes(hand)
        select(hand, *names)
        table(hand).insp_role.setCurrentText(role)
    return act


def key(key, *names, modifiers=Qt.KeyboardModifier.NoModifier):
    """Press a key in the table."""
    def act(hand):
        select(hand, *names)
        QTest.keyClick(table(hand).table, key, modifiers)
    return act


DELETE = Qt.Key.Key_Delete
CTRL = Qt.KeyboardModifier.ControlModifier

ACTIONS.update({
    "delete several lamps with the key": (
        key(DELETE, "PAR 1", "PAR 3", "Hung 2", "Solo"), "Delete 4 fixtures"),
    "delete all lamps but one": (
        key(DELETE, *(f.name for f in rig().fixtures), "Solo", "Dark", "Last"),
        "Delete 10 fixtures"),
    "duplicate several lamps with the key": (
        key(Qt.Key.Key_D, "PAR 1", "Hung 1", "Hung 2", "MH 1", "Dark",
            modifiers=CTRL), "Duplicate 5 fixtures"),
    "duplicate with an active layer": (
        lambda h: (h.tab._set_active_layer("Ground"),
                   key(Qt.Key.Key_D, "PAR 1", "PAR 3", "Hung 1",
                       modifiers=CTRL)(h)), "Duplicate 3 fixtures"),
    "mode of a lamp": (set_mode("Wide (40ch)", "PAR 2"), "Set mode of PAR 2"),
    "mode of several lamps": (
        set_mode("Wide (40ch)", "PAR 1", "PAR 2", "Hung 1", "Hung 2"),
        "Set mode of 4 fixtures"),
    "mode of one of two models": (
        set_mode(f"Wide (40ch) · {PAR_MODEL}", "PAR 1", "PAR 2", "MH 1"),
        "Set mode of 2 fixtures"),
    "universe of a lamp": (
        set_universe(2, "PAR 1"), "Set universe of PAR 1"),
    "universe of several lamps": (
        set_universe(12, "PAR 1", "Hung 1", "MH 2", "Dark"),
        "Set universe of 4 fixtures"),
    "universe with the arrows, past new and full ones": (
        lambda h: (select(h, "PAR 1", "PAR 2"),
                   [table(h).insp_universe.stepUp() for _ in range(6)]),
        "Set universe of 2 fixtures"),
    "role of a lamp": (set_role("key", "MH 1"), "Set role of Heads"),
    "role of several lamps": (
        set_role("texture", "PAR 1", "PAR 2", "MH 1", "Loose"),
        "Set role of 2 groups"),
    "primary group of several lamps": (
        lambda h: (select(h, "PAR 1", "PAR 2", "MH 1"),
                   table(h).insp_group.setCurrentText("Surface")),
        "Set primary group of 3 fixtures"),
})


def from_here(hand):
    """What was done so far belongs to the project as it was opened."""
    table(hand).save_to_config()
    table(hand).update_from_config(force=True)
    hand.window._write_tabs_to_config()
    hand.undo_list.clear()
    hand.window._mark_config_clean()
    hand.before = whole(hand.window)


def set_name(old, new):
    def act(hand):
        select(hand, old)
        rename(hand, new)
    return act


def type_an_address(hand, address, enter=True):
    field = table(hand).insp_address
    field.selectAll()
    QTest.keyClicks(field, str(address))
    if enter:
        QTest.keyClick(field, Qt.Key.Key_Return)


def set_address(name, address):
    def act(hand):
        select(hand, name)
        type_an_address(hand, address)
    return act


def tangled(act):
    """With three lamps on one address and one behind the end."""
    def run(hand):
        for name, address in (("PAR 1", 40), ("PAR 2", 40), ("Solo", 510)):
            hand.lamp(name).address = address
        from_here(hand)
        act(hand)
    return run


SPATIAL = "Order spatially (stage X, Y)"


def order_by_hand_again(hand):
    hand.config.groups["Surface"].sort_spatially()
    from_here(hand)
    group_menu("Surface", SPATIAL)(hand)


def matrix_grid(name, work, answer=QDialog.DialogCode.Accepted):
    """Matrix grid... in the menu of the group, ``work(dialog)`` in it."""
    def act(hand):
        hand.dialogs.on("MatrixGridDialog",
                        lambda dialog: (work(dialog), answer)[1])
        group_menu(name, "Matrix grid...")(hand)
    return act


def a_row_down(dialog):
    dialog.view.select([1])
    dialog.down_btn.click()


ACTIONS.update({
    "name of a lamp": (set_name("PAR 2", "Twin"), "Rename Twin"),
    "name of a lamp of the grid": (set_name("MH 1", "Lead"), "Rename Lead"),
    "name that another lamp has": (
        set_name("MH 1", "Hung 2"), "Rename Hung 2"),
    "address of a lamp": (
        set_address("PAR 1", 200), "Set address of PAR 1"),
    "address on that of another lamp": (
        set_address("PAR 1", 40), "Set address of PAR 1"),
    "address with the arrows": (
        lambda h: (select(h, "PAR 2"),
                   [table(h).insp_address.stepUp() for _ in range(9)]),
        "Set address of PAR 2"),
    "order of a group": (group_menu("Surface", SPATIAL),
                         "Set order of Surface"),
    "order of a group by hand": (order_by_hand_again, "Set order of Surface"),
    "matrix grid of a group": (
        matrix_grid("Heads", a_row_down), "Set matrix grid of Heads"),
    "rows of a matrix grid": (
        matrix_grid("Surface", a_row_down), "Set matrix grid of Surface"),
    "no matrix grid": (
        matrix_grid("Surface", lambda d: d.use_check.setChecked(False)),
        "Set matrix grid of Surface"),
    "untangle addresses": (
        tangled(menu("MH 1", "Untangle addresses")), "Untangle addresses"),
    "compact addresses": (
        tangled(menu("MH 1", "Compact addresses")), "Compact addresses"),
})


def shows_the_table(hand):
    """The table, the group rows and the inspector show the project."""
    tab, config = table(hand), hand.config
    assert [tab.table.item(row, COL_FIXTURE).text()
            for row in range(tab.table.rowCount())] == [
                f.name for f in config.fixtures]
    for row, lamp in enumerate(config.fixtures):
        shown = tab.table.item(row, COL_GROUP).text()
        assert (shown.split(" · ") if lamp.groups else []) == [
            name.upper() for name in lamp.groups] or not lamp.groups
        assert tab.table.item(row, COL_ADDRESS).text().startswith(
            f"{lamp.address:03d}")
        assert tab.table.item(row, COL_UNI).text() == f"U{lamp.universe}"
        assert tab.table.item(row, COL_MODE).text() \
            == f"{fixture_channel_count(lamp)} CH"
        assert tab.table.item(row, COL_LAYER).text() == lamp.layer
        assert tab.table.item(row, COL_NUM).text() == str(lamp.number or "")
    rows = [tab._groups_layout.itemAt(n).widget()
            for n in range(tab._groups_layout.count())]
    assert [row._group_name for row in rows] == list(config.groups)
    lamps = [config.fixtures[row] for row in tab._selected_fixture_rows()]
    lamp = lamps[0]
    assert (tab.insp_universe.text() == f"{lamp.universe}") == (
        len({f.universe for f in lamps}) == 1)
    assert (tab.insp_mode.currentIndex() >= 0) == (
        len({(f.model, f.current_mode) for f in lamps}) == 1)
    roles = {getattr(primary_group(config, f), "lighting_role", "")
             for f in lamps}
    assert (tab.insp_role.currentIndex() >= 0) == (len(roles) == 1)
    assert tab.insp_role.currentText() in ("", *roles)
    if len(lamps) > 1:
        assert tab.inspector_title.text().lower() == f"{len(lamps)} fixtures"
        assert not tab.insp_name.isEnabled()
        return
    assert tab.insp_name.text() == lamp.name
    assert tab.insp_address.value() == lamp.address
    assert f"Z {lamp.get_effective_z(primary_group(config, lamp)):.2f}" \
        in tab.insp_position.text()


@pytest.mark.parametrize("name", ACTIONS)
def test_every_action(hand, name):
    act, text = ACTIONS[name]
    window = hand.window
    hand.before = whole(window)
    objects = {id(x) for x in (*hand.config.fixtures,
                               *hand.config.groups.values())}
    assert not window.is_config_dirty()

    act(hand)
    QApplication.processEvents()
    after, before = whole(window), hand.before
    assert after[0] != before[0]
    assert hand.undo_list.count() == 1
    assert window.undo_action.text() == f"Undo {text}"
    for _ in range(2):
        assert hand.key("undo") == f"Undone: {text}"
        assert whole(window)[0] == before[0]
        assert not window.is_config_dirty()
        assert {id(x) for x in (*hand.config.fixtures,
                                *hand.config.groups.values())} == objects
        shows_the_project(hand)
        shows_the_table(hand)
        assert hand.key("redo") == f"Redone: {text}"
        assert whole(window)[0] == after[0]
        assert window.is_config_dirty()
        shows_the_project(hand)
        shows_the_table(hand)
    window._write_tabs_to_config()              # as a save would
    hand.key("undo")
    window._write_tabs_to_config()
    assert whole(window)[0] == before[0]
    assert not window.is_config_dirty()


def test_new_lamps_stand_in_a_row_that_can_be_dragged(hand):
    """Added, seen on the Stage tab, hung together: the old lamps stay."""
    old = [(f.x, f.y) for f in hand.config.fixtures]
    add(PAR_MODEL, 4)(hand)
    new = hand.config.fixtures[-4:]
    assert [(f.x, f.y) for f in hand.config.fixtures[:-4]] == old
    assert {f.y for f in new} == {-2.5}
    assert [b.x - a.x for a, b in zip(new, new[1:])] == [1.0] * 3
    goto_tab(hand.window, TAB_STAGE)
    hand.view.fit_to_stage()
    QApplication.processEvents()
    hand.select(*(f.name for f in new))
    middle = new[1]
    hand.drag((middle.x, middle.y), (middle.x, 2.0))
    assert [bool(f.docked_to) for f in new] == [abs(f.x) <= 3.3 for f in new]
    assert any(f.docked_to for f in new)
    shows_the_project(hand)
    assert hand.undo_list.count() == 2


def test_one_list_with_the_stage_tab(hand):
    """Deleted, moved and duplicated in turns, all the way back and forward."""
    window = hand.window
    states = [whole(window)[0]]

    def on_the_stage(act):
        goto_tab(window, TAB_STAGE)
        hand.view.fit_to_stage()
        QApplication.processEvents()
        act()
        goto_tab(window, TAB_FIXTURES)
    for act in (
            lambda: on_the_stage(lambda: hand.drag((-3, -1), (-2, 0))),
            lambda: button("PAR 1", "duplicate_btn")(hand),
            lambda: group_menu("Surface", "Delete group")(hand),
            lambda: on_the_stage(lambda: hand.menu(
                "Truss 1", "Delete element")),
            lambda: button("Hung 1", "remove_btn")(hand),
            lambda: button("PAR 1", "remove_btn")(hand),
            lambda: group_menu("Pars", "Delete group")(hand)):
        act()
        QApplication.processEvents()
        window._write_tabs_to_config()
        states.append(whole(window)[0])
        assert hand.undo_list.count() == len(states) - 1, \
            window.undo_action.text()
    for state in reversed(states[:-1]):
        hand.key("undo")
        window._write_tabs_to_config()
        assert whole(window)[0] == state
        shows_the_table(hand)
    for state in states[1:]:
        hand.key("redo")
        window._write_tabs_to_config()
        assert whole(window)[0] == state


def test_the_songs_still_aim_at_the_group(hand):
    """Deleting a group leaves the lanes alone, so undo finds them."""
    window = hand.window
    lanes = [lane for song in hand.config.songs.values()
             for lane in song.timeline_data.lanes]
    group_menu("Heads", "Delete group")(hand)
    assert [lane.fixture_targets for lane in lanes] == [["Heads"]] * 2
    hand.key("undo")
    from utils.target_resolver import resolve_targets_unique
    assert [f.name for f in resolve_targets_unique(
        lanes[0].fixture_targets, window.config)] == ["MH 1", "MH 2"]


def there_and_back(hand):
    select(hand, "PAR 1")
    table(hand).insp_address.stepUp()
    table(hand).insp_address.stepDown()


def typed_and_taken_back(hand):
    select(hand, "PAR 1")
    rename(hand, "Twin", enter=False)
    press_undo(hand, table(hand).insp_name)
    table(hand).remove_btn.setFocus()


@pytest.mark.parametrize("act", [
    set_name("PAR 1", "PAR 1"), set_address("PAR 1", 1), there_and_back,
    typed_and_taken_back,
    matrix_grid("Heads", a_row_down, QDialog.DialogCode.Rejected),
    matrix_grid("Surface", lambda dialog: None),
    lambda h: (select(h, "PAR 1"), table(h)._untangle_addresses()),
], ids=["the same name", "the same address", "address there and back",
        "typed and taken back", "cancelled grid", "the same grid",
        "nothing to untangle"])
def test_no_step(hand, act):
    act(hand)
    QApplication.processEvents()
    assert hand.undo_list.count() == 0
    assert not hand.window.is_config_dirty()
    shows_the_table(hand)


class TestNameAndAddressCountWhenTheyAreFinished:
    """Each is one step, whatever ends the typing."""

    def finish(self, hand, how):
        window, tab = hand.window, table(hand)
        if how == "another field":
            tab.insp_mode.setFocus()
        elif how == "another row":
            select(hand, "MH 1")
        elif how == "a click on a group":
            row = next(
                row for row in (tab._groups_layout.itemAt(n).widget()
                                for n in range(tab._groups_layout.count()))
                if row._group_name == "Heads")
            QTest.mouseClick(row, Qt.MouseButton.LeftButton)
            assert selected(hand) == ["MH 1", "MH 2"]
        elif how == "another tab":
            goto_tab(window, TAB_STAGE)
        elif how == "a save":
            window._write_tabs_to_config()
        QApplication.processEvents()

    @pytest.mark.parametrize("how", [
        "another field", "another row", "a click on a group", "another tab",
        "a save"])
    @pytest.mark.parametrize("what", ["name", "address"])
    def test_what_ends_it(self, hand, what, how):
        lamp, head = hand.lamp("PAR 2"), hand.lamp("MH 1")
        others = [(f.name, f.address) for f in hand.config.fixtures
                  if f is not lamp]
        select(hand, "PAR 2")
        field = getattr(table(hand), f"insp_{what}")
        hand.window.activateWindow()
        field.setFocus()
        QApplication.processEvents()
        assert field.hasFocus()
        if what == "name":
            rename(hand, "Twin", enter=False)
        else:
            type_an_address(hand, 300, enter=False)
        assert (lamp.name, lamp.address) == ("PAR 2", 7)
        assert hand.undo_list.count() == 0
        self.finish(hand, how)
        assert (lamp.name, lamp.address) == (
            ("Twin", 7) if what == "name" else ("PAR 2", 300))
        assert [(f.name, f.address) for f in hand.config.fixtures
                if f is not lamp] == others
        assert head.name == "MH 1"
        assert hand.undo_list.count() == 1
        hand.key("undo")
        assert (lamp.name, lamp.address) == ("PAR 2", 7)
        assert hand.undo_list.index() == 0
        goto_tab(hand.window, TAB_FIXTURES)
        shows_the_table(hand)

    def test_each_name_is_a_step(self, hand):
        select(hand, "PAR 1")
        for name in ("One", "Two", "Three"):
            rename(hand, name)
        assert hand.undo_list.count() == 3
        assert hand.key("undo") == "Undone: Rename Three"
        assert hand.config.fixtures[0].name == "Two"

    @pytest.mark.parametrize("name", ["", "  "])
    def test_a_lamp_without_a_name_is_called_by_its_model(self, hand, name):
        select(hand, "PAR 2")
        table(hand).insp_name.selectAll()
        QTest.keyClick(table(hand).insp_name, Qt.Key.Key_Delete)
        QTest.keyClicks(table(hand).insp_name, name)
        QTest.keyClick(table(hand).insp_name, Qt.Key.Key_Return)
        assert hand.config.fixtures[1].name == name
        assert hand.window.undo_action.text() == f"Undo Rename {PAR_MODEL}"
        hand.key("undo")
        assert hand.config.fixtures[1].name == "PAR 2"

    @pytest.mark.parametrize("between", ["nothing", "a save"])
    def test_the_order_by_place_follows_the_name(self, hand, between):
        """Two lamps on one place, one above the other: the name decides.
        The next save sorts them, and the undo has to sort them back."""
        first, second = hand.lamp("PAR 1"), hand.lamp("PAR 2")
        second.x, second.y = first.x, first.y
        pars = hand.config.groups["Pars"]
        hand.tab.update_from_config()
        from_here(hand)

        def order():
            return [lamp for lamp in pars.fixtures if lamp in (first, second)]
        assert pars.order_mode == "spatial" and order()[0] is first
        select(hand, "PAR 1")
        rename(hand, "Zed")
        if between == "a save":
            hand.window._write_tabs_to_config()
            assert order()[0] is second
        hand.key("undo")
        assert order()[0] is first
        assert whole(hand.window) == hand.before
        assert not hand.window.is_config_dirty()

    def test_a_pause_with_the_arrows(self, hand, monkeypatch):
        now = [100.0]
        monkeypatch.setattr("gui.stage_undo.time.monotonic", lambda: now[0])
        select(hand, "PAR 1")
        field = table(hand).insp_address
        for _ in range(4):
            now[0] += 0.1
            field.stepUp()
        now[0] += 5.0
        field.stepUp()
        assert hand.undo_list.count() == 2
        select(hand, "PAR 2")
        field.stepUp()
        assert hand.undo_list.count() == 3
        for _ in range(3):
            hand.key("undo")
        assert [f.address for f in hand.config.fixtures[:2]] == [1, 7]

    def test_a_name_on_the_way_leaves_the_rows_of_others(self, hand):
        """Letter by letter "Hung 23" went through "Hung 2", which got the
        row of the renamed lamp in the grid."""
        grid = hand.config.groups["Surface"].matrix
        grid.rows = {"MH 1": 2, "Hung 2": 1}
        select(hand, "MH 1")
        rename(hand, "Hung 23")
        assert grid.rows == {"Hung 2": 1, "Hung 23": 2}
        hand.key("undo")
        assert grid.rows == {"MH 1": 2, "Hung 2": 1}

    def test_an_undo_from_the_menu_while_typing(self, hand):
        """What was typed is not given to the lamp that is shown next."""
        button("PAR 1", "remove_btn")(hand)
        select(hand, "MH 1")
        rename(hand, "Half", enter=False)
        hand.window.undo_action.trigger()
        QApplication.processEvents()
        assert "Half" not in [f.name for f in hand.config.fixtures]
        assert table(hand).insp_name.text() == "PAR 1"
        assert hand.undo_list.canRedo()


def test_a_place_in_a_group_follows(hand):
    """Lanes that point at Group:N mean another lamp after a new order."""
    from utils.target_resolver import resolve_target

    def first():
        return resolve_target("Surface:0", hand.window.config)[0].name
    assert first() == "Hung 2"
    group_menu("Surface", SPATIAL)(hand)
    assert first() == "MH 1"
    hand.key("undo")
    assert first() == "Hung 2"
    hand.window._write_tabs_to_config()
    assert first() == "Hung 2"
    hand.key("redo")
    assert first() == "MH 1"


def test_nothing_selected_is_no_step(hand):
    table(hand).table.clearSelection()
    table(hand)._remove_fixture()
    group_menu("Nobody", None)
    assert hand.undo_list.count() == 0


class TestChangedInBetween:
    def test_other_lamps_keep_what_they_got(self, hand):
        """Address, name, mode, a new lamp, another group, a grid."""
        config, tab = hand.config, table(hand)
        button("PAR 2", "remove_btn")(hand)
        renamed_elsewhere(hand, config.fixtures[0], "Renamed")
        config.fixtures[0].address = 200
        config.fixtures[1].groups.append("Surface")     # PAR 3, no step
        surface = config.groups["Surface"]
        surface.set_manual_order([f.name for f in surface.fixtures])
        new = _lamp("New", 0.5, -2.0, 300)
        config.fixtures.append(new)
        tab.save_to_config()
        config.groups["Pars"].matrix = grid = MatrixGrid()
        hand.key("undo")
        assert [f.name for f in config.fixtures[:3]] == [
            "Renamed", "PAR 2", "PAR 3"]
        assert config.fixtures[-1] is new
        assert config.fixtures[0].address == 200
        assert config.fixtures[2].groups == ["Pars", "Surface"]
        assert config.groups["Pars"].matrix is grid
        for group in config.groups.values():
            assert group.fixture_order == [f.name for f in group.fixtures]
            assert {id(f) for f in group.fixtures} == {
                id(f) for f in config.fixtures if group.name in f.groups}
        before = whole(hand.window)[0]
        hand.window._write_tabs_to_config()
        assert [g["fixture_order"] for g in before["groups"].values()] == [
            g.fixture_order for g in config.groups.values()]
        shows_the_table(hand)

    def test_a_renamed_lamp_keeps_its_place_in_the_group(self, hand):
        """The order by hand goes by name."""
        config, tab = hand.config, table(hand)
        select(hand, "Hung 2")
        tab.remove_btn.click()
        renamed_elsewhere(hand, hand.lamp("MH 1"), "First head")
        hand.key("undo")
        hand.window._write_tabs_to_config()
        assert [f.name for f in config.groups["Surface"].fixtures] == [
            "Hung 2", "First head", "PAR 1"]

    def test_the_copy_keeps_its_edits_for_redo(self, hand):
        button("PAR 1", "duplicate_btn")(hand)
        copy = hand.config.fixtures[-1]
        renamed_elsewhere(hand, copy, "Twin")
        copy.address = 400
        assert hand.key("undo") == "Undone: Duplicate PAR 1"
        assert "Twin" not in [f.name for f in hand.config.fixtures]
        hand.key("redo")
        assert (hand.config.fixtures[-1].name,
                hand.config.fixtures[-1].address) == ("Twin", 400)

    def test_a_copy_that_was_renamed_and_patched(self, hand):
        """All of it steps: all the way back and forward."""
        before = whole(hand.window)[0]
        button("PAR 1", "duplicate_btn")(hand)
        select(hand, "PAR 1 (Copy)")
        rename(hand, "Twin")
        type_an_address(hand, 400)
        after = whole(hand.window)[0]
        assert [hand.key("undo") for _ in range(3)] == [
            "Undone: Set address of Twin", "Undone: Rename Twin",
            "Undone: Duplicate PAR 1"]
        assert whole(hand.window)[0] == before
        for _ in range(3):
            hand.key("redo")
        assert whole(hand.window)[0] == after

    def test_a_universe_in_use_stays(self, hand):
        """It came with the copy; another lamp was patched there since."""
        config, tab = hand.config, table(hand)
        button("Last", "duplicate_btn")(hand)
        number = config.fixtures[-1].universe
        config.universes[number].output["parameters"]["ip"] = "127.0.0.9"
        config.fixtures[0].universe = number    # by something that is no step
        tab.update_from_config()
        hand.key("undo")
        assert len(config.fixtures) == 11
        assert config.universes[number].output["parameters"]["ip"] \
            == "127.0.0.9"
        hand.key("redo")
        assert config.fixtures[-1].universe == number
        assert list(config.universes).count(number) == 1

    def test_a_universe_deleted_since_is_made_again(self, hand):
        config = hand.config
        button("Last", "remove_btn")(hand)
        config.remove_universe(3)
        hand.key("undo")
        assert 3 in config.universes and not hand.config.dark_universes() - {4}

    def test_refused_when_its_group_is_gone(self, hand):
        """The only other lamp left the group, which is dropped then."""
        config, tab = hand.config, table(hand)
        button("MH 2", "remove_btn")(hand)
        lamp = next(f for f in config.fixtures if f.name == "MH 1")
        lamp.groups[:] = ["Pars"]       # by something that is no step
        tab.save_to_config()
        assert "Heads" not in config.groups
        before = whole(hand.window)
        assert "Heads is no longer in the project" in hand.key("undo")
        assert whole(hand.window) == before
        assert hand.undo_list.count() == 0

    def test_refused_when_the_name_is_taken(self, hand):
        group_menu("Single", "Delete group")(hand)
        hand.config.groups["Single"] = FixtureGroup("Single", [])
        before = whole(hand.window)
        assert "Nothing was changed" in hand.key("undo")
        assert whole(hand.window) == before


    def test_a_copy_that_got_another_group(self, hand):
        """The usual way to use Duplicate. It could not be taken back, and
        the whole list was lost."""
        before = whole(hand.window)[0]
        button("PAR 1", "duplicate_btn")(hand)
        assign("Single", "PAR 1 (Copy)")(hand)
        assert hand.key("undo") == "Undone: Set groups of PAR 1 (Copy)"
        assert hand.key("undo") == "Undone: Duplicate PAR 1"
        assert whole(hand.window)[0] == before
        hand.key("redo")
        hand.key("redo")
        assert hand.config.fixtures[-1] in hand.config.groups["Single"].fixtures

    def test_the_primary_group_picked_since_stays(self, hand):
        group_menu("Surface", "Delete group")(hand)
        lamp = hand.config.fixtures[0]
        lamp.groups[:] = ["Heads"]      # by something that is no step
        table(hand).save_to_config()
        assert hand.key("undo") == "Undone: Delete Surface"
        assert lamp.groups == ["Heads", "Surface"]


class TestTheKeyInAField:
    """The field first, but only while it has something to take back."""

    @pytest.mark.parametrize("field", ["insp_name", "insp_address"])
    def test_goes_on_to_the_list(self, hand, field):
        button("PAR 1", "duplicate_btn")(hand)
        widget = getattr(table(hand), field)
        press_undo(hand, widget)
        assert len(hand.config.fixtures) == 11

    def test_the_field_first(self, hand):
        tab = table(hand)
        button("PAR 1", "duplicate_btn")(hand)
        select(hand, "PAR 2")
        rename(hand, "Twin", enter=False)
        press_undo(hand, tab.insp_name)
        assert "PAR 2" in [f.name for f in hand.config.fixtures]
        assert len(hand.config.fixtures) == 12
        press_undo(hand, tab.insp_name)
        assert len(hand.config.fixtures) == 11


    @pytest.mark.parametrize("how", ["enter", "arrow"])
    @pytest.mark.parametrize("what", ["name", "address"])
    def test_finished_typing_is_a_step_of_the_list(self, hand, what, how):
        select(hand, "PAR 2")
        lamp, tab = hand.lamp("PAR 2"), table(hand)
        field = tab.insp_name if what == "name" else tab.insp_address
        if what == "name":
            rename(hand, "Twin")
        elif how == "enter":
            type_an_address(hand, 300)
        else:
            field.stepUp()
        assert (lamp.name, lamp.address) != ("PAR 2", 7)
        press_undo(hand, field)
        assert (lamp.name, lamp.address) == ("PAR 2", 7)
        assert hand.undo_list.index() == 0
        shows_the_table(hand)
        press_undo(hand, field, Qt.Key.Key_Y)
        assert (lamp.name, lamp.address) != ("PAR 2", 7)


class TestAMenuIsOpen:
    def test_the_key_waits(self, hand, monkeypatch):
        """The menu is for the row that was clicked: with the lamps built
        anew under it, Delete took another one."""
        button("PAR 2", "remove_btn")(hand)
        monkeypatch.setattr(QMenu, "exec", key_in_menu(hand, "Delete"))
        menu_at(hand, "Hung 1")
        names = [f.name for f in hand.config.fixtures]
        assert "Hung 1" not in names and "PAR 2" not in names
        assert hand.undo_list.count() == 2


@pytest.mark.parametrize("what", [
    "delete a lamp", "name of a lamp", "address of a lamp",
    "order of a group", "matrix grid of a group", "compact addresses"])
def test_everything_is_refreshed_once(hand, monkeypatch, what):
    calls = []
    for owner, name in ((hand.window.stage_tab, "update_from_config"),
                        (hand.window, "on_visualizer_config_changed"),
                        (hand.window, "sync_output_rig")):
        real = getattr(owner, name)
        monkeypatch.setattr(owner, name, lambda real=real, name=name: (
            calls.append(name), real())[1])
    ACTIONS[what][0](hand)
    calls.clear()
    hand.key("undo")
    assert sorted(calls) == ["on_visualizer_config_changed",
                             "sync_output_rig", "update_from_config"]


class TestSelection:
    def test_what_came_back_is_selected(self, hand):
        button("PAR 3", "remove_btn")(hand)
        select(hand, "MH 1", "MH 2")
        hand.key("undo")
        assert selected(hand) == ["PAR 3"]
        select(hand, "MH 1", "MH 2")
        hand.key("redo")
        assert selected(hand) == ["MH 1", "MH 2"]

    def test_a_move_selects_the_row_and_shows_the_place(self, hand):
        goto_tab(hand.window, TAB_STAGE)
        hand.view.fit_to_stage()
        QApplication.processEvents()
        hand.drag((-3, -1), (-2, 0))
        goto_tab(hand.window, TAB_FIXTURES)
        select(hand, "MH 1")
        hand.key("undo")
        assert selected(hand) == ["PAR 1"]
        assert "X -3.00" in table(hand).insp_position.text()

    def test_the_group_is_highlighted(self, hand):
        group_menu("Surface", "Delete group")(hand)
        hand.key("undo")
        assert table(hand)._selected_group == "Surface"

    def test_the_field_with_the_cursor_shows_the_lamp_too(self, hand):
        """Otherwise the next letter would rename another lamp."""
        tab = table(hand)
        button("PAR 1", "remove_btn")(hand)
        select(hand, "MH 1")
        hand.window.activateWindow()
        tab.insp_name.setFocus()
        QApplication.processEvents()
        assert tab.insp_name.hasFocus()
        hand.window.undo_action.trigger()
        assert tab.insp_name.text() == "PAR 1"
        QTest.keyClick(tab.insp_name, Qt.Key.Key_End)
        QTest.keyClicks(tab.insp_name, "x")
        QTest.keyClick(tab.insp_name, Qt.Key.Key_Return)
        assert [f.name for f in hand.config.fixtures if "x" in f.name] == [
            "PAR 1x"]


# -- what is not in the project ----------------------------------------------

class TestLevels:
    def test_a_group_comes_back_as_dim_as_it_was(self, hand):
        window = hand.window
        state, auto = window.live_tab.state, window.auto_tab
        riff = auto._riff_constraints._rudiment_names[0]
        auto.update_from_config()
        state.set_submaster("Pars", 40)
        auto._on_intensity_bar("Pars", 0.3)
        auto._riff_constraints.set_constraint("Pars", {riff})
        group_menu("Pars", "Delete group")(hand)
        auto.update_from_config()               # looked at in between
        assert "Pars" not in state.submasters
        hand.key("undo")
        assert state.submasters["Pars"] == 40
        assert auto.group_settings("Pars") == (30, {riff})
        assert auto._group_rows["Pars"].percent_label.text() == "30%"
        state.set_submaster("Pars", 55)
        hand.key("redo")
        hand.key("undo")
        assert state.submasters["Pars"] == 55

    def test_what_ran_on_it_stays_off_and_is_named(self, hand):
        state = hand.window.live_tab.state
        state.set_selection(["Pars"])
        state.stage_colour("red")
        group_menu("Pars", "Delete group")(hand)
        assert "Pars" not in state.colours
        said = hand.key("undo")
        assert said.startswith("Undone: Delete Pars · Not back on the Live")
        assert said.endswith("of Pars")
        assert "Pars" not in state.colours


# -- the running output ------------------------------------------------------

@pytest.fixture
def playing(main_window, monkeypatch):
    """Two PARs in a running song, on the Fixtures tab."""
    wire = Wire()
    monkeypatch.setattr("utils.artnet.arbiter.ArtNetSender", wire.sender)
    open_config(main_window, make_config(
        [par("P1", 1), par("P2", 11)], ip="127.0.0.5"))
    main_window.shows_tab.artnet_enabled = True
    goto_tab(main_window, 4)
    main_window.wire = wire
    main_window.lamp = lambda address: wire.value(address, ip="127.0.0.5")
    yield main_window
    if getattr(main_window, "_output_arbiter", None) is not None:
        main_window._output_arbiter.shutdown()


class TestTheRunningOutput:
    def lamp(self, window, address, level):
        return wait_for(lambda: window.lamp(address) == level)

    def test_follows_a_lamp(self, playing):
        window, tab = playing, playing.fixtures_tab
        play(window)
        assert self.lamp(window, 1, LEVEL) and self.lamp(window, 11, LEVEL)
        tab.update_from_config(force=True)
        tab.delete_fixtures([window.config.fixtures[1]])
        assert self.lamp(window, 11, 0)
        window.config.fixtures[0].address = 31      # and elsewhere
        window.on_groups_changed()
        assert self.lamp(window, 31, LEVEL)
        window.rig_undo.undo()
        assert self.lamp(window, 11, LEVEL)
        assert window.lamp(31) == LEVEL and window.lamp(1) == 0
        window.rig_undo.redo()
        assert self.lamp(window, 11, 0)
        assert settle(window.wire)

    def test_follows_a_copy(self, playing):
        window, tab = playing, playing.fixtures_tab
        play(window)
        tab.update_from_config(force=True)
        tab._select_rows([0])
        tab.duplicate_btn.click()
        address = window.config.fixtures[-1].address
        assert self.lamp(window, address, LEVEL)
        window.rig_undo.undo()
        assert self.lamp(window, address, 0)
        window.rig_undo.redo()
        assert self.lamp(window, address, LEVEL)

    def test_follows_an_address(self, playing):
        window, tab = playing, playing.fixtures_tab
        play(window)
        assert self.lamp(window, 1, LEVEL)
        tab.update_from_config(force=True)
        tab._select_rows([0])
        for _ in range(3):
            tab.insp_address.stepUp()
        assert self.lamp(window, 4, LEVEL) and self.lamp(window, 1, 0)
        window.rig_undo.undo()
        assert self.lamp(window, 1, LEVEL)
        window.rig_undo.redo()
        assert self.lamp(window, 4, LEVEL)
        tab._compact_addresses()
        assert self.lamp(window, 1, LEVEL) and self.lamp(window, 7, LEVEL)
        window.rig_undo.undo()
        assert self.lamp(window, 4, LEVEL) and self.lamp(window, 11, LEVEL)
        window.config.fixtures[1].address = 6       # over the first one
        window.on_groups_changed()
        tab._untangle_addresses()
        assert self.lamp(window, 10, LEVEL)
        window.rig_undo.undo()
        assert self.lamp(window, 10, 0)     # both use channel 6 again
        assert settle(window.wire)

    def test_follows_the_order_of_a_group(self, playing):
        """The lane plays the first lamp of the group."""
        window, tab = playing, playing.fixtures_tab
        first, second = window.config.fixtures
        first.x, second.x = 2.0, -2.0
        lane = window.config.songs["Song"].timeline_data.lanes[0]
        lane.fixture_targets = ["Pars:0"]
        open_config(window, window.config)
        play(window)
        assert self.lamp(window, 1, LEVEL)
        assert window.lamp(11) != LEVEL
        tab._set_group_order_mode("Pars", True)
        assert self.lamp(window, 11, LEVEL)
        assert wait_for(lambda: window.lamp(1) != LEVEL)
        window.rig_undo.undo()
        assert self.lamp(window, 1, LEVEL)
        assert wait_for(lambda: window.lamp(11) != LEVEL)
        window.rig_undo.redo()
        assert self.lamp(window, 11, LEVEL)
        assert settle(window.wire)

    def test_follows_another_universe_and_mode(self, playing):
        """Both PARs at once, there, back and there again."""
        window, tab = playing, playing.fixtures_tab
        for lamp in window.config.fixtures:
            lamp.available_modes.append(FixtureMode("8 Channel", 8))
        play(window)
        tab.update_from_config(force=True)
        tab._select_rows([0, 1])

        def at(address, universe):
            return window.wire.value(address, universe=universe - 1,
                                     ip="127.0.0.5")
        tab.insp_universe.setValue(3)
        assert wait_for(lambda: at(1, 3) == at(11, 3) == LEVEL)
        assert wait_for(lambda: at(1, 1) == at(11, 1) == 0)
        window.config.fixtures[1].address = 7       # so that it has to move
        window.on_groups_changed()
        tab.insp_mode.setCurrentIndex(1)
        assert [(f.address, f.current_mode) for f in window.config.fixtures] \
            == [(1, "8 Channel"), (9, "8 Channel")]
        assert wait_for(lambda: tab.insp_mode.currentText()
                        == "8 Channel (8ch)" and at(7, 3) != LEVEL)
        window.rig_undo.undo()
        assert self.lamp(window, 1, 0)
        assert wait_for(lambda: at(1, 3) == at(7, 3) == LEVEL)
        assert settle(window.wire)

    def test_follows_a_group(self, playing):
        window, tab = playing, playing.fixtures_tab
        play(window)
        assert self.lamp(window, 1, LEVEL)
        tab._delete_group("Pars")
        assert wait_for(lambda: window.lamp(1) != LEVEL)
        window.rig_undo.undo()
        assert self.lamp(window, 1, LEVEL) and self.lamp(window, 11, LEVEL)
        assert window.lamp(2) == 255                # red

    def test_auto_plays_the_group_at_its_level(self, playing, monkeypatch):
        fake_audio_input(monkeypatch)
        window = playing
        assert start_auto(window, ip="127.0.0.6")
        try:
            window.auto_tab._on_intensity_bar("Pars", 0.25)
            engine = window.auto_tab._engine
            assert engine._group_submasters == {"Pars": 0.25}
            window.fixtures_tab._delete_group("Pars")
            assert engine._group_submasters == {}
            window.rig_undo.undo()
            assert engine._group_submasters == {"Pars": 0.25}
        finally:
            window.auto_tab._stop_btn.click()


def test_the_layer_column_follows_the_stage_tab(hand):
    """Hung, moved to another layer, a layer renamed, hidden, and all of it
    taken back while the table is shown."""
    def column():
        goto_tab(hand.window, TAB_FIXTURES)
        shows_the_table(hand)
        tab = table(hand).table
        return {tab.item(row, COL_FIXTURE).text():
                (tab.item(row, COL_LAYER).text(),
                 tab.item(row, COL_LAYER).font().strikeOut())
                for row in range(tab.rowCount())}
    assert column()["PAR 1"] == ("", False)
    goto_tab(hand.window, TAB_STAGE)
    hand.view.fit_to_stage()
    QApplication.processEvents()
    hand.drag((-3, -1), (0, 2))
    assert column()["PAR 1"] == ("Truss 1", False)
    goto_tab(hand.window, TAB_STAGE)
    hand.layer_dialog("Edit Stage Layer", name="Sky", height=5.0)
    hand.layer("Truss 1", hand.tab.edit_layer_btn)
    hand.tab._set_layer_visible("Sky", False)
    assert column()["PAR 1"] == ("Sky", True)
    hand.key("undo")
    shows_the_table(hand)
    hand.key("undo")
    shows_the_table(hand)
    assert column()["PAR 1"] == ("", False)


def test_the_layer_in_the_table_is_the_one_in_the_panel(hand):
    """The same lamps, the same layer, on both tabs: the same project."""
    names = ("PAR 1", "PAR 3", "Hung 1", "MH 1")
    layer("Empty (2 m)", *names)(hand)
    in_the_table = whole(hand.window)[0]
    hand.key("undo")
    goto_tab(hand.window, TAB_STAGE)
    hand.select(*names)
    hand.view.assign_selected_to_layer("Empty")
    assert whole(hand.window)[0] == in_the_table
    shows_the_project(hand)


def test_an_open_number_is_saved(hand):
    """Ctrl+S while a number is typed in its cell, without Enter."""
    tab, window = table(hand), hand.window
    lamp = hand.lamp("PAR 2")
    select(hand, "PAR 2")
    tab.table.cellDoubleClicked.emit(tab._selected_fixture_row(), COL_NUM)
    QTest.keyClicks(tab.table.findChild(NumberField), "5")
    assert lamp.number is None
    assert window.save_configuration(quiet=True)
    loaded = Configuration.load(window.config_path)
    assert {f.name: f.number for f in loaded.fixtures}["PAR 2"] == 5
    assert not window.is_config_dirty()
    # Enter, or Esc, afterwards changes nothing any more.
    QTest.keyClick(tab.table.findChild(NumberField), Qt.Key.Key_Return)
    QApplication.processEvents()
    assert lamp.number == 5 and not window.is_config_dirty()
    hand.key("undo")
    assert lamp.number is None and window.is_config_dirty()
