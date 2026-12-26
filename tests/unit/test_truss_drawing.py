"""Stage elements have their true size on the plan and on the printed plot,
and a truss has a bay every half metre (stage 7 of docs/stage-setup-plan.md,
finding 19; gui/truss_drawing.py, utils/truss_shape.py).

Sizes and bays are measured in the picture, not asked of the code that draws
it. A click hits the metal, not the hole of a circle.
"""

from math import cos, hypot, pi, radians, sin

import numpy as np
import pytest
from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QImage, QPainter
from PyQt6.QtWidgets import QGraphicsScene

from config.models import Configuration, StageElement
from gui import truss_drawing
from gui.stage_items import LINE_PX, SMALLEST_BAY_PX, StageElementItem
from gui.stage_plot import StagePlotRenderer
from tests.unit.test_stage_mouse import plan     # noqa: F401
from utils.stage_element_catalog import CATALOG, is_truss
from utils.truss_shape import PROFILE_M

TRUSSES = [("truss-straight", 8.0, 0.3), ("truss-straight", 3.2, 0.3),
           ("truss-corner", 3.0, 3.0), ("truss-corner", 3.0, 2.0),
           ("truss-circle", 3.0, 3.0), ("truss-circle", 3.0, 2.0),
           ("truss-tower", 0.5, 0.5)]
OTHERS = [(kind, spec.width, spec.depth) for kind, spec in CATALOG.items()
          if not is_truss(kind)]
TURNS = [0.0, 30.0, 45.0, 90.0, 200.0]


class Picture:
    """How much is drawn where, in metres in the frame of the element:
    its middle is 0/0, x to the right and y down before it is turned."""

    def __init__(self, image, element, ppm, middle):
        image = image.convertToFormat(QImage.Format.Format_Alpha8)
        self.cover = np.frombuffer(
            image.constBits().asstring(image.sizeInBytes()), np.uint8
        ).reshape(image.height(), image.bytesPerLine())[
            :, :image.width()].astype(float) / 255
        self.ppm, self.middle = ppm, middle
        self.angle = radians(element.rotation)

    def size(self):
        """Width and depth of what is drawn, over the outside of the
        lines."""
        ys, xs = np.nonzero(self.cover > 0.5)
        xs = (xs + 0.5 - self.middle[0]) / self.ppm
        ys = (ys + 0.5 - self.middle[1]) / self.ppm
        along = xs * cos(self.angle) + ys * sin(self.angle)
        across = ys * cos(self.angle) - xs * sin(self.angle)
        assert abs(along.max() + along.min()) < 0.04    # in the middle
        assert abs(across.max() + across.min()) < 0.04
        return np.ptp(along), np.ptp(across)

    def lines_on(self, way):
        """How many lines a way (places in metres) crosses. What is less
        than 4 cm apart is one line: the edge of a slanted one comes and
        goes."""
        count, since = 0, 1.0
        last = way[0]
        for x, y in way:
            since += hypot(x - last[0], y - last[1])
            last = x, y
            column = int((x * cos(self.angle) - y * sin(self.angle))
                         * self.ppm + self.middle[0])
            row = int((x * sin(self.angle) + y * cos(self.angle))
                      * self.ppm + self.middle[1])
            if self.cover[row - 1:row + 2, column - 1:column + 2].max() > 0.4:
                count += since > 0.04
                since = 0.0
        return count


def on_the_plan(element, ppm=100.0):
    """The item as the view paints it, zoomed so that a metre is ``ppm``
    pixels of the screen."""
    scene = QGraphicsScene()
    item = StageElementItem(element, 50)
    scene.addItem(item)
    side = int(10 * ppm)
    image = QImage(side, side, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    scene.render(painter, QRectF(image.rect()), QRectF(-250, -250, 500, 500))
    painter.end()
    return Picture(image, element, ppm, (side / 2, side / 2))


def on_the_plot(element, dpi=300, stage=(8.0, 6.0)):
    """The elements of a real page, at its own scale and without its other
    ink. The scale comes from the stage as printed."""
    seen = {}

    class Page(StagePlotRenderer):
        def _draw_stage(self, painter, ox, oy, width, depth, ppm, *rest):
            seen.update(ppm=ppm, middle=(ox, oy))
            super()._draw_stage(painter, ox, oy, width, depth, ppm, *rest)

        def _draw_stage_elements(self, painter, *where):
            seen["where"] = where

        def _draw_truss_text(self, *args):
            pass

    config = Configuration(stage_width=stage[0], stage_height=stage[1])
    config.stage_elements = [element]
    size = int(297 * dpi / 25.4), int(210 * dpi / 25.4)
    page = Page(config, "rig")
    for draw in (lambda p: page._paint(p, *size, dpi / 25.4),
                 lambda p: StagePlotRenderer._draw_stage_elements(
                     page, p, *seen["where"])):
        image = QImage(*size, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        try:
            draw(painter)
        finally:
            painter.end()
    return Picture(image, element, seen["ppm"], seen["middle"])


SURFACES = pytest.mark.parametrize("surface", [on_the_plan, on_the_plot])


@SURFACES
class TestTrueSize:
    @pytest.mark.parametrize("turn", TURNS)
    @pytest.mark.parametrize("kind, width, depth", TRUSSES)
    def test_a_truss(self, qapp, surface, kind, width, depth, turn):
        picture = surface(StageElement(kind, width=width, depth=depth,
                                       rotation=turn))
        pixel = 2 / picture.ppm
        length, across = picture.size()
        assert length == pytest.approx(width, abs=pixel)
        assert across == pytest.approx(depth, abs=pixel)

    @pytest.mark.parametrize("turn", [0.0, 90.0])
    @pytest.mark.parametrize("kind, width, depth", OTHERS)
    def test_another_element(self, qapp, surface, kind, width, depth, turn):
        """Without the empty margin of its picture (a backdrop of 6 m
        measured 5.2 m)."""
        picture = surface(StageElement(kind, width=width, depth=depth,
                                       rotation=turn))
        length, across = picture.size()
        assert length == pytest.approx(width, abs=2 / picture.ppm)
        assert across == pytest.approx(depth, abs=2 / picture.ppm)


def straight_way(start, end, step=0.002):
    count = int(hypot(end[0] - start[0], end[1] - start[1]) / step)
    return [(start[0] + (end[0] - start[0]) * n / count,
             start[1] + (end[1] - start[1]) * n / count)
            for n in range(count + 1)]


@SURFACES
class TestBays:
    """On its centre line a bay has one diagonal, and there is one line
    between two bays."""

    @pytest.mark.parametrize("turn", TURNS)
    @pytest.mark.parametrize("length, count", [
        (8.0, 16), (3.2, 6), (3.3, 7), (1.0, 2), (0.6, 1), (0.4, 1)])
    def test_of_a_straight_truss(self, qapp, surface, length, count, turn):
        picture = surface(StageElement("truss-straight", width=length,
                                       depth=0.3, rotation=turn))
        way = straight_way((-length / 2 - 0.05, 0), (length / 2 + 0.05, 0))
        assert picture.lines_on(way) == 2 * count + 1

    def test_they_are_equal(self, qapp, surface):
        picture = surface(StageElement("truss-straight", width=3.3,
                                       depth=0.3))
        for n in range(1, 7):
            x = -1.65 + n * 3.3 / 7
            # Between the diagonals, which meet at one of the edges.
            for y in (-0.08, 0.08):
                assert picture.lines_on(
                    straight_way((x - 0.02, y), (x + 0.02, y))) == 1

    @pytest.mark.parametrize("turn", TURNS)
    def test_of_a_corner(self, qapp, surface, turn):
        """Arms of 3 and 2 m from the outside, less the joint of 0.3 m."""
        picture = surface(StageElement("truss-corner", width=3.0, depth=2.0,
                                       rotation=turn))
        x, y = -1.5 + PROFILE_M / 2, -1.0 + PROFILE_M / 2
        assert picture.lines_on(straight_way((x + 0.08, y), (1.55, y))) == 11
        assert picture.lines_on(straight_way((x, y + 0.08), (x, 1.05))) == 7
        # The joint has its diagonal, the open side nothing.
        assert picture.lines_on(
            straight_way((x - 0.1, y + 0.05), (x + 0.1, y + 0.05))) == 1
        assert picture.lines_on(straight_way((0.0, 0.0), (1.4, 0.9))) == 0

    @pytest.mark.parametrize("turn", TURNS)
    @pytest.mark.parametrize("size, count", [(3.0, 17), (2.0, 11), (6.0, 36)])
    def test_of_a_circle(self, qapp, surface, size, count, turn):
        """By the length of the ring in the middle of the metal."""
        assert count == round(pi * (size - PROFILE_M) / 0.5)
        picture = surface(StageElement("truss-circle", width=size, depth=size,
                                       rotation=turn))
        radius = (size - PROFILE_M) / 2
        start = 0.06 / radius    # beside the line at the start
        ring = [(radius * cos(start + 2 * pi * n / 9000),
                 radius * sin(start + 2 * pi * n / 9000))
                for n in range(9000)]
        assert picture.lines_on(ring) == 2 * count
        assert picture.lines_on(straight_way((0, 0), (radius - 0.2, 0))) == 0

    def test_of_a_tower(self, qapp, surface):
        """A square with a cross."""
        picture = surface(StageElement("truss-tower", width=0.5, depth=0.5))
        assert picture.lines_on(straight_way((-0.3, 0.1), (0.3, 0.1))) == 4


class TestLines:
    def test_as_thin_on_the_screen_at_every_zoom(self, qapp):
        truss = StageElement("truss-straight", width=8.0, depth=0.3)
        for ppm in (60.0, 100.0, 200.0):
            picture = on_the_plan(truss, ppm)
            column = picture.cover[:, int(picture.middle[0] - 0.24 * ppm)]
            top = column[:int(picture.middle[1] - 0.08 * ppm)]
            assert top.sum() == pytest.approx(LINE_PX, abs=0.7)

    @pytest.mark.parametrize("surface", [on_the_plan, on_the_plot])
    def test_a_backdrop_is_no_heavier_than_a_truss(self, qapp, surface):
        """Its stretched picture had lines four times as thick."""
        columns = []
        for kind in ("backdrop", "truss-straight"):
            picture = surface(StageElement(kind, width=8.0, depth=0.3))
            x = int(picture.middle[0] - 0.24 * picture.ppm)
            y = int(picture.middle[1] - 0.08 * picture.ppm)
            columns.append(picture.cover[:y, x].sum())
        assert columns[0] == pytest.approx(columns[1], abs=0.7)

    def test_the_grid_is_no_thicker_when_zoomed_in(self, plan):  # noqa: F811
        """At four times the zoom it was heavier than a truss."""
        view = plan.view
        view.scale(4.0, 4.0)
        view.centerOn(*view.meters_to_pixels(0.25, 0.25))
        view.scene.clear()
        view.fixtures.clear()
        image = view.viewport().grab().toImage()
        row = [image.pixelColor(x, image.height() // 2).rgb()
               for x in range(image.width())]
        ground = max(set(row), key=row.count)
        other = sum(colour != ground for colour in row)
        lines = sum(a == ground != b for a, b in zip(row, row[1:]))
        assert lines and other <= 2 * lines

    def test_fewer_bays_when_they_would_blur(self, qapp):
        drawn = [truss_drawing.drawn_bays(8.0, ppm, SMALLEST_BAY_PX)
                 for ppm in (50, 17, 10, 5, 0.1)]
        assert drawn == [16, 8, 8, 4, 1]

    @pytest.mark.parametrize("ppm", [6.0, 12.0])
    def test_the_size_stays_true_far_out(self, qapp, ppm):
        picture = on_the_plan(StageElement(
            "truss-straight", width=8.0, depth=0.3), ppm)
        assert picture.size()[0] == pytest.approx(8.0, abs=2.1 / ppm)


class TestSmallOnes:
    @pytest.mark.parametrize("size", [0.1, 0.4])
    def test_the_smallest_ones_can_be_drawn(self, qapp, size):
        for kind in ("truss-straight", "truss-corner", "truss-circle",
                     "truss-tower"):
            truss = StageElement(kind, width=size, depth=size)
            assert on_the_plan(truss).cover.max() > 0.5


class TestClicks:
    def test_not_the_hole_of_a_circle(self, plan):     # noqa: F811
        plan.view.add_stage_element_at("truss-circle", 2.0, 1.0)
        assert plan.hit(2.0, 1.0) is None
        assert plan.hit(2.0, 2.0) is None
        for x, y in ((3.35, 1.0), (0.65, 1.0), (2.0, 2.35), (2.0, -0.35)):
            assert plan.hit(x, y) == "truss-circle"

    def test_not_the_open_side_of_a_corner(self, plan):     # noqa: F811
        corner = plan.view.add_stage_element_at("truss-corner", 2.0, 1.0)
        item = plan.view.stage_element_items[-1]
        item.set_size(3.0, 3.0)
        assert plan.hit(2.5, 0.5) is None
        assert plan.hit(3.0, 2.35) == "truss-corner"
        assert plan.hit(0.65, 0.0) == "truss-corner"
        item.set_geometry(rotation=90.0)    # the joint goes to the right
        assert corner.rotation == 90.0
        assert plan.hit(1.5, 0.5) is None
        assert plan.hit(3.35, 0.0) == "truss-corner"
        assert plan.hit(1.0, 2.35) == "truss-corner"

    @pytest.mark.parametrize("kind", ["truss-straight", "truss-corner",
                                      "truss-circle", "truss-tower"])
    @pytest.mark.parametrize("turn", TURNS)
    def test_a_few_pixels_beside_the_metal(self, qapp, kind, turn):
        """A thin truss must not be hard to grab."""
        spec = CATALOG[kind]
        item = StageElementItem(StageElement(
            kind, width=spec.width, depth=spec.depth, rotation=turn), 50)
        inside = item.shape()
        assert item.boundingRect().contains(inside.boundingRect())
        a = radians(turn)
        # Above the metal in the middle of its upper edge.
        # A tower is smaller than a lamp on it and has a wider edge.
        edge = 10 if kind == "truss-tower" else 4
        for beside, hit in ((0, True), (edge - 0.5, True),
                            (edge + 0.5, False)):
            x, y = 0.0, -spec.depth * 25 - beside
            assert inside.contains(QPointF(
                x * cos(a) - y * sin(a), x * sin(a) + y * cos(a))) is hit

    def test_the_frame_of_a_selected_circle_leaves_its_hole_free(self, qapp):
        element = StageElement("truss-circle", width=3.0, depth=3.0)
        scene = QGraphicsScene()
        item = StageElementItem(element, 50)
        scene.addItem(item)
        for mark in (lambda: item.setSelected(True),
                     lambda: item.set_catching(True)):
            mark()
            image = QImage(200, 200, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            scene.render(painter, QRectF(image.rect()),
                         QRectF(-100, -100, 200, 200))
            painter.end()
            assert image.pixelColor(100, 100).alpha() == 0
            assert image.pixelColor(100 + 75 + 3, 100).alpha() > 100
