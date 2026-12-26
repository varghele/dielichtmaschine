"""Trusses, risers and other elements are edited like lamps: a page of their
own in the Stage panel (gui/element_panel.py), the keys, the frame, copies,
and the switch "Lock elements" (finding 28 of docs/stage-setup-plan.md).

Undo of all of it is in tests/e2e/test_stage_undo.py, the real window in
tests/desk/test_stage_window.py, the small window in
tests/visual/test_720p_layout.py."""

import pytest
from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QContextMenuEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox

from config.models import Configuration, StageElement, StageLayer
from tests.unit.test_stage_arrange import press
from tests.unit.test_stage_mouse import (       # noqa: F401 (fixture)
    LEFT, NONE, Plan, _lamp, menus, right_click)
from tests.unit.test_stage_shows_truth import (  # noqa: F401 (fixtures)
    make_tab, wait_for_the_panel)

CONTROL = Qt.KeyboardModifier.ControlModifier


class Hand(Plan):
    """The user at a Stage tab: a truss of 6 m at the back with three lamps,
    a riser, an amp, and three lamps at the front."""

    def __init__(self, tab):
        super().__init__(tab.stage_view, tab.config)
        self.tab, self.page = tab, tab.element_panel
        self.said, self.asked = [], []
        self.view.notice.connect(self.said.append)

    def item(self, name):
        view = self.view
        return view.fixtures.get(name) or view.spots.get(name) or next(
            item for item in view.stage_element_items
            if name in (item.element.label, item.element.kind))

    def element(self, name):
        return self.item(name).element

    def select(self, *names):
        self.view.scene.clearSelection()
        for name in names:
            self.item(name).setSelected(True)

    def names(self):
        """What is selected."""
        return sorted(getattr(thing, "name", "") or thing.label or thing.kind
                      for thing in self.view.selected_models())

    def type(self, field, text):
        line = field.lineEdit() if hasattr(field, "lineEdit") else field
        line.setFocus()
        line.selectAll()
        QTest.keyClicks(line, text)
        QTest.keyClick(field, Qt.Key.Key_Return)
        QApplication.processEvents()

    def lamps(self):
        return {f.name: (round(f.x, 2), round(f.y, 2), bool(f.docked_to))
                for f in self.config.fixtures}


@pytest.fixture
def hand(make_tab, monkeypatch):
    tab = make_tab()
    lamps = [_lamp(f"Hung {n + 1}", 2.0 * n - 2, 2.0, docked_to="t",
                   layer="Truss 1", z=4.0, z_uses_group_default=False)
             for n in range(3)]
    lamps += [_lamp(f"PAR {n + 1}", n - 3.0, -2.0, z=0.5,
                    z_uses_group_default=False) for n in range(3)]
    tab.config = Configuration(
        fixtures=lamps,
        stage_layers=[StageLayer("Truss 1", 4.0), StageLayer("Ground", 0.0)],
        stage_elements=[
            StageElement("truss-straight", y=2.0, width=6.0, depth=0.3,
                         label="Truss 1", layer="Truss 1", element_id="t"),
            StageElement("riser", x=2.0, y=-0.5, width=2.0, depth=1.0,
                         element_id="r"),
            StageElement("amp", x=-3.0, y=0.0, width=0.7, depth=0.5,
                         element_id="a")])
    tab.update_from_config()
    QApplication.processEvents()
    hand = Hand(tab)

    def question(_parent, title, text, *_):
        hand.asked.append((title, text))
        return hand.answer
    hand.answer = QMessageBox.StandardButton.Yes
    monkeypatch.setattr(QMessageBox, "question", staticmethod(question))
    return hand


def on_the_right(hand):
    return hand.tab.fixture_page.isVisible(), hand.page.isVisible()


class TestThePage:
    def test_of_a_truss(self, hand):
        assert on_the_right(hand) == (True, False)
        hand.click(1.0, 2.0)
        assert on_the_right(hand) == (False, True)
        page = hand.page
        assert hand.tab.selection_label.text() == "TRUSS 1"
        assert hand.tab.selection_group_label.text() == "TRUSS STRAIGHT"
        assert page.name_field.text() == "Truss 1"
        assert [f.text() for f in (page.x_field, page.y_field, page.height_field,
                                   page.angle_field,
                                   page.width_field)] == [
            "0.00", "2.00", "4", "0", "6"]
        assert page._width_tile.caption.text() == "LENGTH / M"
        assert not page._depth_tile.isVisible()
        assert page.layers.currentData() == "Truss 1"
        assert [page.lamps.item(n).text() for n in range(3)] == [
            "Hung 1", "Hung 2", "Hung 3"]
        hand.click(-3.0, -2.0)
        assert on_the_right(hand) == (True, False)

    def test_of_a_kind_from_a_newer_version(self, hand):
        stand = StageElement("hologram", x=0.0, y=-1.0, width=1.0, depth=1.0,
                             label="Ghost", element_id="h")
        hand.config.stage_elements.append(stand)
        hand.view.update_from_config()
        hand.click(0.0, -1.0)
        assert on_the_right(hand) == (False, True)
        assert hand.page.name_field.text() == "Ghost"
        assert hand.tab.selection_group_label.text() == "HOLOGRAM"

    def test_of_a_riser(self, hand):
        hand.click(2.0, -0.5)
        page = hand.page
        assert hand.tab.selection_label.text() == "RISER"
        assert page.name_field.text() == ""
        assert not page._height_tile.isVisible()
        assert [t.caption.text() for t in (
            page._width_tile, page._depth_tile)] == ["WIDTH / M", "DEPTH / M"]
        assert (page.width_field.text(), page.depth_field.text()) == ("2", "1")
        assert not page.lamps.isVisible()
        assert not page._lamps_caption.isVisible()

    @pytest.mark.parametrize("kind, words", [
        ("truss-corner", ("ARM LENGTH / M", "SECOND ARM / M")),
        ("truss-circle", ("DIAMETER / M", None)),
        ("truss-tower", ("PROFILE / M", None)),
        ("backdrop", ("WIDTH / M", "DEPTH / M"))])
    def test_the_words_of_the_size_dialog(self, hand, kind, words):
        hand.view.add_stage_element(kind)
        page = hand.page
        assert tuple(t.caption.text() if t.isVisible() else None for t in (
            page._width_tile, page._depth_tile)) == words
        assert page.arms_differ.isVisible() == (kind == "truss-corner")

    def test_of_several(self, hand):
        """What they have in common; the sizes only for one kind."""
        hand.select("Truss 1", "riser")
        page = hand.page
        assert hand.tab.selection_label.text() == "2 ELEMENTS"
        assert not page.name_field.isEnabled()
        assert (page.x_field.text(), page.angle_field.text()) == ("-", "0")
        assert not page._height_tile.isVisible()
        assert not page._width_tile.isVisible()
        assert page.layers.currentIndex() == -1
        hand.type(page.angle_field, "10")
        assert [hand.element(n).rotation for n in ("Truss 1", "riser")] \
            == [10.0, 10.0]
        assert [round(hand.element(n).x, 2) for n in ("Truss 1", "riser")] \
            == [0.0, 2.0]

    def test_with_lamps_selected_too_it_is_the_page_for_lamps(self, hand):
        hand.select("PAR 1", "PAR 2", "riser")
        assert on_the_right(hand) == (True, False)
        assert hand.tab.selection_label.text() == "2 FIXTURES · RISER"

    def test_it_follows_a_drag(self, hand):
        hand.select("Truss 1")
        start, end = hand.at(1.0, 2.0), hand.at(1.5, 1.0)
        hand.press(start)
        for n in range(1, 9):
            hand.move(start + (end - start) * n / 8)
        wait_for_the_panel(hand.tab)
        assert (hand.page.x_field.text(), hand.page.y_field.text()) == (
            "0.50", "1.00")
        hand.release(end)

    def test_a_field_that_is_being_typed_in_is_left_alone(self, hand):
        hand.select("Truss 1")
        for field, text in ((hand.page.angle_field, "3"),
                            (hand.page.name_field, "Fr")):
            line = field if field is hand.page.name_field else field.lineEdit()
            field.setFocus()
            line.selectAll()
            QTest.keyClicks(field, text)
            hand.page.refresh()
            assert line.text() == text
            QTest.keyClick(field, Qt.Key.Key_Escape)
        assert hand.page.angle_field.text() == "0"
        assert hand.page.name_field.text() == "Truss 1"
        assert hand.element("Truss 1").rotation == 0

    def test_typed_for_one_it_is_not_for_the_next(self, hand):
        hand.select("Truss 1")
        for field in (hand.page.x_field, hand.page.name_field):
            field.setFocus()
            (field if field is hand.page.name_field
             else field.lineEdit()).selectAll()
            QTest.keyClicks(field, "4")
        hand.view.select_models([hand.element("riser")])
        QApplication.processEvents()
        assert hand.element("riser").x == 2.0
        assert hand.element("riser").label == ""
        hand.view.scene.clearSelection()
        QApplication.processEvents()
        assert hand.element("riser").x == 2.0

    def test_a_save_takes_what_was_typed(self, hand):
        hand.select("Truss 1")
        hand.page.angle_field.setFocus()
        hand.page.angle_field.lineEdit().selectAll()
        QTest.keyClicks(hand.page.angle_field, "15")
        hand.tab.save_to_config()
        assert hand.element("Truss 1").rotation == 15


class TestTheRulesAreThoseOfTheMenus:
    def test_the_lamps_go_along(self, hand):
        """Each of them once, also when a lamp is selected with it."""
        hand.select("Truss 1")
        hand.type(hand.page.x_field, "0.5")
        hand.type(hand.page.y_field, "1")
        assert [hand.lamps()[f"Hung {n}"] for n in (1, 2, 3)] == [
            (-1.5, 1.0, True), (0.5, 1.0, True), (2.5, 1.0, True)]
        hand.type(hand.page.angle_field, "90")
        assert [hand.lamps()[f"Hung {n}"] for n in (1, 2, 3)] == [
            (0.5, 3.0, True), (0.5, 1.0, True), (0.5, -1.0, True)]
        assert hand.lamp("Hung 1").yaw == 90
        hand.type(hand.page.height_field, "5.5")
        assert {f.z for f in hand.config.fixtures if f.docked_to} == {5.5}
        assert hand.config.get_stage_layer("Truss 1").z_height == 5.5
        assert hand.lamps()["PAR 1"] == (-3.0, -2.0, False)

    def test_a_free_angle_and_all_the_way_round(self, hand):
        hand.select("Truss 1")
        for text, angle in (("17.5", 17.5), ("-30", 330), ("360", 0)):
            hand.type(hand.page.angle_field, text)
            assert hand.element("Truss 1").rotation == pytest.approx(angle)
            assert float(hand.page.angle_field.text()) == angle
        hand.page.angle_field.stepDown()
        assert hand.element("Truss 1").rotation == 359
        assert hand.lamp("Hung 2").yaw == pytest.approx(-1)

    def test_a_shorter_truss(self, hand):
        hand.select("Truss 1")
        hand.type(hand.page.width_field, "3")
        assert hand.lamps()["Hung 1"] == (-1.5, 2.0, True)
        assert hand.said == ["2 fixture(s) moved to the end of the truss."]
        assert hand.element("Truss 1").depth == 0.3

    def test_a_lower_tower(self, hand):
        hand.view.add_stage_element_at("truss-tower", 3.5, 2.0)
        lamp = hand.item("PAR 1")
        hand.drag((-3.0, -2.0), (3.5, 2.0))
        lamp.z_height = 3.0
        hand.view.save_positions_to_config()
        hand.select("Truss 2")
        hand.said.clear()
        hand.type(hand.page.height_field, "2")
        assert hand.lamp("PAR 1").z == 2.0
        assert hand.said == [
            "1 fixture(s) on Truss 2 moved down to its top."]
        for text in ("0", ""):      # it never is 0 m high
            hand.type(hand.page.height_field, text)
            assert hand.element("Truss 2").z_height == 2.0
            assert hand.page.height_field.text() == "2"

    def test_name_and_layer_together(self, hand, monkeypatch):
        warned = []
        monkeypatch.setattr(QMessageBox, "warning", lambda *a: (
            warned.append(a[1]), hand.view.setFocus()))   # as a box does
        hand.select("Truss 1")
        hand.type(hand.page.name_field, "Front")
        assert hand.element("Front").layer == "Front"
        assert hand.page.layers.currentText() == "Front · 4 m"
        hand.type(hand.page.name_field, "Ground")
        assert warned == ["Layer Exists"]
        assert hand.page.name_field.text() == "Front"

    def test_the_arms_of_a_corner(self, hand):
        hand.view.add_stage_element("truss-corner")
        page, corner = hand.page, hand.config.stage_elements[-1]
        assert not page.depth_field.isEnabled()
        hand.type(page.width_field, "2")
        assert (corner.width, corner.depth) == (2.0, 2.0)
        page.arms_differ.click()
        assert page.depth_field.isEnabled()
        assert (corner.width, corner.depth) == (2.0, 2.0)
        page.refresh()
        hand.type(page.depth_field, "3")
        assert (corner.width, corner.depth) == (2.0, 3.0)
        page.arms_differ.click()
        assert (corner.width, corner.depth) == (2.0, 2.0)
        for _ in range(1000):       # the refresh is collected
            if not page.depth_field.isEnabled():
                break
            QTest.qWait(5)
        assert not page.depth_field.isEnabled()

    def test_an_oval_circle_says_what_will_happen(self, hand):
        ring = StageElement("truss-circle", width=3.0, depth=2.0,
                            element_id="o")
        hand.config.stage_elements.append(ring)
        hand.view.update_from_config()
        hand.view.select_models([ring])
        assert "an oval of 3 x 2 m" in hand.page.note.text()
        hand.page.refresh()
        assert (ring.width, ring.depth) == (3.0, 2.0)
        hand.type(hand.page.width_field, "2.5")
        assert (ring.width, ring.depth) == (2.5, 2.5)
        assert not hand.page.note.isVisible()

    def test_the_layer_takes_the_lamps_along(self, hand):
        hand.select("Truss 1", "riser")
        combo = hand.page.layers
        combo.setCurrentIndex(combo.findData("Ground"))
        combo.activated.emit(combo.currentIndex())
        assert {hand.element(n).layer for n in ("Truss 1", "riser")} \
            == {"Ground"}
        assert {(f.layer, f.z) for f in hand.config.fixtures
                if f.docked_to} == {("Ground", 4.0)}

    def test_lamps_and_their_truss_on_another_layer(self, hand):
        """The lamps alone would have come off."""
        hand.select("Truss 1", "Hung 1", "PAR 1")
        hand.view.assign_selected_to_layer("Ground")
        assert hand.lamp("Hung 1").docked_to == "t"
        assert (hand.lamp("Hung 1").z, hand.lamp("PAR 1").z) == (4.0, 0.0)
        assert {hand.element("Truss 1").layer, *(
            f.layer for f in hand.config.fixtures if f.docked_to)} \
            == {"Ground"}


class TestTheLampsOfATruss:
    def test_in_the_order_of_their_numbers_with_a_double(self, hand):
        for name, number in (("Hung 1", 1), ("Hung 2", 7), ("Hung 3", 7)):
            hand.lamp(name).number = number
        hand.view.update_from_config()
        hand.select("Truss 1")
        assert [hand.page.lamps.item(n).text() for n in range(3)] == [
            "1 · Hung 1", "7 · Hung 2", "7 · Hung 3"]
        assert hand.page.number_note.text() == \
            "Number 7 is on Truss 1 more than once."

    def test_a_click_selects_one(self, hand):
        hand.select("Truss 1")
        rows = hand.page.lamps
        QTest.mouseClick(rows.viewport(), LEFT, pos=rows.visualItemRect(
            rows.item(1)).center())
        assert hand.names() == ["Hung 2"]
        assert on_the_right(hand) == (True, False)
        assert hand.view.hasFocus()     # not a field, where a key would type

    def test_a_locked_one_is_grey(self, hand):
        hand.lamp("Hung 2").layer = "Ground"
        hand.view.update_from_config()
        hand.view.set_active_layer("Truss 1")
        hand.select("Truss 1")
        rows = hand.page.lamps
        assert [bool(rows.item(n).flags() & Qt.ItemFlag.ItemIsEnabled)
                for n in range(3)] == [True, False, True]


class TestSeveralAtOnce:
    def test_a_frame_around_them(self, hand):
        """Elements are large: a frame that only touches one is for the
        lamps on it."""
        hand.drag((-4.5, 1.5), (4.0, 2.7))
        assert hand.names() == ["Hung 1", "Hung 2", "Hung 3", "Truss 1"]
        hand.drag((-2.6, 1.5), (1.0, 2.7))
        assert hand.names() == ["Hung 1", "Hung 2"]
        hand.drag((0.5, -1.4), (3.5, 0.5))
        assert hand.names() == ["riser"]

    def test_ctrl_and_click(self, hand):
        hand.select("PAR 1")
        for names in (["PAR 1", "riser"], ["PAR 1"]):
            point = hand.at(2.0, -0.5)
            hand.press(point, CONTROL)
            hand.release(point, CONTROL)
            assert hand.names() == names

    @pytest.mark.parametrize("how", ["drag", "keys", "typing", "align"])
    def test_a_truss_and_its_lamps_are_moved_once(self, hand, how, menus):
        hand.select("Truss 1", "Hung 1", "Hung 2", "PAR 1")
        if how == "drag":
            hand.drag((1.0, 2.0), (1.5, 1.0))
            goal = [(-1.5, 1.0, True), (0.5, 1.0, True), (2.5, 1.0, True)]
            assert hand.lamps()["PAR 1"] == (-2.5, -3.0, False)
        elif how == "keys":
            press(hand, Qt.Key.Key_Right, Qt.Key.Key_Down, Qt.Key.Key_Down)
            goal = [(-1.5, 1.0, True), (0.5, 1.0, True), (2.5, 1.0, True)]
            assert hand.lamps()["PAR 1"] == (-2.5, -3.0, False)
        elif how == "typing":
            assert hand.tab.stat_y.text() == "-"
            hand.type(hand.tab.stat_y, "1")
            goal = [(-2.0, 1.0, True), (0.0, 1.0, True), (2.0, 1.0, True)]
            # The truss comes with it, so it does not catch it.
            assert hand.lamps()["PAR 1"] == (-3.0, 1.0, False)
        else:
            menus.pick = "Align in a column"
            right_click(hand, -3.0, -2.0)
            goal = [(-5.0, 2.0, True), (-3.0, 2.0, True), (-1.0, 2.0, True)]
        assert [hand.lamps()[f"Hung {n}"] for n in (1, 2, 3)] == goal

    def test_the_line_is_that_of_the_truss_of_the_clicked_lamp(
            self, hand, menus):
        hand.select("Truss 1", "Hung 1", "riser")
        menus.pick = "Align in a column"
        right_click(hand, -2.0, 2.0)
        assert hand.element("Truss 1").x == 0.0
        assert hand.element("riser").x == pytest.approx(0.0)
        assert hand.lamps()["Hung 1"] == (-2.0, 2.0, True)

    def test_a_truss_alone_with_its_lamps_has_nothing_to_align(
            self, hand, menus):
        hand.select("Truss 1", "Hung 1", "Hung 2", "Hung 3")
        right_click(hand, -2.0, 2.0)
        assert "Align in a row" not in menus[-1]
        assert "Spread evenly" in menus[-1]

    def test_the_menu_of_several_elements(self, hand, menus):
        """Only what is for all of them."""
        hand.select("riser", "amp")
        menus.pick = "Rotate +45°"
        right_click(hand, 2.0, -0.5)
        assert menus[-1] == [
            "Rotate -45°", "Rotate +45°", "Assign to Layer",
            "Align in a row", "Align in a column", "Duplicate...",
            "Lock elements", "Delete 2 elements"]
        assert [hand.element(n).rotation for n in ("riser", "amp")] \
            == [45, 45]

    def test_the_menus_tick_the_present_layer(self, hand, monkeypatch):
        from PyQt6.QtWidgets import QMenu
        ticked = []

        def run(menu, *_):
            for action in menu.actions():
                if action.menu():
                    ticked.append([a.text() for a in action.menu().actions()
                                   if a.isChecked()])
        monkeypatch.setattr(QMenu, "exec", run)
        for place in ((1.0, 2.0), (2.0, -0.5), (0.0, 2.0), (-3.0, -2.0)):
            right_click(hand, *place)
        assert ticked == [["Truss 1"], ["(none)"], ["Truss 1 (4 m)"],
                          ["None"]]

    def test_a_tick_is_for_the_elements_too(self, hand, monkeypatch):
        """The menu and the field of a lamp move the elements that are
        selected with it."""
        from PyQt6.QtWidgets import QMenu
        ticked, combo = [], hand.tab.layer_combo
        monkeypatch.setattr(QMenu, "exec", lambda menu, *_: ticked.append([
            a.text() for sub in menu.actions() if sub.menu()
            for a in sub.menu().actions() if a.isChecked()]))
        lamp = next(f for f in hand.config.fixtures
                    if (f.x, f.y) == (-3.0, -2.0))      # on no layer
        hand.select(lamp.name)
        assert combo.currentIndex() == combo.findData("")
        for element, layers in (("Truss 1", []), ("riser", ["None"])):
            hand.select(lamp.name, element)
            right_click(hand, -3.0, -2.0)
            assert ticked.pop() == layers
            assert combo.currentIndex() == (
                combo.findData("") if layers else -1)

    @pytest.mark.parametrize("names,entry", [
        (["Truss 1"], "Truss Height..."),
        (["riser"], "Set Label..."),
        (["Truss 1", "riser"], "Rotate +45°"),
        (["Lamp", "Truss 1"], "Set Orientation...")])
    @pytest.mark.parametrize("pointer", [(-3.0, -2.0), (4.0, -2.5)])
    def test_the_menu_key_asks_for_the_selection(
            self, hand, menus, names, entry, pointer):      # noqa: F811
        """Wherever the pointer is: over a lamp, or over nothing."""
        lamp = next(f.name for f in hand.config.fixtures
                    if (f.x, f.y) == (-3.0, -2.0))
        names = [lamp if name == "Lamp" else name for name in names]
        hand.select(*names)
        before = hand.names()
        QApplication.sendEvent(hand.view.viewport(), QContextMenuEvent(
            QContextMenuEvent.Reason.Keyboard, hand.at(*pointer)))
        (entries,) = menus
        assert entry in entries and "Number all fixtures" not in entries
        assert hand.names() == before


class TestDelete:
    def test_with_the_key(self, hand):
        hand.click(2.0, -0.5)
        press(hand, Qt.Key.Key_Delete)
        assert [e.kind for e in hand.config.stage_elements] == [
            "truss-straight", "amp"]
        assert hand.asked == []

    def test_a_truss_with_lamps_asks(self, hand):
        hand.answer = QMessageBox.StandardButton.No
        hand.select("Truss 1", "riser")
        press(hand, Qt.Key.Key_Delete)
        assert len(hand.config.stage_elements) == 3     # not even the riser
        assert hand.asked[0][0] == "Delete Truss?"
        assert "Truss 1 carries 3 fixture(s)" in hand.asked[0][1]
        hand.answer = QMessageBox.StandardButton.Yes
        press(hand, Qt.Key.Key_Delete)
        assert len(hand.asked) == 2
        assert [e.kind for e in hand.config.stage_elements] == ["amp"]
        assert len(hand.config.fixtures) == 6
        assert not any(f.docked_to for f in hand.config.fixtures)

    def test_several_trusses_ask_once(self, hand):
        hand.view.add_stage_element_at("truss-straight", 0.0, 1.0)
        hand.drag((-3.0, -2.0), (0.5, 1.0))
        hand.select("Truss 1", "Truss 2")
        press(hand, Qt.Key.Key_Delete)
        assert [title for title, _ in hand.asked] == ["Delete Trusses?"]
        assert "Truss 1, Truss 2 carry 4 fixture(s)" in hand.asked[0][1]

    def test_lamps_are_not_deleted_on_the_plan(self, hand):
        hand.select("PAR 1", "riser")
        press(hand, Qt.Key.Key_Delete)
        assert len(hand.config.fixtures) == 6
        assert len(hand.config.stage_elements) == 2


class TestDuplicate:
    @pytest.fixture
    def copy(self, hand, monkeypatch):
        """Ctrl+D with these numbers in the dialog."""
        def run(*names, count=1, x=0.0, y=-1.0, lamps=True):
            def answer(dialog):
                self.title, self.offered = dialog.windowTitle(), \
                    dialog.values()
                self.asks = not dialog.lamps_too.isHidden()
                dialog.count.setValue(count)
                dialog.x.setValue(x)
                dialog.y.setValue(y)
                dialog.lamps_too.setChecked(lamps)
                return QDialog.DialogCode.Accepted
            monkeypatch.setattr(QDialog, "exec", answer)
            before = len(hand.config.fixtures), \
                len(hand.config.stage_elements)
            hand.select(*names)
            press(hand, Qt.Key.Key_D, modifiers=CONTROL)
            return (hand.config.fixtures[before[0]:],
                    hand.config.stage_elements[before[1]:])
        return run

    def test_a_truss_with_its_lamps(self, hand, copy):
        """New lamps, patched like any copy, at the same places of the new
        truss, with numbers where the originals have one."""
        for n, name in enumerate(("Hung 1", "Hung 2")):
            hand.lamp(name).number = n + 1
        hand.view.update_from_config()
        lamps, trusses = copy("Truss 1", count=2)
        assert self.title == "Duplicate Truss 1" and self.asks
        assert [(e.label, e.layer, e.y, e.z_height) for e in trusses] == [
            ("Truss 2", "Truss 2", 1.0, 4.0), ("Truss 3", "Truss 3", 0.0, 4.0)]
        assert len({e.element_id for e in hand.config.stage_elements}) == 5
        assert [(f.name, f.x, f.y, f.docked_to, f.layer, f.z, f.number)
                for f in lamps[:3]] == [
            (f"Hung {n + 1} (Copy)", 2.0 * n - 2, 1.0, trusses[0].element_id,
             "Truss 2", 4.0, (1, 2, None)[n]) for n in range(3)]
        assert {f.docked_to for f in lamps[3:]} == {trusses[1].element_id}
        assert len({(f.universe, f.address) for f in lamps}) == 6
        assert set(map(id, lamps)) <= set(map(
            id, hand.config.groups["G"].fixtures))
        assert hand.names() == ["Truss 2", "Truss 3"]
        assert [layer.name for layer in hand.config.stage_layers][2:] == [
            "Truss 2", "Truss 3"]
        assert hand.tab.layer_combo.findData("Truss 3") > 0

    def test_without_them(self, hand, copy):
        lamps, trusses = copy("Truss 1", lamps=False)
        assert lamps == [] and len(trusses) == 1

    def test_no_number_is_invented(self, hand, copy):
        lamps, _ = copy("Truss 1")
        assert [f.number for f in lamps] == [None] * 3

    def test_a_turned_ring(self, hand, copy):
        ring = hand.view.add_stage_element_at("truss-circle", -2.0, 0.0)
        hand.drag((-3.0, -2.0), (-2.0, 1.35))
        hand.view.turn_stage_element(hand.item(ring.label), 30)
        original = hand.lamp("PAR 1")
        lamps, _ = copy(ring.label, x=3.5, y=0.0)
        assert (lamps[0].x, lamps[0].y, lamps[0].yaw) == pytest.approx(
            (original.x + 3.5, original.y, original.yaw))

    def test_lamps_selected_with_their_truss_are_copied_once(
            self, hand, copy):
        lamps, elements = copy("Truss 1", "Hung 1", "Hung 2", "PAR 1")
        assert self.title == "Duplicate 2 objects"
        assert [f.name for f in lamps] == [
            "Hung 1 (Copy)", "Hung 2 (Copy)", "Hung 3 (Copy)", "PAR 1 (Copy)"]
        assert len(elements) == 1

    @pytest.mark.parametrize("name, offered", [
        ("riser", (1, 2.5, 0.0)), ("amp", (1, 1.2, 0.0)),
        ("Truss 1", (1, 0.0, -1.3))])
    def test_the_first_distance_is_clear_of_it(
            self, hand, copy, name, offered):
        if name == "riser":
            hand.item(name).setPos(QPointF(*hand.view.meters_to_pixels(0, 0)))
            hand.view.save_positions_to_config()
        copy(name)
        assert self.offered == offered
        assert self.asks == (name == "Truss 1")

    def test_names(self, hand, copy):
        """The next free one, also when a layer has it."""
        hand.view.rename_stage_element(hand.item("Truss 1"), "Front")
        hand.config.stage_layers.append(StageLayer("Front 2"))
        assert [e.label for e in copy("Front", count=2)[1]] == [
            "Front 3", "Front 4"]
        assert [e.label for e in copy("riser")[1]] == [""]
        hand.view.rename_stage_element(hand.item("amp"), "Bass")
        assert [e.label for e in copy("Bass")[1]] == ["Bass 2"]

    def test_a_truss_on_the_layer_of_others_makes_none(self, hand, copy):
        hand.view.set_element_layer(hand.item("Truss 1"), "Ground")
        lamps, trusses = copy("Truss 1")
        assert trusses[0].layer == "Ground"
        assert len(hand.config.stage_layers) == 2
        assert {f.layer for f in lamps} == {"Ground"}

    def test_while_a_layer_is_active(self, hand, copy):
        """As with a new truss, its layer becomes the active one, and none
        of the copies is locked at once."""
        hand.tab._set_active_layer("Truss 1")
        copy("Truss 1", count=2)
        assert hand.view.active_layer == "Truss 3"
        assert "TRUSS 3" in hand.tab.active_layer_badge.text()
        assert hand.names() == ["Truss 2", "Truss 3"]
        hand.click(-2.0, 0.0)       # a lamp on Truss 3
        assert hand.item("Truss 3").ghosted is False
        assert hand.item("Truss 1").ghosted


class TestLocked:
    def test_clicks_and_frames_go_through(self, hand):
        hand.tab.lock_elements_btn.click()
        hand.click(2.0, -0.5)
        assert hand.names() == []
        assert hand.said == ["The elements are locked (LOCK ELEMENTS)."]
        hand.said.clear()
        hand.drag((2.0, 0.0), (-4.5, -2.7))     # starts on the riser
        assert hand.names() == ["PAR 1", "PAR 2", "PAR 3"]
        assert hand.element("riser").x == 2.0
        assert hand.said == []
        hand.drag((-4.5, 1.5), (4.0, 2.7))
        assert hand.names() == ["Hung 1", "Hung 2", "Hung 3"]

    def test_a_truss_still_catches_lamps(self, hand):
        hand.tab.lock_elements_btn.click()
        hand.drag((-3.0, -2.0), (-1.0, 2.0))
        assert hand.lamps()["PAR 1"] == (-1.0, 2.0, True)

    def test_nothing_is_dimmed_and_what_was_selected_is_not_any_more(
            self, hand):
        hand.select("Truss 1", "PAR 1")
        hand.tab.lock_elements_btn.click()
        assert hand.names() == ["PAR 1"]
        assert hand.item("Truss 1").opacity() == 1.0
        hand.tab.lock_elements_btn.click()
        hand.click(1.0, 2.0)
        assert hand.names() == ["Truss 1"]

    def test_the_menus_switch_it_and_show_it(self, hand, menus):
        menus.pick = "Lock elements"
        right_click(hand, 2.0, -0.5)
        assert hand.tab.lock_elements_btn.isChecked()
        assert "Delete element" in menus[-1]
        right_click(hand, 2.0, -0.5)        # the menu of the stage now
        assert "Number all fixtures" in menus[-1]
        assert not hand.tab.lock_elements_btn.isChecked()
        assert not hand.view.elements_locked

    def test_a_new_one_stays_free_until_something_else_is_selected(
            self, hand):
        hand.tab.lock_elements_btn.click()
        hand.tab.element_buttons["amp"].click()
        new = hand.config.stage_elements[-1]
        assert hand.view.selected_models() == [new]
        x = new.x
        press(hand, Qt.Key.Key_Right)
        assert new.x == x + 0.5
        hand.click(-3.0, -2.0)
        hand.click(new.x, new.y)
        assert hand.names() == []

    def test_with_an_active_layer(self, hand):
        hand.tab.lock_elements_btn.click()
        hand.tab._set_active_layer("Truss 1")
        hand.tab._set_active_layer(None)
        hand.click(1.0, 2.0)
        assert hand.names() == []

    def test_it_is_not_in_the_project(self, hand):
        before = hand.config.to_dict() if hasattr(
            hand.config, "to_dict") else repr(hand.config)
        hand.tab.lock_elements_btn.click()
        after = hand.config.to_dict() if hasattr(
            hand.config, "to_dict") else repr(hand.config)
        assert before == after
        assert hand.view.rig_undo.stack.count() == 0
        hand.tab.config = Configuration()
        hand.tab.update_from_config()
        assert not hand.tab.lock_elements_btn.isChecked()
