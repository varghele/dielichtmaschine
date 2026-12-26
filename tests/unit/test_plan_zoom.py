"""Zoom and pan of the stage plan (finding 50 of docs/stage-setup-plan.md).

A new size of the window or a splitter threw away what the user had zoomed
to, and Fit View left out what stands beside the stage.
"""

import pytest
from PyQt6.QtCore import QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from config.models import Configuration, StageLayer
from tests.unit.test_stage_mouse import (       # noqa: F401 (fixture)
    LEFT, NONE, _lamp, plan)


def scale(view):
    return view.transform().m11()


def middle(view):
    """What is in the middle of the view, in scene pixels."""
    return view.mapToScene(view.viewport().rect().center())


def wheel(view, point, notches):
    for _ in range(abs(notches)):
        QApplication.sendEvent(view.viewport(), QWheelEvent(
            QPointF(point), QPointF(view.viewport().mapToGlobal(point)),
            QPoint(), QPoint(0, 120 if notches > 0 else -120), NONE,
            Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase,
            False))


def pan(plan, way):
    start = plan.view.viewport().rect().center()
    QTest.keyPress(plan.view, Qt.Key.Key_Space)
    plan.press(start)
    plan.move(start + way / 2)
    plan.move(start + way)
    plan.release(start + way)
    QTest.keyRelease(plan.view, Qt.Key.Key_Space)


def shows(view, thing):
    """Whether a thing in metres is in the view, with some room."""
    point = view.mapFromScene(QPointF(*view.meters_to_pixels(thing.x,
                                                             thing.y)))
    return view.viewport().rect().adjusted(8, 8, -8, -8).contains(point)


def near(a, b, px=2.0):
    return abs(a.x() - b.x()) <= px and abs(a.y() - b.y()) <= px


SIZES = [(700, 500), (1300, 420), (1000, 700), (420, 800)]


def test_a_new_size_fits_again(plan):       # noqa: F811
    view, seen = plan.view, set()
    for size in SIZES:
        view.resize(*size)
        assert near(middle(view), view.scene.sceneRect().center(),
                    1.5 / scale(view))
        seen.add(round(scale(view), 3))
    assert len(seen) == len(SIZES)


@pytest.mark.parametrize("how", ["wheel", "wheel out", "pan", "both"])
def test_a_new_size_leaves_what_the_user_chose(plan, how):      # noqa: F811
    view = plan.view
    corner = view.viewport().rect().topLeft() + QPoint(60, 60)
    if how in ("wheel", "both"):
        wheel(view, corner, 5)
    if how == "wheel out":
        wheel(view, corner, -3)
    if how in ("pan", "both"):
        before = middle(view)
        pan(plan, QPoint(120, -60))
        assert near(middle(view), before - QPointF(120, -60) / scale(view))
    zoom, seen = scale(view), middle(view)
    for size in SIZES * 3:
        view.resize(*size)
        assert scale(view) == zoom
        assert near(middle(view), seen, 1.5 / zoom)
    view.fit_to_stage()
    assert near(middle(view), view.scene.sceneRect().center(),
                1.5 / scale(view))
    view.resize(900, 600)       # and from now on it fits again
    fitted = scale(view)
    view.fit_to_stage()
    assert scale(view) == fitted


def test_a_wheel_that_does_nothing_is_no_zoom(plan):    # noqa: F811
    view = plan.view
    wheel(view, plan.at(-3.0, -2.0), 1)     # over a lamp
    before = scale(view)
    view.resize(500, 400)
    assert scale(view) != before


@pytest.mark.parametrize("zoomed", [False, True])
def test_no_key_scrolls_the_plan(plan, zoomed):     # noqa: F811
    """There is room all around the stage: Page Down five times and the
    plan was 60 m away. Nothing is selected here."""
    view = plan.view
    view.scene.clearSelection()
    if zoomed:
        wheel(view, view.viewport().rect().center(), 5)
    before, zoom = middle(view), scale(view)
    for key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up,
                Qt.Key.Key_Down, Qt.Key.Key_PageUp, Qt.Key.Key_PageDown,
                Qt.Key.Key_Home, Qt.Key.Key_End):
        for modifier in (Qt.KeyboardModifier.NoModifier,
                         Qt.KeyboardModifier.ShiftModifier,
                         Qt.KeyboardModifier.ControlModifier,
                         Qt.KeyboardModifier.AltModifier):
            for _ in range(3):
                QTest.keyClick(view, key, modifier)
            assert middle(view) == before, (key, modifier)
    assert view._moved is zoomed
    view.resize(700, 500)
    assert (scale(view) == zoom) is zoomed


def test_the_wheel_keeps_the_place_under_it(plan):      # noqa: F811
    """Also zoomed out, where the plan is smaller than the view."""
    view = plan.view
    point = view.viewport().rect().bottomRight() - QPoint(150, 130)
    for notch in [-1] * 6 + [1] * 9 + [-1] * 2:
        place = view.mapToScene(point)
        wheel(view, point, notch)
        # The view moves by whole pixels.
        assert near(view.mapToScene(point), place, 1.5 / scale(view))


def test_fit_takes_in_what_stands_beside_the_stage(plan):       # noqa: F811
    view, config = plan.view, plan.config
    before = scale(view)
    lamp = plan.lamp("PAR 1")
    lamp.x, lamp.y = -9.0, 0.0
    view.update_from_config()
    assert not shows(view, lamp)
    view.fit_to_stage()
    assert shows(view, lamp) and scale(view) < before
    truss = view.add_stage_element_at("truss-straight", 12.0, 5.0)
    view.add_spot(0.0, -11.0)
    view.fit_to_stage()
    things = [lamp, truss, config.spots["Spot1"]]
    assert all(shows(view, thing) for thing in things)
    # A place on the stage does not change what is shown.
    lamp.x, lamp.y = -4.9, 2.9
    view.delete_spots(["Spot1"])
    view.delete_elements(view.stage_element_items[:1])
    view.update_from_config()
    view.fit_to_stage()
    assert scale(view) == before


def test_fit_leaves_out_what_is_hidden(plan):       # noqa: F811
    view, lamp = plan.view, plan.lamp("PAR 1")
    before = scale(view)
    lamp.x, lamp.layer = 30.0, "Ground"
    plan.config.stage_layers[0].visible = False
    view.update_from_config()
    view.fit_to_stage()
    assert scale(view) == before


class TestTheTab:
    @pytest.fixture
    def tab(self, qapp):
        from gui.tabs.stage_tab import StageTab
        tab = StageTab(self.project())
        tab.update_from_config()
        tab.resize(1280, 642)
        tab.show()
        qapp.processEvents()
        yield tab
        tab.hide()
        tab.cleanup()
        tab.deleteLater()

    @staticmethod
    def project(x=2.0):
        return Configuration(fixtures=[_lamp("PAR", x, 0.0)],
                             stage_layers=[StageLayer("Ground", 0.0)])

    def test_the_splitter(self, tab):
        view = tab.stage_view
        wheel(view, view.viewport().rect().center(), 4)
        zoom, seen = scale(view), middle(view)
        tab.resize(1500, 800)
        QApplication.processEvents()
        assert scale(view) == zoom and near(middle(view), seen, 1.5 / zoom)

    def test_another_project_fits(self, tab):
        view = tab.stage_view
        wheel(view, view.viewport().rect().center(), 4)
        tab.update_from_config()        # the same one, as after an undo
        assert view._moved
        tab.config = self.project(x=14.0)
        tab.update_from_config()
        assert not view._moved
        assert shows(view, tab.config.fixtures[0])

    def test_another_stage_size_fits(self, tab):
        view = tab.stage_view
        tab.config.fixtures[0].x = 12.0
        tab.update_from_config()
        tab.stage_width.setValue(20.0)
        tab.stage_width.editingFinished.emit()
        assert view.stage_width_m == 20.0
        assert shows(view, tab.config.fixtures[0])
        assert near(middle(view), view.everything().center(),
                    1.5 / scale(view))

    def test_the_word_at_the_front_edge_is_found(self, tab, qapp):
        """The legend keeps clear of it, also when more is fitted."""
        from PyQt6.QtGui import QFontMetricsF
        view = tab.stage_view
        tab.config.fixtures[0].x = 14.0
        tab.update_from_config()
        view.fit_to_stage()
        font, *word = view._audience()
        for _ in range(2):
            place = view.mapFromScene(QFontMetricsF(
                font, view.viewport()).boundingRect(*word)).boundingRect()
            assert view.audience_rect().adjusted(-2, -2, 2, 2).contains(place)
            tab.resize(1500, 700)
            qapp.processEvents()
