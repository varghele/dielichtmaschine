"""The matrix grid of a group (docs/matrix-plan.md, stage 1): cells from
the fixture definition, rows and columns from the stage plan, correction by
hand, persistence, and the dialog that shows it."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from config.models import Configuration, Fixture, FixtureGroup, MatrixGrid
from tests.unit.test_gdtf_loader import BAR_DESCRIPTION, _write_gdtf
from utils import fixture_library as fl
from utils.fixture_library import get_definition
from utils.matrix_grid import (ONE_CELL, build_grid, fixture_cells,
                               fixture_rows, lane_surface, rows_axis)

FESTIVAL = "demos/rigs/festival_mainstage.lms"
BAR = ("Varghele", "LED BAR", "40 Channels Mode")
STRIP = ("Showtec", "Sunstrip Active", "10 Channels Mode")
PANEL = ("Stairville", "LED Matrix Blinder 5x5", "26-Channel")


def _fixture(name, x=0.0, y=0.0, z=3.0, kind=("M", "X", "Std"),
             mounting="hanging", angles=(0.0, 90.0, 0.0)):
    yaw, pitch, roll = angles
    return Fixture(universe=1, address=1, manufacturer=kind[0], model=kind[1],
                   current_mode=kind[2], available_modes=[], name=name,
                   groups=["G"], x=x, y=y, z=z, mounting=mounting,
                   yaw=yaw, pitch=pitch, roll=roll,
                   orientation_uses_group_default=False,
                   z_uses_group_default=False)


def _grid(*fixtures, matrix=None):
    group = FixtureGroup("G", list(fixtures), matrix=matrix)
    config = Configuration(fixtures=list(fixtures), groups={"G": group})
    return build_grid(config, group)


def _row(grid, row):
    return [c.col for c in grid.cells if c.row == row]


class TestCells:
    def cells(self, make, model, mode):
        definition = get_definition(make, model)
        assert definition is not None
        return fixture_cells(definition, mode)

    def test_repeated_colours_are_pixels(self):
        layout = self.cells(*BAR)
        assert (layout.cols, layout.rows) == (1, 10)     # a body of 5 x 100 cm
        assert layout.places[0] == (0, 9)       # the first at the bottom
        assert sorted(layout.channels[0]) == [0, 1, 2, 3]
        assert sorted(layout.channels[9]) == [36, 37, 38, 39]

    def test_a_panel_is_not_a_line(self):
        layout = self.cells(*PANEL)
        assert (layout.cols, layout.rows) == (5, 5)
        assert layout.places[7] == (2, 1)
        assert layout.channels[7] == (8,)       # LED No. 8

    def test_heads_of_a_dimmer_strip(self):
        layout = self.cells("Showtec", "Sunstrip Active", "10 Channels Mode")
        assert (layout.cols, layout.rows) == (10, 1)
        assert layout.channels == tuple((i,) for i in range(10))

    @pytest.mark.parametrize("make, model, mode", [
        # <Layout> 18x12 and 12x1 count LEDs that DMX cannot reach.
        ("Stairville", "Retro Flat Par 18x12W RGBW ", "8 Channel"),
        ("Varytec", "Giga Bar 5 LED RGBW", "8 Channels"),
        ("Varytec", "Hero Spot 60", "14 Channel"),
        ("Martin", "MAC Aura", "Standard"),
        ("Varytec", "Hero Spot 60", "no such mode"),
    ])
    def test_one_cell(self, make, model, mode):
        assert self.cells(make, model, mode) == ONE_CELL

    def test_unknown_definition(self):
        assert fixture_cells(None, "x") == ONE_CELL


class TestGdtfCells:
    """The transpiled <Layout> is always one line; the geometry knows."""

    @pytest.fixture
    def cells_of(self, tmp_path, monkeypatch):
        def cells(places):
            text = BAR_DESCRIPTION
            for i, (x, y, z) in enumerate(places, start=1):
                text = text.replace(
                    f'Name="Pixel {i}" ',
                    f'Name="Pixel {i}" Position="{{1,0,0,{x}}}{{0,1,0,{y}}}'
                    f'{{0,0,1,{z}}}{{0,0,0,1}}" ')
            _write_gdtf(tmp_path, "a.gdtf", text)
            monkeypatch.setattr(fl, "fixture_search_dirs",
                                lambda: [(str(tmp_path), "gdtf")])
            fl.invalidate_fixture_caches()
            return fixture_cells(
                get_definition("Testlight", "Test Pixel Bar 5"), "16ch")
        yield cells
        fl.invalidate_fixture_caches()

    def test_pixels_go_where_their_geometry_is(self, cells_of):
        layout = cells_of([(0.4 - 0.2 * i, 0, 0) for i in range(5)])
        assert (layout.cols, layout.rows) == (5, 1)
        assert [col for col, _ in layout.places] == [4, 3, 2, 1, 0]

    def test_a_column_of_pixels(self, cells_of):
        layout = cells_of([(0, 0, -0.2 * i) for i in range(5)])
        assert (layout.cols, layout.rows) == (1, 5)
        assert [row for _, row in layout.places] == [0, 1, 2, 3, 4]

    def test_without_places_the_order_counts(self, cells_of):
        layout = cells_of([])
        assert (layout.cols, layout.rows) == (5, 1)
        assert [col for col, _ in layout.places] == [0, 1, 2, 3, 4]


class TestRows:
    def test_festival_trusses_are_three_rows(self):
        """7.0, 7.5 and 7.0 m high: by height back and front would be one."""
        config = Configuration.load(FESTIVAL)
        group = FixtureGroup("All", [
            f for name in ("Front Wash Truss", "Back Beam Truss",
                           "Mid Spot Truss")
            for f in config.groups[name].fixtures])
        assert rows_axis(config, group) == "depth"
        grid = build_grid(config, group)
        assert (grid.rows, grid.cols, len(grid.cells)) == (3, 12, 28)
        assert _row(grid, 0) == list(range(12))             # back, on top
        assert len(_row(grid, 1)) == len(_row(grid, 2)) == 8
        assert _row(grid, 2)[0] == 0 and _row(grid, 2)[-1] == 11

    def test_towers_follow_the_height(self):
        config = Configuration.load(FESTIVAL)
        group = FixtureGroup("T", [
            f for name in ("Side Tower L", "Side Tower R")
            for f in config.groups[name].fixtures])
        grid = build_grid(config, group)
        assert (grid.rows, grid.cols) == (4, 2)
        top = max(group.fixtures, key=lambda f: f.z)
        cell = grid.cells[group.fixtures.index(top)]
        assert (cell.row, cell.v) == (0, 1.0)

    def test_a_crooked_truss_is_one_row(self):
        grid = _grid(*(_fixture(str(i), x=i, y=0.3 * i) for i in range(6)))
        assert (grid.rows, grid.cols) == (1, 6)
        assert {c.v for c in grid.cells} == {0.5}

    def test_close_fixtures_keep_a_column_each(self):
        grid = _grid(_fixture("a", -4), _fixture("b", -3.9), _fixture("c", 4))
        assert _row(grid, 0) == [0, 1, 2]
        assert grid.cells[1].u == pytest.approx(0.0125)

    def test_crowded_right_end(self):
        """The last cells must not run out of columns."""
        grid = _grid(_fixture("a", -4), _fixture("b", 3.9), _fixture("c", 4))
        assert _row(grid, 0) == [0, 1, 2]

    def test_empty_group_and_single_fixture(self):
        assert _grid().cells == ()
        cell = _grid(_fixture("a", 2)).cells[0]
        assert (cell.row, cell.col, cell.u, cell.v) == (0, 0, 0.5, 0.5)

    def test_by_hand(self):
        fixtures = [_fixture(n, x) for x, n in enumerate("abc")]
        grid = _grid(*fixtures, matrix=MatrixGrid(rows={"a": 0, "b": 3,
                                                        "c": 0}))
        assert grid.rows == 4                               # 1 and 2: gaps
        assert [c.row for c in grid.cells] == [0, 3, 0]

    def test_a_new_fixture_joins_the_nearest_row(self):
        fixtures = [_fixture("a", y=3), _fixture("b", y=0),
                    _fixture("new", y=0.6)]
        group = FixtureGroup("G", fixtures,
                             matrix=MatrixGrid(rows={"a": 1, "b": 0}))
        config = Configuration(fixtures=fixtures, groups={"G": group})
        assert fixture_rows(config, group) == [1, 0, 0]

    def test_group_height_counts(self):
        """A fixture that takes its height from its primary group."""
        low, high = _fixture("low", z=9), _fixture("high", z=5)
        low.z_uses_group_default = True
        group = FixtureGroup("G", [low, high], default_z_height=1.0)
        config = Configuration(fixtures=[low, high], groups={"G": group})
        assert fixture_rows(config, group) == [1, 0]


class TestPixelsInTheGrid:
    def test_bars_side_by_side(self):
        """The bar stands: a wall of them, the first pixel at the bottom."""
        grid = _grid(*(_fixture(f"b{n}", n, kind=BAR, mounting="wall_back",
                                angles=(180.0, 0.0, 0.0)) for n in range(3)))
        assert (grid.rows, grid.cols) == (10, 3)
        assert [(c.row, c.col) for c in grid.cells] == [
            (row, col) for col in range(3) for row in range(9, -1, -1)]

    def test_a_roll_turns_a_standing_bar_round(self):
        grid = _grid(_fixture("b", kind=BAR, mounting="wall_back",
                              angles=(180.0, 0.0, 180.0)))
        assert [c.row for c in grid.cells] == list(range(10))

    @pytest.mark.parametrize("angles", [
        (0.0, 90.0, -90.0),     # hanging, on its side
        (180.0, 0.0, 90.0)])    # on the back wall
    def test_standing_bars_on_their_side(self, angles):
        grid = _grid(*(_fixture(name, x, kind=BAR, angles=angles)
                       for name, x in (("l", -1), ("r", 1))))
        assert (grid.rows, grid.cols) == (1, 20)
        assert _row(grid, 0) == list(range(20))
        us = [c.u for c in grid.cells]
        assert us == sorted(us) and us[0] == 0 and us[-1] == 1

    def test_a_strip_turned_round_runs_backwards(self):
        grid = _grid(_fixture("b", kind=STRIP, mounting="wall_back",
                              angles=(180.0, 0.0, 0.0)))
        assert _row(grid, 0) == list(range(9, -1, -1))

    def test_an_upright_strip_is_a_column(self):
        grid = _grid(_fixture("b", kind=STRIP, angles=(0.0, 0.0, 90.0)))
        assert (grid.rows, grid.cols) == (10, 1)
        assert [c.row for c in grid.cells] == list(range(9, -1, -1))

    def test_a_bar_on_the_side_wall_still_stands(self):
        grid = _grid(*(_fixture(f"b{n}", 4, y, kind=BAR,
                                angles=(90.0, 0.0, 0.0))
                       for n, y in enumerate((0, 0.1))))
        assert grid.rows == 10

    @pytest.mark.parametrize("angles", [
        (0.0, 90.0, 0.0), (0.0, -90.0, 0.0), (0.0, 0.0, 0.0)])
    def test_a_panel_keeps_its_picture(self, angles):
        grid = _grid(_fixture("p", kind=PANEL, angles=angles))
        assert (grid.rows, grid.cols) == (5, 5)
        assert [(c.row, c.col) for c in grid.cells] == [
            (row, col) for row in range(5) for col in range(5)]

    def test_a_par_beside_a_panel_is_in_the_middle(self):
        grid = _grid(_fixture("p", -1, kind=PANEL), _fixture("par", 1))
        assert grid.rows == 5
        assert grid.cells[-1].row == 2
        assert grid.fixture_rows == (0, 0)

    def test_no_cell_is_used_twice_in_the_festival(self):
        config = Configuration.load(FESTIVAL)
        group = FixtureGroup("All", list(config.fixtures))
        grid = build_grid(config, group)
        places = [(c.row, c.col) for c in grid.cells]
        assert len(set(places)) == len(places)
        assert all(0 <= r < grid.rows and 0 <= c < grid.cols
                   for r, c in places)


def test_a_group_added_while_the_rows_of_a_lane_are_looked_up():
    """The output asks for them while the window changes the groups."""
    lamp = _fixture("A")
    lamp.groups = ["Wall"]
    config = Configuration(fixtures=[lamp])

    class Watched(FixtureGroup):
        def __getattribute__(self, name):
            if name == "matrix":
                config.groups.setdefault("New", FixtureGroup("New", []))
            return super().__getattribute__(name)
    config.groups = {"Wall": Watched("Wall", [lamp]),
                     "Other": FixtureGroup("Other", [])}
    assert lane_surface(config, [lamp]) is not None
    assert "New" in config.groups


class TestSaved:
    def test_round_trip(self, tmp_path):
        fixture = _fixture("a")
        config = Configuration(fixtures=[fixture], groups={
            "G": FixtureGroup("G", [fixture], matrix=MatrixGrid(
                rows_from="height", rows={"a": 2}))})
        config.save(str(tmp_path / "p.lms"))
        loaded = Configuration.load(str(tmp_path / "p.lms"))
        assert loaded.groups["G"].matrix == MatrixGrid("height", {"a": 2})

    def test_a_group_without_a_grid_saves_as_before(self, tmp_path):
        fixture = _fixture("a")
        config = Configuration(fixtures=[fixture],
                               groups={"G": FixtureGroup("G", [fixture])})
        config.save(str(tmp_path / "p.lms"))
        assert "matrix" not in (tmp_path / "p.lms").read_text()
        assert Configuration.load(
            str(tmp_path / "p.lms")).groups["G"].matrix is None

    def test_a_renamed_fixture_keeps_its_row(self):
        a, b = _fixture("a"), _fixture("b")
        group = FixtureGroup("G", [a, b], matrix=MatrixGrid(
            rows={"a": 1, "b": 0}))
        a.name = "c"
        group.fixture_renamed("a", "c")
        assert group.matrix.rows == {"c": 1, "b": 0}
        assert group.fixture_order == ["c", "b"]


class TestDialog:
    @pytest.fixture
    def dialog(self, qapp):
        from gui.dialogs.matrix_grid_dialog import MatrixGridDialog
        fixtures = [_fixture(n, x, y) for n, x, y in (
            ("a", -1, 3), ("b", 1, 3), ("c", -1, 0), ("d", 1, 0))]
        group = FixtureGroup("G", fixtures)
        config = Configuration(fixtures=fixtures, groups={"G": group})
        dialog = MatrixGridDialog(config, group)
        dialog.show()
        qapp.processEvents()
        yield dialog
        dialog.close()
        dialog.deleteLater()

    def click(self, view, fixture, double=False, ctrl=False):
        from PyQt6.QtCore import Qt
        from PyQt6.QtTest import QTest
        act = QTest.mouseDClick if double else QTest.mouseClick
        act(view, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.ControlModifier if ctrl
            else Qt.KeyboardModifier.NoModifier,
            view.fixture_rect(fixture).center().toPoint())

    def test_select_and_move(self, dialog):
        assert not dialog.up_btn.isEnabled()
        self.click(dialog.view, 0)
        self.click(dialog.view, 1, ctrl=True)
        assert dialog.view.selected == {0, 1}
        dialog.down_btn.click()
        assert dialog.matrix.rows == {"a": 0, "b": 0, "c": 0, "d": 0}
        dialog.up_btn.click()
        assert dialog.matrix.rows == {"a": 0, "b": 0, "c": 1, "d": 1}
        assert "2 rows x 2 columns" in dialog.size_label.text()

    def test_double_click_takes_the_row(self, dialog):
        self.click(dialog.view, 2, double=True)
        assert dialog.view.selected == {2, 3}

    def test_reset_and_axis_forget_the_correction(self, dialog):
        self.click(dialog.view, 0)
        dialog.up_btn.click()
        assert dialog.view._grid.rows == 3
        dialog.reset_btn.click()
        assert dialog.matrix == MatrixGrid()
        dialog.up_btn.click()
        dialog.axis_combo.setCurrentIndex(
            dialog.axis_combo.findData("height"))
        assert dialog.matrix == MatrixGrid("height")
        assert dialog.view._grid.rows == 1

    def test_the_group_changes_only_with_the_result(self, dialog):
        self.click(dialog.view, 0)
        dialog.up_btn.click()
        assert dialog._group.matrix is None
        assert dialog.result_matrix().rows["a"] == 0
        dialog.use_check.setChecked(False)
        assert dialog.result_matrix() is None
        assert not dialog.up_btn.isEnabled()

    def test_the_cells_are_painted_in_the_group_colour(self, dialog):
        dialog._group.color = "#4ecbd4"
        image = dialog.view.grab().toImage()
        ratio = image.devicePixelRatio()
        center = dialog.view.fixture_rect(3).center() * ratio
        assert image.pixelColor(center.toPoint()).name() == "#4ecbd4"


@pytest.mark.parametrize("accept", [True, False])
def test_the_group_menu_applies_the_dialog(qapp, monkeypatch, accept):
    from PyQt6.QtWidgets import QDialog
    from gui.dialogs import matrix_grid_dialog
    from gui.tabs.fixtures_tab import FixturesTab, group_role_line
    monkeypatch.setattr(
        matrix_grid_dialog.MatrixGridDialog, "exec",
        lambda self: (QDialog.DialogCode.Accepted if accept
                      else QDialog.DialogCode.Rejected))
    fixture = _fixture("a")
    config = Configuration(fixtures=[fixture],
                           groups={"G": FixtureGroup("G", [fixture])})
    tab = FixturesTab(config)
    try:
        tab._edit_matrix("G")
        assert (config.groups["G"].matrix is not None) is accept
        assert ("Matrix" in group_role_line(config.groups["G"])) is accept
    finally:
        tab.deleteLater()
