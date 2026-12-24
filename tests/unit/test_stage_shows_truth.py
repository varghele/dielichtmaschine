"""What the Stage tab shows beside the plan is what is on the plan.

Stage 3 of docs/stage-setup-plan.md, findings 10, 26, 31, 34 and 35 (32,
the start screen, is in tests/e2e/test_home_steps.py). The mouse is that of
test_stage_mouse.py; the same in the real window: tests/desk.
"""

import pytest
from PyQt6.QtCore import QLocale, QRectF, Qt
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from config.models import Configuration, FixtureGroup, StageLayer
from gui.theme_tokens import THEMES
from tests.unit.test_stage_mouse import Plan, _lamp
from utils.app_settings import app_settings


def _config():
    fixtures = [_lamp(f"PAR {n + 1}", n - 3.0, -2.0, z=0.5,
                      z_uses_group_default=False) for n in range(6)]
    fixtures[4].layer = fixtures[5].layer = "Ground"
    return Configuration(
        fixtures=fixtures, groups={"G": FixtureGroup("G", list(fixtures))},
        stage_layers=[StageLayer(name="Ground", z_height=0.0),
                      StageLayer(name="Air", z_height=5.0)])


@pytest.fixture
def make_tab(qapp):
    from gui.fonts import register_brand_fonts
    from gui.tabs.stage_tab import StageTab
    from gui.theme_manager import ThemeManager
    register_brand_fonts()      # widths are measured: not in a system font
    ThemeManager().apply(qapp, "dark")
    for key in ("stage/section", "stage/right_splitter"):
        app_settings().remove(key)
    tabs = []

    def make(height=642):       # what is left of 720 below the shell
        tab = StageTab(_config())
        tab.update_from_config()
        tab.resize(1280, height)
        tab.show()
        qapp.processEvents()
        tabs.append(tab)
        return tab

    yield make
    for tab in tabs:
        tab.hide()
        tab.cleanup()
        tab.deleteLater()


@pytest.fixture
def tab(make_tab):
    return make_tab()


@pytest.fixture
def plan(tab):
    return Plan(tab.stage_view, tab.config)


def panel(tab):
    QTest.qWait(120)        # the changes of a drag are collected
    return (tab.stat_x.text(), tab.stat_y.text(), tab.stat_z.text(),
            tab.layer_combo.currentText(), tab.orientation_panel.z_spin.value())


def group_row(tab):
    return tab._group_readouts["G"].text()


class TestThePanelFollowsThePlan:
    def test_a_lamp_dragged_onto_a_truss(self, tab, plan):
        plan.truss()
        plan.click(-3.0, -2.0)
        assert panel(tab) == ("-3.00", "-2.00", "0.50", "No layer", 0.5)
        plan.drag((-3.0, -2.0), (-3.0, 1.0))
        assert panel(tab) == ("-3.00", "1.00", "4.00", "Truss 1 · 4 m", 4.0)

    def test_one_step_of_the_height_field_starts_at_the_height(
            self, tab, plan):
        plan.truss()
        plan.drag((-3.0, -2.0), (-3.0, 1.0))
        panel(tab)
        tab.orientation_panel.z_spin.stepUp()
        assert plan.lamp("PAR 1").z == pytest.approx(4.1)

    def test_during_the_drag_too(self, tab, plan):
        point = plan.at(-3.0, -2.0)
        plan.press(point)
        plan.move(plan.at(-2.0, -1.0))
        assert panel(tab)[:2] == ("-2.00", "-1.00")
        plan.release(plan.at(-2.0, -1.0))

    def test_the_group_row_names_the_new_layer(self, tab, plan):
        plan.truss()
        for x_m in (-3.0, -2.0, -1.0):
            plan.drag((x_m, -2.0), (x_m, 1.0))
        panel(tab)
        assert group_row(tab).upper() == "6X · TRUSS 1"

    def test_a_refresh_leaves_a_field_alone_while_typing(self, tab, plan):
        plan.click(-3.0, -2.0)
        field = tab.orientation_panel.z_spin
        edit = field.lineEdit()
        edit.selectAll()
        mark = field.locale().decimalPoint()
        for keys, shown in (("2", "2 m"), (mark, f"2{mark} m"),
                            ("5", f"2{mark}5 m")):
            QTest.keyClicks(edit, keys)
            panel(tab)
            assert edit.text() == shown
        assert plan.lamp("PAR 1").z == 2.5

    def test_the_text_of_a_lamp_that_hangs_where_it_stood(self, tab, plan):
        """Hung without moving: only its height and layer change, so the
        scene does not redraw it by itself."""
        plan.truss()
        item = tab.stage_view.fixtures["PAR 1"]
        item.setPos(*tab.stage_view.meters_to_pixels(-3.0, 1.0))
        QApplication.processEvents()
        redrawn = []
        tab.stage_view.scene.changed.connect(redrawn.extend)
        tab.stage_view.handle_fixture_drop(item)
        QApplication.processEvents()
        assert item.docked_to
        assert any(area.intersects(item.sceneBoundingRect())
                   for area in redrawn)


def hide_layer(tab, name, hidden=True):
    """Its tick box in the list of layers."""
    row = next(tab.layer_list.item(n) for n in range(tab.layer_list.count())
               if tab.layer_list.item(n).data(
                   Qt.ItemDataRole.UserRole) == name)
    row.setCheckState(Qt.CheckState.Unchecked if hidden
                      else Qt.CheckState.Checked)
    return row


class TestHiddenLayers:
    def struck(self, tab, name):
        chip = tab.layer_chips[name]
        labels = tab._layer_row_labels[name]
        row = next(tab.layer_list.item(n)
                   for n in range(tab.layer_list.count())
                   if tab.layer_list.item(n).data(
                       Qt.ItemDataRole.UserRole) == name)
        marks = {chip.font().strikeOut(), row.font().strikeOut(),
                 *(label.font().strikeOut() for label in labels)}
        assert len(marks) == 1
        return marks.pop()

    def test_the_chip_and_the_rows_are_struck_out(self, tab):
        assert not self.struck(tab, "Ground")
        hide_layer(tab, "Ground")
        assert self.struck(tab, "Ground") and not self.struck(tab, "Air")
        assert "hidden" in tab.layer_chips["Ground"].toolTip()
        tab._refresh_layer_list()       # they are built anew
        assert self.struck(tab, "Ground")
        hide_layer(tab, "Ground", False)
        assert not self.struck(tab, "Ground")
        assert "hidden" not in tab.layer_chips["Ground"].toolTip()

    def test_the_plan_and_the_3d_view_say_so(self, tab):
        notes = tab.hidden_note, tab.embedded_visualizer._hidden_note
        assert not any(note.isVisible() for note in notes)
        hide_layer(tab, "Ground")
        for note in notes:
            assert note.isVisible()
            assert note.text() == \
                "Hidden layers: 1 · Fixtures: 2 · DMX goes on"
        hide_layer(tab, "Ground", False)
        assert not any(note.isVisible() for note in notes)

    def test_a_hidden_layer_without_fixtures(self, tab):
        """Nothing is missing in 3D then, on the plan it may be a truss."""
        hide_layer(tab, "Air")
        assert tab.hidden_note.text() == "Hidden layers: 1"
        assert not tab.embedded_visualizer._hidden_note.isVisible()

    def test_the_count_follows_the_lamps(self, tab, plan):
        hide_layer(tab, "Ground")
        plan.click(-3.0, -2.0)
        tab.stage_view.assign_selected_to_layer("Ground")
        panel(tab)
        assert "Fixtures: 3" in tab.hidden_note.text()

    @pytest.mark.parametrize("active", [None, "Air"])
    @pytest.mark.parametrize("size, caption", [
        ((568, 575), False), ((1208, 935), True)])      # 720p and 1080p
    def test_the_note_covers_no_other_text(self, tab, size, caption, active):
        """Not the metre numbers of a square stage either; in a narrow
        window the caption makes room."""
        tab.config.stage_width = tab.config.stage_height = 8.5
        tab.update_from_config()
        hide_layer(tab, "Ground")
        tab._set_active_layer(active)
        # In German both are longer.
        tab.plan_caption.setText(
            "B\u00fchnenplan \u00b7 Draufsicht \u00b7 1 K\u00e4stchen = 0.5 m")
        tab.hidden_note.setText(
            "Ausgeblendete Layer: 1 \u00b7 Fixtures: 2 \u00b7 DMX l\u00e4uft weiter")
        view = tab.stage_view
        view.setFixedSize(*size)
        QApplication.processEvents()
        view.fit_to_stage()
        note = tab.hidden_note.geometry()
        assert view.rect().contains(note)
        # The digits; their box is 15 high.
        numbers = view.mapFromScene(QRectF(
            view.padding - 15, view.padding - 17,
            view.stage_width_m * view.pixels_per_meter + 30, 9)
        ).boundingRect()
        assert not note.intersects(numbers)
        assert tab.plan_caption.isVisible() == caption
        assert tab.active_layer_badge.isVisible() == bool(active)
        for other in (tab.plan_caption, tab.active_layer_badge):
            assert not (other.isVisible()
                        and note.intersects(other.geometry()))
        tab._set_active_layer(None)
        hide_layer(tab, "Ground", False)
        assert tab.plan_caption.isVisible()

    def test_a_click_on_the_group_says_who_is_left_out(
            self, tab, monkeypatch):
        said = []
        monkeypatch.setattr(tab, "_show_status", said.append)
        row = tab._group_rows_layout.itemAt(0).widget()
        QTest.mouseClick(row, Qt.MouseButton.LeftButton)
        assert said == [""]
        hide_layer(tab, "Ground")
        QTest.mouseClick(row, Qt.MouseButton.LeftButton)
        assert len(tab.stage_view.get_selected_fixtures()) == 4
        assert said.pop().endswith("2 fixture(s) (Ground)")
        tab._set_active_layer("Air")
        QTest.mouseClick(row, Qt.MouseButton.LeftButton)
        assert said.pop().endswith("6 fixture(s) (No layer, Ground)")
        tab._set_active_layer(None)
        hide_layer(tab, "Ground", False)
        QTest.mouseClick(row, Qt.MouseButton.LeftButton)
        assert said.pop() == ""     # nobody is left out any more


class TestTheStartSizes:
    @pytest.mark.parametrize("height, share", [(642, 0.4), (1002, 0.4)])
    def test_the_preview_gets_two_fifths(self, make_tab, height, share):
        preview, inspector = make_tab(height)._right_splitter.sizes()
        assert preview >= 220
        assert preview / (preview + inspector) == pytest.approx(
            share, abs=0.02)

    @pytest.mark.parametrize("saved", [42, 0])
    def test_a_strip_that_was_saved_is_repaired(self, make_tab, saved):
        from PyQt6.QtWidgets import QSplitter, QWidget
        old = QSplitter(Qt.Orientation.Vertical)
        old.addWidget(QWidget())
        old.addWidget(QWidget())
        old.resize(400, 546)
        old.setSizes([saved, 500])
        app_settings().setValue("stage/right_splitter", old.saveState())
        assert make_tab()._right_splitter.sizes()[0] >= 220


class TestTheStageSize:
    @pytest.mark.parametrize("language", ["en_US", "de_DE"])
    @pytest.mark.parametrize("typed", ["8.5", "8,5"])
    def test_half_metres_can_be_typed(self, tab, language, typed):
        """In German Qt takes the point for a mark between thousands."""
        for field, name in ((tab.stage_width, "stage_width"),
                            (tab.stage_height, "stage_height"),
                            (tab.grid_size, "grid_size")):
            field.setLocale(QLocale(language))
            field.lineEdit().selectAll()
            QTest.keyClicks(field.lineEdit(), typed)
            assert getattr(tab.config, name) == 8.5

    def test_the_size_of_the_project_is_shown(self, tab):
        tab.config.stage_width, tab.config.stage_height = 10.5, 12
        tab.update_from_config()
        assert (tab.stage_width.value(), tab.stage_height.value()) == (10.5, 12)
        assert tab.stage_height.text() == "12"

    def test_the_other_side_keeps_its_size(self, tab):
        tab.config.stage_width = 10.125
        tab.update_from_config()
        tab.stage_height.setValue(7)
        assert tab.config.stage_width == 10.125
        assert tab.stage_view.stage_width_m == 10.125

    def test_lamps_outside_the_stage_are_counted(self, tab, plan):
        assert not tab.outside_hint.isVisible()
        tab.stage_width.setValue(4)
        assert tab.outside_hint.isVisible()
        assert tab.outside_hint.text() == "Fixtures outside the stage: 1"
        plan.click(2.0, -2.0)
        plan.drag((2.0, -2.0), (2.0, -4.0))
        panel(tab)
        assert tab.outside_hint.text().endswith(": 2")
        tab.stage_width.setValue(10)
        tab.stage_height.setValue(10)
        assert not tab.outside_hint.isVisible()


class TestTheGrid:
    @pytest.mark.parametrize("width, grid", [
        (10.0, 0.5), (10.0, 0.25), (11.0, 1.0), (8.5, 0.5), (10.0, 0.3)])
    def test_a_line_runs_where_lamps_snap_to(self, qapp, width, grid):
        """Read from the picture of the plan, one metre behind the centre."""
        from gui.StageView import StageView
        view = StageView()
        view._stage_fill_color = QColor("black")
        view._stage_grid_color = QColor("white")
        view.updateStage(width, 6.0)
        view.updateGrid(size_m=grid)
        zoom = 4
        area = view.scene.sceneRect()
        image = QImage(int(area.width() * zoom), int(area.height() * zoom),
                       QImage.Format.Format_RGB32)
        painter = QPainter(image)
        painter.scale(zoom, zoom)
        view.drawBackground(painter, area)
        painter.end()
        # Between two lines that run across.
        y = view.meters_to_pixels(0, grid * 1.5)[1]
        lit = [x / zoom for x in range(image.width())
               if image.pixelColor(x, int(y * zoom)).lightness() > 200
               and x / zoom > view.padding + 3
               and x / zoom < area.width() - view.padding - 3]
        found = set()
        for x_px in lit:
            x_m = view.pixels_to_meters(x_px, 0)[0]
            nearest = round(x_m / grid) * grid
            assert x_m == pytest.approx(nearest, abs=0.021)     # one pixel
            found.add(round(x_m / grid))
        reach = int(width / 2 / grid - 0.1)
        # The centre line has the colour of its axis.
        assert found | {0} == set(range(-reach, reach + 1))
        view.deleteLater()

    def test_the_3d_views_get_the_new_grid(self, tab, monkeypatch):
        told = []
        monkeypatch.setattr(tab.embedded_visualizer, "set_config",
                            lambda config: told.append(config.grid_size))
        tab.grid_size.setValue(0.25)
        assert told == [0.25]


def test_the_struck_chip_is_grey_in_both_themes(qapp, make_tab):
    from gui.theme_manager import ThemeManager
    tab = make_tab()
    hide_layer(tab, "Ground")
    for theme in ("light", "dark"):
        ThemeManager().apply(qapp, theme)
        qapp.processEvents()
        ink = tab.layer_chips["Ground"].palette().buttonText().color()
        assert ink == QColor(THEMES[theme]["text_disabled"])
        assert tab._layer_row_labels["Ground"][0].palette().windowText(
            ).color() == QColor(THEMES[theme]["text_disabled"])
