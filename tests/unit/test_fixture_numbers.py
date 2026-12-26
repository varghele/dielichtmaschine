"""The numbers of the lamps: the order on each kind of truss, what "Number
fixtures" and hanging a lamp give, copies, equal numbers, the field in the
panel, and saving and loading (finding 44 of docs/stage-setup-plan.md;
utils/fixture_numbers.py). Undo is in tests/e2e/test_stage_undo.py and
test_fixtures_undo.py."""

import json
from math import cos, radians, sin

import pytest
import yaml
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QMessageBox

from config.models import Configuration, StageElement
from gui import stage_arrange
from gui.widgets.number_field import NumberField
from tests.unit.test_stage_group_drag import select
from tests.unit.test_stage_mouse import (     # noqa: F401 (fixtures)
    ALT, Plan, _lamp, menus, plan, right_click)
from tests.unit.test_stage_shows_truth import (     # noqa: F401
    make_tab, tab, wait_for_the_panel)
from utils.fixture_io import (
    read_fixture_list_csv, read_fixture_list_json, write_fixture_list_csv,
    write_fixture_list_json)
from utils.fixture_numbers import doubles, new_numbers, number_from


def fixtures(loaded):
    """A CSV has only them, a JSON file more."""
    return loaded if isinstance(loaded, list) else loaded[0]


def numbers(config):
    return {f.name: f.number for f in config.fixtures}


def counted(places, **truss):
    """The names of lamps on a truss, in the order they are numbered.
    ``places``: name: (x, y[, z]) in metres of the stage."""
    config = Configuration(
        stage_elements=[StageElement(element_id="t", **truss)],
        fixtures=[_lamp(name, *place[:2], docked_to="t", z_uses_group_default=
                        False, z=place[2] if len(place) > 2 else 4.0)
                  for name, place in places.items()])
    pairs = new_numbers(config, config.fixtures)
    assert [n for _, n in pairs] == list(range(1, len(places) + 1))
    return "".join(lamp.name for lamp, _ in pairs)


def around(angle, radius=1.5):
    """A place on a ring in the middle: degrees clockwise from the back."""
    return radius * sin(radians(angle)), radius * cos(radians(angle))


class TestTheOrder:
    LINE = {"kind": "truss-straight", "width": 6.0, "depth": 0.3}

    @pytest.mark.parametrize("rotation", [0, 45, -45, 180, 135, 225, 359])
    def test_left_to_right_however_the_truss_is_turned(self, rotation):
        a = radians(rotation)
        way = (cos(a), -sin(a)) if cos(a) > 0 else (-cos(a), sin(a))
        assert counted({name: (n * way[0], n * way[1]) for name, n in
                        (("B", 0), ("C", 2), ("A", -2))},
                       rotation=rotation, **self.LINE) == "ABC"

    @pytest.mark.parametrize("rotation", [90, -90, 270, 88, 92])
    def test_an_upright_one_from_the_back(self, rotation):
        assert counted({"B": (0, 0), "A": (0, 2), "C": (0, -2)},
                       rotation=rotation, **self.LINE) == "ABC"

    @pytest.mark.parametrize("rotation", [0, 30, 90, 180, -100])
    def test_a_ring_clockwise_from_the_back(self, rotation):
        assert counted({"A": around(0), "D": around(-10), "B": around(90),
                        "C": around(180)}, kind="truss-circle", width=3.0,
                       depth=3.0, rotation=rotation) == "ABCD"

    def test_a_corner_along_both_arms(self):
        assert counted({"C": (1.0, 1.35), "A": (-1.35, -1.0),
                        "B": (-1.35, 0.5)}, kind="truss-corner", width=3.0,
                       depth=3.0) == "ABC"

    def test_a_tower_from_the_top(self):
        assert counted({"C": (0, 0, 1.0), "A": (0.1, 0, 3.5),
                        "B": (-0.1, 0, 2.0)}, kind="truss-tower", width=0.4,
                       depth=0.4) == "ABC"

    def test_the_floor_is_a_series_of_its_own(self):
        config = Configuration(
            stage_elements=[StageElement("truss-straight", element_id="t",
                                         width=6.0)],
            fixtures=[_lamp("Right", 2.0, 0.0), _lamp("Front", -2.02, -3.0),
                      _lamp("Hung", 0.0, 0.0, docked_to="t"),
                      _lamp("Back", -2.0, 3.0),
                      # Its truss is gone.
                      _lamp("Lost", 3.0, 0.0, docked_to="deleted")])
        assert {lamp.name: n for lamp, n in new_numbers(
            config, config.fixtures)} == {
                "Back": 1, "Front": 2, "Right": 3, "Lost": 4, "Hung": 1}

    @pytest.mark.parametrize("x", [1.20, 1.24, 1.25, 1.26, -0.05, 3.349])
    def test_a_column_is_one_wherever_it_stands(self, x):
        """Two of its lamps stand 2 cm beside the others."""
        config = Configuration(fixtures=[
            _lamp("C", x, -1.0), _lamp("A", x, 3.0), _lamp("E", x + 0.5, 3.0),
            _lamp("D", x + 0.02, -3.0), _lamp("B", x + 0.02, 1.0)])
        assert "".join(lamp.name for lamp, _ in new_numbers(
            config, config.fixtures)) == "ABCDE"

    def test_numbers_of_the_others_are_left_out(self):
        config = Configuration(fixtures=[
            _lamp("A", 0, 0), _lamp("B", 1, 0, number=2), _lamp("C", 2, 0)])
        a, _b, c = config.fixtures
        assert new_numbers(config, [c, a]) == [(a, 1), (c, 3)]


class TestStored:
    def test_a_project_without_numbers_stays_as_it_was(self, tmp_path, plan):
        path = tmp_path / "p.lms"
        plan.config.save(str(path))
        assert "number" not in path.read_text()
        assert set(numbers(Configuration.load(str(path))).values()) == {None}

    def test_a_number_is_saved(self, tmp_path, plan):
        plan.lamp("PAR 2").number = 12
        path = tmp_path / "p.lms"
        plan.config.save(str(path))
        assert yaml.safe_load(path.read_text())
        loaded = Configuration.load(str(path))
        assert numbers(loaded)["PAR 2"] == 12
        assert numbers(loaded)["PAR 1"] is None

    @pytest.mark.parametrize("save,load", [
        (write_fixture_list_csv, read_fixture_list_csv),
        (write_fixture_list_json, read_fixture_list_json)])
    def test_fixture_lists_carry_it(self, tmp_path, plan, save, load):
        plan.lamp("PAR 2").number = 12
        path = str(tmp_path / "list")
        save(path, plan.config)
        assert [f.number for f in fixtures(load(path))] == [
            None, 12, None, None, None, None]

    def test_lists_from_before_still_load(self, tmp_path, plan):
        path = tmp_path / "old.csv"
        path.write_text("manufacturer,model,universe,address\nM,X,1,5\n")
        assert fixtures(read_fixture_list_csv(str(path)))[0].number is None
        path = tmp_path / "old.json"
        write_fixture_list_json(str(path), plan.config)
        assert "number" not in path.read_text()
        assert json.loads(path.read_text())
        assert fixtures(read_fixture_list_json(str(path)))[0].number is None

    @pytest.mark.parametrize("text,number", [
        ("7", 7), (7, 7), ("7.0", 7), ("", None), (None, None), ("A3", None),
        ("0", None), ("-1", None), ("1000", None), ("2.5", None),
        ("nan", None), ("inf", None)])
    def test_what_counts_as_a_number(self, text, number):
        assert number_from(text) == number


@pytest.fixture
def said(plan):
    seen = []
    plan.view.notice.connect(seen.append)
    return seen


@pytest.fixture
def asked(monkeypatch):
    """The questions that were asked; ``asked.answer`` is the answer."""
    class Asked(list):
        answer = QMessageBox.StandardButton.Yes
    asked = Asked()
    monkeypatch.setattr(QMessageBox, "question", staticmethod(
        lambda parent, title, text, *a: asked.append(text) or asked.answer))
    return asked


class TestNumberFixtures:
    def test_the_selected_ones(self, plan, menus, asked, said):
        select(plan, "PAR 3", "PAR 2")
        menus.pick = "Number fixtures"
        right_click(plan, -1.0, -2.0)
        assert list(numbers(plan.config).values()) == [
            None, 1, 2, None, None, None]
        assert asked == [] and said == ["2 fixture(s) numbered."]
        right_click(plan, -1.0, -2.0)
        assert asked == []
        assert said[1:] == ["The fixtures are numbered already."]

    def test_it_asks_before_it_replaces(self, plan, menus, asked):
        plan.lamp("PAR 1").number = 7
        plan.view.update_from_config()
        plan.view.scene.clearSelection()
        menus.pick = "Number all fixtures"
        asked.answer = QMessageBox.StandardButton.No
        right_click(plan, 0.0, 2.0)
        assert asked[0].startswith("1 fixture(s) have another number")
        assert list(numbers(plan.config).values()) == [7] + [None] * 5
        asked.answer = QMessageBox.StandardButton.Yes
        right_click(plan, 0.0, 2.0)
        assert list(numbers(plan.config).values()) == [1, 2, 3, 4, 5, 6]

    def test_all_on_a_truss(self, plan, menus, asked):
        plan.truss()
        for lamp in ("PAR 5", "PAR 2"):
            place = plan.place(lamp)
            plan.drag(place, (place[0], 1.0))
            plan.lamp(lamp).number = None
        plan.view.update_from_config()
        menus.pick = "Number fixtures"
        right_click(plan, 3.0, 1.0)
        assert list(numbers(plan.config).values()) == [
            None, 1, None, None, 2, None]

    def test_a_truss_without_lamps_has_no_entry(self, plan, menus):
        plan.truss()
        right_click(plan, 3.0, 1.0)
        assert "Number fixtures" not in menus[-1]


class TestHanging:
    def test_the_next_free_number(self, plan):
        plan.truss()
        plan.drag((-3.0, -2.0), (-3.0, 1.0))
        plan.drag((1.0, -2.0), (1.0, 1.0))
        assert numbers(plan.config)["PAR 1"] == 1       # the first there
        assert numbers(plan.config)["PAR 5"] == 2
        plan.lamp("PAR 1").number = 5
        plan.view.update_from_config()
        plan.drag((0.0, -2.0), (0.0, 1.0))
        assert numbers(plan.config)["PAR 4"] == 1       # the lowest free one

    def test_a_row_dropped_at_once_from_left_to_right(self, plan):
        plan.truss()
        select(plan, "PAR 4", "PAR 2", "PAR 3")
        plan.drag((0.0, -2.0), (0.0, 1.0))
        assert list(numbers(plan.config).values()) == [
            None, 1, 2, 3, None, None]

    def test_none_among_lamps_without_one(self, plan):
        plan.truss()
        plan.drag((-3.0, -2.0), (-3.0, 1.0))
        plan.lamp("PAR 1").number = None
        plan.view.update_from_config()
        plan.drag((1.0, -2.0), (1.0, 1.0))
        assert set(numbers(plan.config).values()) == {None}

    def test_a_number_stays_wherever_the_lamp_goes(self, plan, said):
        plan.truss()
        plan.drag((-3.0, -2.0), (-3.0, 1.0))
        plan.lamp("PAR 2").number = 1
        plan.view.update_from_config()
        plan.drag((-2.0, -2.0), (-2.0, 1.0))        # to another 1
        assert numbers(plan.config)["PAR 2"] == 1
        assert said == ["Number 1 is on Truss 1 more than once."]
        plan.drag((-3.0, 1.0), (3.0, 1.0))          # past the other
        plan.drag((-2.0, 1.0), (-2.0, 0.0))         # off
        assert (numbers(plan.config)["PAR 1"],
                numbers(plan.config)["PAR 2"]) == (1, 1)
        assert not doubles(plan.config)

    def test_dragged_past_a_truss_it_gets_none(self, plan):
        plan.truss()
        plan.drag((-3.0, -2.0), (-3.0, 1.0), (-3.0, 0.0))
        plan.drag((-2.0, -2.0), (-2.0, 1.0), modifiers=ALT)
        assert set(numbers(plan.config).values()) == {None}

    def test_the_number_shows_while_it_is_in_the_hand(self, plan):
        plan.truss()
        start = plan.at(-3.0, -2.0)
        plan.press(start)
        plan.move((start + plan.at(-3.0, 1.0)) / 2)
        item = plan.view.fixtures["PAR 1"]
        assert item.shown("number") is None
        plan.move(plan.at(-3.0, 1.0))
        assert item.shown("number") == 1 and item.fixture.number is None
        plan.release(plan.at(-3.0, 1.0))
        assert item.fixture.number == 1

    def test_typed_and_spread_lamps_too(self, plan):
        truss = plan.truss()
        view = plan.view
        stage_arrange.set_place(view, [view.fixtures["PAR 6"]], "y", 1.0)
        assert numbers(plan.config)["PAR 6"] == 1
        stage_arrange.spread_along(
            view, view.stage_element_items[-1],
            [view.fixtures[name] for name in ("PAR 1", "PAR 2")])
        assert {f.docked_to for f in plan.config.fixtures[:2]} == {
            truss.element_id}
        assert [f.number for f in plan.config.fixtures[:2]] == [2, 3]


class TestCopies:
    def copy(self, plan, *names, count=1, x=0.0, y=0.5):
        view = plan.view
        old = len(plan.config.fixtures)
        stage_arrange.duplicate(
            view, [view.fixtures[name] for name in names], count, x, y)
        return [f.number for f in plan.config.fixtures[old:]]

    def test_next_free_number_never_a_double(self, plan):
        plan.lamp("PAR 1").number, plan.lamp("PAR 2").number = 1, 3
        plan.view.update_from_config()
        assert self.copy(plan, "PAR 2", "PAR 1", count=2) == [4, 6, 2, 5]

    def test_a_copy_of_one_without_a_number_has_none(self, plan):
        plan.truss()
        plan.drag((-3.0, -2.0), (-3.0, 1.0))
        plan.lamp("PAR 1").number = None
        plan.view.update_from_config()
        assert self.copy(plan, "PAR 1", "PAR 2", x=0.5, y=0.0) == [None, None]

    def test_hung_ones_count_on_their_truss(self, plan):
        plan.truss()
        plan.drag((-3.0, -2.0), (-3.0, 1.0))
        plan.lamp("PAR 5").number = 2       # on the floor
        plan.view.update_from_config()
        assert self.copy(plan, "PAR 1", count=2, x=0.5, y=0.0) == [2, 3]


class TestTheField:
    @pytest.fixture
    def field(self, qapp):
        field = NumberField()
        field.finished = []
        field.valueChanged.connect(
            lambda _v: field.finished.append(field.number()))
        field.show()
        yield field
        field.hide()
        field.deleteLater()

    def test_type_empty_and_take_back(self, field):
        field.show_number(None)
        assert field.text() == ""
        QTest.keyClicks(field, "42")
        assert field.finished == []
        QTest.keyClick(field, Qt.Key.Key_Return)
        assert field.finished == [42]
        field.selectAll()
        QTest.keyClick(field, Qt.Key.Key_Delete)
        QTest.keyClick(field, Qt.Key.Key_Return)
        assert field.finished == [42, None] and field.text() == ""
        QTest.keyClicks(field, "7")
        QTest.keyClick(field, Qt.Key.Key_Escape)
        assert field.text() == "" and field.finished == [42, None]

    def test_no_letters_and_no_four_digits(self, field):
        QTest.keyClicks(field, "a1b2-34")
        assert field.text() == "123"


class TestThePanel:
    @pytest.fixture
    def plan(self, tab):    # noqa: F811
        return Plan(tab.stage_view, tab.config)

    def test_the_panel(self, tab, plan):
        plan.truss()
        plan.drag((-3.0, -2.0), (-3.0, 1.0))
        plan.drag((-2.0, -2.0), (-2.0, 1.0))
        wait_for_the_panel(tab)
        assert tab.stat_number.text() == "2" and tab.number_hint.isHidden()
        tab.stat_number.selectAll()
        QTest.keyClicks(tab.stat_number, "1")
        QTest.keyClick(tab.stat_number, Qt.Key.Key_Return)
        assert plan.lamp("PAR 2").number == 1
        assert tab.number_hint.text() \
            == "Number 1 is on Truss 1 more than once."
        assert not tab.number_hint.isHidden()
        select(plan, "PAR 1", "PAR 2")
        assert not tab.stat_number.isEnabled()
        assert tab.stat_number.text() == ""
        select(plan, "PAR 3")
        assert tab.stat_number.isEnabled() and tab.number_hint.isHidden()
