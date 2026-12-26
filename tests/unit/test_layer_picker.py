"""The drop-down of the stage layers in the strip of the Stage tab.

Stage 8 of docs/stage-setup-plan.md, finding 17. That it never widens the
window: tests/visual/test_720p_layout.py; with the mouse of a real screen:
tests/desk/test_stage_window.py.
"""

import pytest
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QColor, QContextMenuEvent, QMouseEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from config.models import Configuration, StageLayer
from gui.theme_tokens import THEMES
from tests.unit.test_stage_mouse import _lamp, menus  # noqa: F401 (fixture)

LEFT = Qt.MouseButton.LeftButton
LONG = "Front of house delay tower, audience left, upper deck"


def layer_names(tab) -> list:
    """The layers in the drop-down, without the row ALL."""
    rows = tab.layer_picker.layer_list
    return [rows.item(n).text() for n in range(1, rows.count())]


@pytest.fixture
def make_tab(qapp):
    from gui.fonts import register_brand_fonts
    from gui.tabs.stage_tab import StageTab
    from gui.theme_manager import ThemeManager
    register_brand_fonts()
    ThemeManager().apply(qapp, "dark")
    tabs = []

    def make(layers=(("Ground", 0.0), ("Sky", 5.0, False), ("Mid", 3.0))):
        config = Configuration(
            fixtures=[_lamp(f"On {layer[0]}", n % 9 - 4.0, -2.0,
                            layer=layer[0]) for n, layer in enumerate(layers)],
            stage_layers=[StageLayer(*layer) for layer in layers])
        tab = StageTab(config)
        tab.update_from_config()
        tab.resize(1280, 642)
        tab.show()
        qapp.processEvents()
        tabs.append(tab)
        return tab

    yield make
    for tab in tabs:
        tab.layer_picker.popup.hide()
        tab.hide()
        tab.cleanup()
        tab.deleteLater()
    ThemeManager().apply(qapp, "dark")      # the next test expects it


@pytest.fixture
def tab(make_tab):
    return make_tab()


def visible(tab, name) -> bool:
    return tab.config.get_stage_layer(name).visible


def open_list(tab):
    QTest.mouseClick(tab.layer_picker, LEFT)
    assert tab.layer_picker.popup.isVisible()
    return tab.layer_picker.layer_list


def spot(rows, name, x=80) -> QPoint:
    """A point on the row of a layer; its eye is at the left."""
    item = next(rows.item(n) for n in range(rows.count())
                if rows.item(n).text() == name)
    rows.scrollToItem(item)
    return QPoint(x, rows.visualItemRect(item).center().y())


def click(rows, name, x=80):
    QTest.mouseClick(rows.viewport(), LEFT, pos=spot(rows, name, x))


EYE = 16


class TestClosed:
    def test_it_shows_the_active_layer_or_all(self, tab):
        picker = tab.layer_picker
        assert picker.closed_text() == ("ALL", "", "1")
        assert not picker.isChecked()
        tab._set_active_layer("Mid")
        assert picker.closed_text() == ("Mid", " · 3 m", "1")
        assert picker.isChecked()
        assert "Mid · 3 m" in picker.toolTip()
        assert "Hidden layers: 1" in picker.toolTip()
        tab._set_layer_visible("Sky", True)
        assert picker.closed_text() == ("Mid", " · 3 m", "")
        assert "Hidden" not in picker.toolTip()

    def test_a_long_name_is_cut_and_whole_in_the_tooltip(self, make_tab):
        short = make_tab(())
        tab = make_tab([(LONG, 12.25), ("Off", 1.0, False)])
        tab._set_active_layer(LONG)
        picker = tab.layer_picker
        name, height, hidden = picker.closed_text()
        assert name.endswith("…") and LONG.startswith(name[:-1])
        assert len(name) > 12
        assert (height, hidden) == (" · 12.25 m", "1")
        assert LONG in picker.toolTip()
        assert picker.width() == short.layer_picker.width() == 240

    def test_a_click_that_opens_it_does_not_look_like_a_layer(self, tab):
        """It is checked while a layer is active, not while it is open."""
        open_list(tab)
        assert not tab.layer_picker.isChecked()

    def test_the_list_of_the_side_panel_keeps_the_height(self, make_tab):
        tab = make_tab([(LONG, 12.25)])
        assert tab.layer_list.textElideMode() \
            == Qt.TextElideMode.ElideMiddle
        assert tab.layer_list.item(0).toolTip() == f"{LONG} (12.25 m)"
        tab._set_active_layer(LONG)
        assert tab.active_layer_label.minimumSizeHint().width() > 260
        assert tab.active_layer_label.minimumWidth() == 1
        badge = tab.active_layer_badge
        assert tab.stage_view.rect().contains(badge.geometry())
        assert LONG.upper() in badge.text()
        tab.stage_view.setFixedWidth(400)
        QApplication.processEvents()
        assert tab.stage_view.rect().contains(badge.geometry())
        assert badge.text().endswith("… 12.25 M · OTHERS DIMMED")


class TestTheMouse:
    def test_a_row_makes_its_layer_active(self, tab):
        rows = open_list(tab)
        assert [rows.item(n).text() for n in range(rows.count())] == [
            "ALL", "Ground", "Mid", "Sky"]
        click(rows, "Mid")
        assert not tab.layer_picker.popup.isVisible()
        view = tab.stage_view
        assert view.active_layer == "Mid"
        assert view.fixtures["On Ground"].ghosted
        assert not tab.layer_lock_hint.isHidden()
        click(open_list(tab), "ALL")
        assert view.active_layer is None
        assert not view.fixtures["On Ground"].ghosted
        assert tab.layer_lock_hint.isHidden()

    def test_a_hidden_layer_that_is_chosen_shows(self, tab):
        click(open_list(tab), "Sky")
        assert tab.stage_view.active_layer == "Sky"
        assert visible(tab, "Sky")
        assert tab.stage_view.fixtures["On Sky"].isVisible()

    def test_the_eye_hides_and_shows_and_the_list_stays(self, tab):
        rows = open_list(tab)
        for name in ("Ground", "Sky"):
            before = visible(tab, name)
            click(rows, name, EYE)
            assert visible(tab, name) is not before
            assert tab.stage_view.fixtures[f"On {name}"].isVisible() \
                is not before
        assert tab.layer_picker.popup.isVisible()
        assert tab.stage_view.active_layer is None
        # The side panel shows the same.
        assert [tab.layer_list.item(n).checkState() for n in range(3)] == [
            Qt.CheckState.Unchecked, Qt.CheckState.Checked,
            Qt.CheckState.Checked]

    def test_two_fast_clicks_on_an_eye_are_two(self, tab):
        rows = open_list(tab)
        point = spot(rows, "Ground", EYE)
        QTest.mouseClick(rows.viewport(), LEFT, pos=point)
        QTest.mouseDClick(rows.viewport(), LEFT, pos=point)
        # mouseDClick is a click and a double click.
        assert not visible(tab, "Ground")

    def test_hiding_the_active_layer_ends_it(self, tab):
        tab._set_active_layer("Ground")
        click(open_list(tab), "Ground", EYE)
        assert tab.stage_view.active_layer is None
        assert tab.layer_picker.closed_text()[0] == "ALL"

    def test_a_press_that_is_let_go_elsewhere_does_nothing(self, tab):
        rows = open_list(tab)
        QTest.mousePress(rows.viewport(), LEFT, pos=spot(rows, "Ground"))
        QTest.mouseRelease(rows.viewport(), LEFT, pos=spot(rows, "Mid"))
        assert tab.stage_view.active_layer is None
        assert tab.layer_picker.popup.isVisible()

    @pytest.mark.parametrize("on_button", [True, False])
    def test_a_click_beside_the_list_closes_it(self, tab, on_button):
        """On its button the click must not open it again."""
        open_list(tab)
        popup, picker = tab.layer_picker.popup, tab.layer_picker
        there = QPointF(picker.mapToGlobal(
            picker.rect().center() if on_button else QPoint(-200, 5)))
        QApplication.sendEvent(popup, QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(popup.mapFromGlobal(there.toPoint())), there, LEFT, LEFT,
            Qt.KeyboardModifier.NoModifier))
        assert not popup.isVisible()
        assert popup.testAttribute(
            Qt.WidgetAttribute.WA_NoMouseReplay) is on_button

    def right_click(self, rows, name):
        point = spot(rows, name)
        QApplication.sendEvent(rows.viewport(), QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, point,
            rows.viewport().mapToGlobal(point)))

    def test_the_menu_of_a_layer(self, tab, menus, monkeypatch):  # noqa: F811
        rows, asked = open_list(tab), []
        self.right_click(rows, "ALL")
        assert menus == []
        menus.pick = "Hide layer"
        self.right_click(rows, "Mid")
        assert menus == [["Hide layer", "Edit...", "Delete"]]
        assert not visible(tab, "Mid")
        assert tab.layer_picker.popup.isVisible()
        menus.pick = "Edit..."
        monkeypatch.setattr(tab, "_layer_dialog", lambda *a: asked.append(
            (a[1], tab.layer_picker.popup.isVisible())))
        self.right_click(rows, "Sky")
        assert asked == [("Sky", False)]
        menus.pick = "Delete"
        tab.config.fixtures[0].layer = ""       # then nobody is asked
        self.right_click(open_list(tab), "Ground")
        assert layer_names(tab) == ["Mid", "Sky"]


class TestTheKeys:
    def press(self, *keys):
        """As the window system does: to what has the focus."""
        for key in keys:
            popup = QApplication.activePopupWidget()
            target = (popup.focusWidget() or popup) if popup else None
            assert target is not None
            QTest.keyClick(target, key)

    @pytest.fixture
    def opened(self, tab):
        QTest.keyClick(tab.layer_picker, Qt.Key.Key_Down)
        assert tab.layer_picker.popup.isVisible()
        return tab

    def test_arrows_and_enter(self, opened):
        self.press(Qt.Key.Key_Down, Qt.Key.Key_Down, Qt.Key.Key_Return)
        assert opened.stage_view.active_layer == "Mid"
        assert not opened.layer_picker.popup.isVisible()
        # It opens where the active layer is.
        QTest.keyClick(opened.layer_picker, Qt.Key.Key_Return)
        self.press(Qt.Key.Key_Up, Qt.Key.Key_Enter)
        assert opened.stage_view.active_layer == "Ground"

    def test_escape_changes_nothing(self, opened):
        self.press(Qt.Key.Key_Down, Qt.Key.Key_Escape)
        assert not opened.layer_picker.popup.isVisible()
        assert opened.stage_view.active_layer is None

    def test_space_is_the_eye(self, opened):
        self.press(Qt.Key.Key_Space)        # ALL has none
        self.press(Qt.Key.Key_Down, Qt.Key.Key_Space)
        assert not visible(opened, "Ground")
        assert opened.layer_picker.popup.isVisible()
        self.press(Qt.Key.Key_Space)        # the row stays the current one
        assert visible(opened, "Ground")

    def test_the_buttons_below_the_rows(self, opened, monkeypatch):
        asked = []
        monkeypatch.setattr(opened, "_layer_dialog", lambda *a: asked.append(
            (len(a), opened.layer_picker.popup.isVisible())))
        self.press(Qt.Key.Key_End, Qt.Key.Key_Down, Qt.Key.Key_Return)
        assert asked == [(1, False)]        # Add Stage Layer, list closed


class TestTheButtons:
    def test_add_layer(self, tab, monkeypatch):
        monkeypatch.setattr(tab, "_layer_dialog", lambda *a: ("Booms", 1.5))
        open_list(tab)
        QTest.mouseClick(tab.layer_picker.add_button, LEFT)
        assert not tab.layer_picker.popup.isVisible()
        assert layer_names(tab) == ["Ground", "Booms", "Mid", "Sky"]

    def test_define_is_for_the_active_layer(self, tab, monkeypatch):
        """With ALL it edited the first one."""
        define, asked = tab.layer_picker.define_button, []
        monkeypatch.setattr(tab, "_layer_dialog",
                            lambda *a: asked.append(a[1]))
        assert not define.isEnabled()
        tab._define_layer()
        assert asked == []
        tab._set_active_layer("Mid")
        assert define.isEnabled()
        open_list(tab)
        QTest.mouseClick(define, LEFT)
        assert asked == ["Mid"]
        tab._set_active_layer(None)
        assert not define.isEnabled()


    @pytest.mark.parametrize("german", [False, True])
    def test_their_texts_are_whole(self, qapp, make_tab, german):
        from tests.visual.harness import CUT_OFF, cut_off_buttons
        from tests.visual.test_german_dialogs import _German
        translator = _German()
        if german:
            qapp.installTranslator(translator)
        try:
            tab = make_tab()
            tab._set_active_layer("Mid")
            open_list(tab)
            assert tab.layer_picker.add_button.isVisible()
            assert tab.layer_picker.closed_text()[2] == "1"
            assert cut_off_buttons(tab.layer_picker.popup) == [], CUT_OFF
        finally:
            qapp.removeTranslator(translator)


class TestManyLayers:
    @pytest.fixture
    def tab(self, make_tab):
        return make_tab([(f"{LONG} {n:02}", n / 2) for n in range(40)])

    def test_they_scroll_inside_the_list(self, tab):
        rows, popup = open_list(tab), tab.layer_picker.popup
        screen = tab.screen().availableGeometry()
        assert screen.contains(popup.geometry())
        assert popup.width() <= 420
        assert rows.verticalScrollBar().maximum() > 0
        assert rows.horizontalScrollBar().maximum() == 0
        assert tab.layer_picker.add_button.isVisible()
        QTest.keyClick(rows, Qt.Key.Key_End)
        QTest.keyClick(rows, Qt.Key.Key_Return)
        assert tab.stage_view.active_layer == f"{LONG} 39"
        rows = open_list(tab)       # and it opens there
        assert rows.viewport().rect().contains(
            rows.visualItemRect(rows.currentItem()))

    def test_an_eye_far_down_does_not_scroll_it_back(self, tab):
        rows = open_list(tab)
        click(rows, f"{LONG} 39", EYE)
        assert not visible(tab, f"{LONG} 39")
        bar = rows.verticalScrollBar()
        assert bar.value() == bar.maximum()

    @pytest.mark.parametrize("off", [500, 700])
    def test_it_opens_upwards_where_more_of_it_fits(self, make_tab, off):
        """A window that hangs over the lower edge of the screen."""
        tab = make_tab([(f"L {n}", float(n)) for n in range(12)])
        screen, button = tab.screen().availableGeometry(), tab.layer_picker
        tab.move(0, screen.bottom() - button.mapTo(
            tab, QPoint(0, 0)).y() - (720 - off))
        rows, popup = open_list(tab), tab.layer_picker.popup
        top = button.mapToGlobal(QPoint(0, 0)).y()
        assert screen.contains(popup.geometry())
        assert rows.verticalScrollBar().maximum() == 0      # all 13
        assert popup.geometry().bottom() < top
        assert popup.geometry().bottom() > top - 6
        popup.hide()
        tab.move(0, 0)
        open_list(tab)
        assert popup.y() > button.mapToGlobal(QPoint(0, 0)).y()

    def test_few_layers_need_no_scroll_bar(self, make_tab):
        for layers in ((), [("Ground", 0.0)], [("A", 0.0), ("B", 1.0)]):
            tab = make_tab(layers)
            rows = open_list(tab)
            assert rows.verticalScrollBar().maximum() == 0
            # And no room is left below them.
            assert tab.layer_picker.popup.height() <= rows.height() + 34
            tab.layer_picker.popup.hide()


def colours(rows, name):
    """The colours of the row of a layer, right of its eye."""
    image = rows.viewport().grab().toImage()
    row = rows.visualItemRect(next(
        rows.item(n) for n in range(rows.count())
        if rows.item(n).text() == name))
    return {QColor(image.pixel(x, y)).name()
            for x in range(36, row.right()) for y in range(
                row.top(), row.bottom())}


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_a_hidden_layer_is_grey_and_struck_out(qapp, tab, theme):
    from gui.theme_manager import ThemeManager
    ThemeManager().apply(qapp, theme)
    qapp.processEvents()
    rows, tokens = open_list(tab), THEMES[theme]
    grey, ink = (QColor(tokens[token]).name()
                 for token in ("text_disabled", "text"))
    # The text is smoothed, its ink is not quite the colour.
    paper = QColor(tokens["panel"]).lightness()

    def contrast(*names):
        return max(abs(QColor(name).lightness() - paper) for name in names)
    assert contrast(*colours(rows, "Sky")) <= contrast(grey) + 2
    assert contrast(*colours(rows, "Mid")) > (
        contrast(grey) + contrast(ink)) / 2
    line = rows.viewport().grab().toImage()
    middle = rows.visualItemRect(rows.item(3)).center().y()
    assert max(sum(QColor(line.pixel(x, y)).name() == grey
                   for x in range(36, 80))
               for y in range(middle - 4, middle + 5)) >= 15


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_a_button_reached_with_the_keys_has_no_foreign_frame(
        qapp, tab, theme):
    from gui.theme_manager import ThemeManager
    ThemeManager().apply(qapp, theme)
    tab._set_active_layer("Mid")
    rows, picker = open_list(tab), tab.layer_picker
    QTest.keyClick(rows, Qt.Key.Key_End)
    QTest.keyClick(rows, Qt.Key.Key_Down)
    QTest.keyClick(picker.add_button, Qt.Key.Key_Tab)
    qapp.processEvents()
    button = picker.define_button
    assert button.hasFocus()
    image = button.grab().toImage()
    # Its ground is that of the buttons under the mouse, up to the edge.
    raised = QColor(THEMES[theme]["raised"]).name()
    for y in range(1, 5):
        assert {QColor(image.pixel(x, y)).name()
                for x in range(3, image.width() - 1)} == {raised}


def test_it_stays_in_its_place_when_a_layer_is_chosen(qapp, tab):
    """The next click is on the same spot; the hint beside it pushed it."""
    before = tab.layer_picker.geometry()
    for name in ("Mid", "Sky", None):
        tab._set_active_layer(name)
        qapp.processEvents()
        assert tab.layer_lock_hint.isVisible() == bool(name)
        assert tab.layer_picker.geometry() == before
