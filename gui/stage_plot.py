# gui/stage_plot.py
"""Stage plot export: the rig plot a touring engineer hands to the venue.

Draws directly from the Configuration onto any QPaintDevice (vector PDF
via QPdfWriter or raster PNG via QImage), independent of the interactive
StageView (no selection chrome, no theme colors, print-friendly white
background).

What the page promises: everything that is counted is on it, however far
from the stage it stands; it has a usual scale and is true to it; a height is
printed wherever the layer does not give it; hidden layers are left out and
named (or printed on request).

The audience is at the bottom, as on the Stage tab (negative stage-Y). The
sides are named as the performer sees them, and depth counts from the front
edge: on the plot only (decided by the user on 2026-12-27, number 9 in
docs/stage-setup-plan.md).

First everything with a fixed place is drawn (the stage, elements, lamps),
then the texts look for theirs. Each of them is in ``shapes`` with its outline
(gui/plot_sheet.py). The lamps are in gui/plot_lamps.py, the legend in
gui/plot_legend.py.
"""

from __future__ import annotations

import datetime
import math
import os
from typing import List, Optional

from PyQt6.QtCore import (
    QBuffer, QCoreApplication, QIODevice, QLineF, QMarginsF, QPointF, QRectF,
    Qt,
)
from PyQt6.QtGui import (
    QBrush, QColor, QFontMetricsF, QImage, QPageLayout, QPageSize, QPainter,
    QPainterPath, QPdfWriter, QPen, QPolygonF, QTransform,
)

from config.models import atomic_write, primary_group
from utils.stage_element_catalog import is_tower, is_truss
from utils.truss_shape import shape_of
from gui import plot_lamps, truss_drawing
from gui.plot_legend import Legend, Row, Section
from gui.plot_sheet import (
    Shapes, Sheet, around, bar_length, best_place, largest_scale, side_of,
)
from gui.theme_tokens import STAGE_PLOT

# Landscape paper presets: name -> (width_mm, height_mm, QPageSize id).
PAPER_PRESETS = {
    "A4": (297.0, 210.0, QPageSize.PageSizeId.A4),
    "A3": (420.0, 297.0, QPageSize.PageSizeId.A3),
    "A2": (594.0, 420.0, QPageSize.PageSizeId.A2),
}

#: The lines of a truss, and its narrowest bay.
LINE_MM = 0.3
SMALLEST_BAY_MM = 1.6

#: The page around everything: its edge, and the title block.
MARGIN_MM, TITLE_MM = 8.0, 13.0
#: The room around the drawing for the numbers, the names of the sides and
#: AUDIENCE: left, top, right, bottom.
AROUND_MM = (14.0, 7.0, 8.0, 11.0)
#: The foot of the legend, where the scale bar always is.
FOOT_MM, SCALE_BAR_MM = 15.0, 44.0


def _metres(value: float) -> str:
    """4 m, 2.6 m, 3.25 m."""
    return f"{round(value, 2) + 0.0:g} m"


def nice_label_step(ppm: float, min_px: float) -> float:
    """Smallest step from {1, 2, 5, 10, ...} meters whose spacing on
    paper is at least ``min_px``."""
    step = 1.0
    while step * ppm < min_px:
        step *= 2 if str(step)[0] in "15" else 2.5
    return step


class StagePlotRenderer:
    """Renders a Configuration as a printable stage plot."""

    def __init__(self, config, title: str = "", include_hidden: bool = False):
        self.config = config
        self.include_hidden = include_hidden
        self.sheet: Optional[Sheet] = None      # of the page drawn last
        self.shapes: Optional[Shapes] = None    # and all that is on it
        self.area = QRectF()    # of the page, without title and legend
        self.symbols: list = []
        self.captions: list = []    # [(plot_lamps.Caption, its box)]
        if not title:
            loaded_from = getattr(config, '_loaded_from', None)
            title = (os.path.splitext(os.path.basename(loaded_from))[0]
                     if loaded_from else "Stage Plot")
        self.title = title

    # ── What is on the page ───────────────────────────────────────────

    def is_shown(self, thing) -> bool:
        """Whether a fixture or stage element is printed: one rule for
        both, that of the plan (hidden layers are left out)."""
        return self.include_hidden or self.config.is_fixture_visible(thing)

    def fixtures(self) -> list:
        return [f for f in self.config.fixtures if self.is_shown(f)]

    def elements(self) -> list:
        return [e for e in self.config.stage_elements if self.is_shown(e)]

    def _left_out(self) -> list:
        """[(layer, its lamps, its elements)] of what is not printed."""
        hidden = {}
        for things, column in ((self.config.fixtures, 0),
                               (self.config.stage_elements, 1)):
            for thing in things:
                if not self.is_shown(thing):
                    hidden.setdefault(thing.layer, ([], []))[column].append(
                        thing)
        return [(layer.name, *hidden[layer.name])
                for layer in self.config.layers_by_height()
                if layer.name in hidden]

    @staticmethod
    def _amount(lamps, elements) -> str:
        """"16 lamps, 1 element"."""
        # The truss of a layer of lamps goes without saying.
        others = sum(not is_truss(e.kind) for e in elements)
        trusses = 0 if lamps else len(elements) - others
        words = []
        if lamps:
            words.append((QCoreApplication.translate("StagePlot", "{0} lamp")
                          if len(lamps) == 1 else QCoreApplication.translate(
                              "StagePlot", "{0} lamps")).format(len(lamps)))
        if others:
            words.append((QCoreApplication.translate(
                "StagePlot", "{0} element") if others == 1
                else QCoreApplication.translate(
                    "StagePlot", "{0} elements")).format(others))
        if trusses:
            words.append((QCoreApplication.translate("StagePlot", "{0} truss")
                          if trusses == 1 else QCoreApplication.translate(
                              "StagePlot", "{0} trusses")).format(trusses))
        return ", ".join(words)

    def not_shown(self, short: bool = False) -> str:
        """The line that names what the page leaves out, "" for nothing:
        "Not shown: Front Truss (16 lamps)". ``short`` gives the sums."""
        hidden = self._left_out()
        if not hidden:
            return ""
        if short and len(hidden) > 1:
            lamps, elements = (sum((layer[i] for layer in hidden), [])
                               for i in (1, 2))
            what = QCoreApplication.translate(
                "StagePlot", "{0} layers ({1})").format(
                    len(hidden), self._amount(lamps, elements))
        else:
            what = ", ".join(f"{name} ({self._amount(*things)})"
                             for name, *things in hidden)
        return QCoreApplication.translate(
            "StagePlot", "Not shown: {0}").format(what)

    def height_text(self, fixture, always: bool = False) -> str:
        """"H 4.5 m", or "" for a lamp at the height the legend gives for
        its layer, unless it is ``always`` asked for."""
        z = fixture.get_effective_z(primary_group(self.config, fixture))
        layer = self.config.get_stage_layer(fixture.layer)
        if not always and layer is not None \
                and abs(layer.z_height - z) < 0.005:
            return ""
        return QCoreApplication.translate(
            "StagePlot", "H {0}").format(_metres(z))

    def bounds(self) -> QRectF:
        """The stage with everything that is printed, in metres, x to the
        right and y down the page (towards the audience)."""
        w = float(self.config.stage_width or 10.0)
        d = float(self.config.stage_height or 6.0)
        box = QRectF(-w / 2, -d / 2, w, d)
        for f in self.fixtures():
            box = box.united(QRectF(f.x - 0.05, -f.y - 0.05, 0.1, 0.1))
        for e in self.elements():
            turned = QTransform().rotate(e.rotation).mapRect(
                QRectF(-e.width / 2, -e.depth / 2, e.width, e.depth))
            box = box.united(turned.translated(e.x, -e.y))
        return box

    # ── Entry points ──────────────────────────────────────────────────

    def render(self, path: str, paper: str = "A4", dpi: int = 300) -> str:
        """Render to ``path``; format from the extension (.pdf / .png).
        Returns the format string."""
        ext = os.path.splitext(path)[1].lower()
        if ext == ".pdf":
            self.render_pdf(path, paper)
            return "pdf"
        if ext == ".png":
            self.render_png(path, paper, dpi)
            return "png"
        raise ValueError(f"Unsupported extension: {ext!r}. Use .pdf or .png.")

    def render_pdf(self, path: str, paper: str = "A4") -> None:
        w_mm, h_mm, page_id = PAPER_PRESETS[paper]
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        writer = QPdfWriter(buffer)
        writer.setTitle(self.title)
        writer.setResolution(300)
        writer.setPageSize(QPageSize(page_id))
        writer.setPageOrientation(QPageLayout.Orientation.Landscape)
        writer.setPageMargins(QMarginsF(0, 0, 0, 0))

        px_per_mm = 300 / 25.4
        self._paint_on(writer, w_mm * px_per_mm, h_mm * px_per_mm, px_per_mm)
        self._save(path, buffer)

    def render_png(self, path: str, paper: str = "A4", dpi: int = 300) -> None:
        w_mm, h_mm, _ = PAPER_PRESETS[paper]
        px_per_mm = dpi / 25.4
        image = QImage(int(w_mm * px_per_mm), int(h_mm * px_per_mm),
                       QImage.Format.Format_ARGB32)
        image.fill(QColor(STAGE_PLOT["paper"]))
        # Programs that print it need to know how large it is.
        image.setDotsPerMeterX(round(dpi / 0.0254))
        image.setDotsPerMeterY(round(dpi / 0.0254))
        self._paint_on(image, image.width(), image.height(), px_per_mm)
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buffer, "PNG"):
            raise OSError("The picture could not be made.")
        self._save(path, buffer)

    def _paint_on(self, device, page_w: float, page_h: float,
                  px_per_mm: float) -> None:
        painter = QPainter()
        # Qt reports a device it cannot paint on only here.
        if not painter.begin(device):
            raise OSError("The page could not be drawn.")
        try:
            if isinstance(device, QImage):
                painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._paint(painter, page_w, page_h, px_per_mm)
        finally:
            painter.end()

    @staticmethod
    def _save(path: str, buffer: QBuffer) -> None:
        """The finished page into ``path``, whole or not at all. Writing
        to the file from Qt fails without a word: a folder that cannot be
        written, a full disk."""
        data = bytes(buffer.data())
        if not data:
            raise OSError("The page could not be drawn.")
        try:
            atomic_write(path, lambda f: f.write(data), binary=True)
        except OSError as error:
            # It names its temporary file, which nobody has asked for.
            raise OSError(error.errno, error.strerror, path) from error

    # ── Layout ────────────────────────────────────────────────────────

    def _paint(self, painter: QPainter, page_w: float, page_h: float,
               px_per_mm: float) -> None:
        mm = px_per_mm
        sheet = self.sheet = Sheet(page_w, page_h, mm)
        self.shapes = Shapes(12 * mm)
        painter.fillRect(sheet.page, QColor(STAGE_PLOT["paper"]))
        whole = sheet.page.adjusted(
            MARGIN_MM * mm, (MARGIN_MM + TITLE_MM) * mm,
            -MARGIN_MM * mm, -MARGIN_MM * mm)

        stacks = plot_lamps.stacks(self.config, self.fixtures())
        letters = plot_lamps.group_letters(self.config)
        # The drawing keeps at least half of the page.
        most = max(1, int((0.5 * page_w / mm + 5) / 59))
        legend = Legend(sheet, self._sections(stacks, letters),
                        whole.height() - FOOT_MM * mm, most)
        column = QRectF(whole.right() - legend.width, whole.top(),
                        legend.width, whole.height())
        area = self.area = QRectF(whole.topLeft(), QPointF(
            column.left() - 4 * mm, whole.bottom()))
        left, top, right, bottom = (side * mm for side in AROUND_MM)

        def size_at(scale):
            sheet.set_scale(scale)
            box = self._drawn(stacks)
            return box.width(), box.height()

        room = area.adjusted(left, top, -right, -bottom)
        sheet.set_scale(largest_scale(size_at, (room.width(), room.height())))
        sheet.middle = room.center() - self._drawn(stacks).center()

        notes = [self.not_shown()]
        # A mark far out in the house must not shrink the whole rig.
        marks = {name: spot for name, spot in self.config.spots.items()
                 if area.contains(sheet.at(spot.x, spot.y))}
        lost = [name for name in self.config.spots if name not in marks]
        if lost:
            notes.append(QCoreApplication.translate(
                "StagePlot", "Marks off the page: {0}").format(
                    ", ".join(lost)))
        self._draw_title_block(painter, [n for n in notes if n])
        self._draw_stage(painter)
        self._draw_stage_elements(painter)
        self._draw_lamps(painter, stacks)
        self._draw_marks(painter, marks)
        # From here on only texts.
        self._draw_edges(painter, self._drawn(stacks))
        for element in self.elements():
            if is_truss(element.kind):
                self._draw_truss_text(painter, element)
            elif element.label:
                self._draw_element_label(painter, element)
        self._draw_captions(painter, stacks, letters)
        self._draw_mark_names(painter, marks)
        legend.draw(painter, column)
        self._draw_scale_bar(painter, column)

    def _drawn(self, stacks) -> QRectF:
        """The box of the stage with all lamps and elements on the page, at
        the scale of the sheet: symbols do not get smaller with it."""
        sheet = self.sheet
        box = self._stage_rect()
        for element in self.elements():
            box = box.united(self._element_shape(element).boundingRect())
        for stack in stacks:
            lamp = stack.top.fixture
            box = box.united(plot_lamps.symbol_of(
                sheet, stack, sheet.at(lamp.x, lamp.y)).box())
        return box

    def _stage_size(self) -> tuple:
        return (float(self.config.stage_width or 10.0),
                float(self.config.stage_height or 6.0))

    def _stage_rect(self) -> QRectF:
        wide, deep = self._stage_size()
        return QRectF(self.sheet.at(-wide / 2, deep / 2),
                      self.sheet.at(wide / 2, -deep / 2))

    def _placed(self, element) -> QTransform:
        """From the frame of a stage element to the page."""
        at = self.sheet.at(element.x, element.y)
        return QTransform().translate(at.x(), at.y()).rotate(element.rotation)

    def _element_shape(self, element) -> QPolygonF:
        """The outline of a stage element on the page."""
        w, d = (size * self.sheet.metre
                for size in (element.width, element.depth))
        return self._placed(element).map(QPolygonF(
            QRectF(-w / 2, -d / 2, w, d)))

    # ── What has its place ────────────────────────────────────────────

    def _pen(self, ink: str, mm: float, style=Qt.PenStyle.SolidLine) -> QPen:
        # Flat ends: a line is as long as it says.
        return QPen(QColor(STAGE_PLOT[ink]), mm * self.sheet.mm, style,
                    Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.MiterJoin)

    def _draw_stage(self, painter) -> None:
        sheet, mm = self.sheet, self.sheet.mm
        wide, deep = self._stage_size()
        stage = self._stage_rect()

        # Grid first (light), then the outline on top. It starts where the
        # numbers do: at the centre line and at the front edge.
        grid = float(getattr(self.config, 'grid_size', 0.5) or 0.5)
        lines = []
        for n in range(int(wide / 2 / grid + 1e-6) + 1):
            for x in {n * grid, -n * grid}:
                lines.append(QLineF(sheet.at(x, -deep / 2),
                                    sheet.at(x, deep / 2)))
        for n in range(int(deep / grid + 1e-6) + 1):
            y = n * grid - deep / 2
            lines.append(QLineF(sheet.at(-wide / 2, y),
                                sheet.at(wide / 2, y)))
        painter.setPen(self._pen("grid", 0.15))
        painter.drawLines(lines)

        painter.setPen(self._pen("ink", 0.4))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(stage)
        half = 0.2 * mm
        for corner, other in ((stage.topLeft(), stage.topRight()),
                              (stage.bottomLeft(), stage.bottomRight()),
                              (stage.topLeft(), stage.bottomLeft()),
                              (stage.topRight(), stage.bottomRight())):
            self.shapes.add("edge", QRectF(corner, other).adjusted(
                -half, -half, half, half))

        x = sheet.middle.x()
        out = 3 * mm
        painter.setPen(self._pen("ink", 0.25, Qt.PenStyle.DashDotLine))
        painter.drawLine(QLineF(x, stage.top() - out, x,
                                stage.bottom() + out))
        self.shapes.add("centre", QRectF(
            x - 0.125 * mm, stage.top() - out, 0.25 * mm,
            stage.height() + 2 * out))

    def _draw_stage_elements(self, painter) -> None:
        """Static stage elements (risers, wedges, truss shapes, ...)
        under the fixtures, drawn like on the plan (gui/truss_drawing.py).
        Hidden layers are skipped like those of the fixtures."""
        sheet, mm = self.sheet, self.sheet.mm
        for element in self.elements():
            placed = self._placed(element)
            painter.save()
            painter.setTransform(placed, True)
            truss_drawing.draw(
                painter, element, sheet.metre, QColor(STAGE_PLOT["truss"]),
                LINE_MM * mm, SMALLEST_BAY_MM * mm,
                self._pen("gray", 0.25, Qt.PenStyle.DashLine))
            if element.kind == "truss-circle":
                # Its distances are those of its middle.
                painter.setPen(self._pen("gray", 0.25))
                arm = mm
                painter.drawLine(QLineF(-arm, 0, arm, 0))
                painter.drawLine(QLineF(0, -arm, 0, arm))
                self.shapes.add("mark", placed.mapRect(
                    QRectF(-arm, -arm, 2 * arm, 2 * arm)), element)
            painter.restore()
            if is_truss(element.kind):
                self.shapes.add("metal", placed.map(
                    truss_drawing.outline(element, sheet.metre)), element)
            else:
                self.shapes.add("element", self._element_shape(element),
                                element)

    def _draw_lamps(self, painter, stacks) -> None:
        """The symbols; ``self.symbols`` has them for the texts."""
        sheet = self.sheet
        self.symbols = []
        for stack in stacks:
            lamp = stack.top.fixture
            symbol = plot_lamps.symbol_of(sheet, stack,
                                          sheet.at(lamp.x, lamp.y))
            plot_lamps.draw_symbol(painter, sheet, symbol)
            self.symbols.append(symbol)
            self.shapes.add("lamp", symbol.outline, stack)
            if symbol.count is not None:
                self.shapes.add("lamp", symbol.count, stack)
            for tick in symbol.ticks:
                self.shapes.add("tick", plot_lamps.tick_box(
                    tick, 0.2 * sheet.mm), stack)

    def _draw_marks(self, painter, spots: dict) -> None:
        from gui.widgets.fixture_icons import _paint_symbol_icon

        # Spike marks wear the brand accent on the plot too (the plot
        # already prints group colours, so colour is at home here).
        from gui.theme_tokens import THEMES
        mm = self.sheet.mm
        ink = QColor(THEMES["dark"]["accent"])
        size = 1.6 * mm
        for name, spot in spots.items():
            at = self.sheet.at(spot.x, spot.y)
            # The spike-mark symbol (screen 04 asset); primitive X as
            # the fallback if the SVG is missing.
            painter.save()
            painter.translate(at)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(ink))
            if not _paint_symbol_icon(painter, "spike-mark", 4.4 * mm):
                painter.setPen(QPen(ink, 0.3 * mm))
                painter.drawLine(QLineF(-size, -size, size, size))
                painter.drawLine(QLineF(-size, size, size, -size))
            painter.restore()
            self.shapes.add("mark", QRectF(
                at.x() - size, at.y() - size, 2 * size, 2 * size), name)

    # ── Texts ─────────────────────────────────────────────────────────

    def _write(self, painter, box: QRectF, text: str, size: float, ink: str,
               bold: bool = False, turn: Optional[QTransform] = None,
               owner=None) -> None:
        """A text in the middle of its box, which ``turn`` brings to its
        place."""
        painter.save()
        if turn is not None:
            painter.setTransform(turn, True)
        painter.setFont(self.sheet.font(size, bold))
        painter.setPen(self._pen(ink, 0.2))
        painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text)
        painter.restore()
        self.shapes.add("text", box if turn is None
                        else turn.map(QPolygonF(box)), owner)

    def _draw_edges(self, painter, drawn: QRectF) -> None:
        """The numbers along the back and the left side, metres from the
        centre line and from the front edge, the names of the sides, and
        AUDIENCE. They stand at the stage, or outside of what is there."""
        sheet, mm = self.sheet, self.sheet.mm
        stage, solid = self._stage_rect(), ("lamp", "tick", "metal", "element")
        step = nice_label_step(sheet.metre, 8 * mm)

        def free(box):
            return not self.shapes.under(box, solid)

        def steps(start, end):
            return range(math.ceil(start / step - 1e-6),
                         math.floor(end / step + 1e-6) + 1)

        # Depth, 0 at the front edge.
        left = stage.left()
        if not free(QRectF(left - 9 * mm, drawn.top(), 8.8 * mm,
                           drawn.height())):
            left = drawn.left()
        for n in steps((stage.bottom() - drawn.bottom()) / sheet.metre,
                       (stage.bottom() - drawn.top()) / sheet.metre):
            y = stage.bottom() - n * step * sheet.metre
            text = f"{n * step:g}"
            wide = sheet.width_of(text, 2.2, bold=not n) + 0.4 * mm
            painter.setPen(self._pen("meter_labels", 0.2))
            painter.drawLine(QLineF(left - 1.2 * mm, y, left, y))
            self._write(painter, QRectF(
                left - 1.6 * mm - wide, y - 1.4 * mm, wide, 2.8 * mm), text,
                2.2, "meter_labels", bold=not n)
        # Across, to both sides of the centre line.
        top = stage.top()
        if not free(QRectF(drawn.left(), top - 5 * mm, drawn.width(),
                           4.8 * mm)):
            top = drawn.top()
        middle = sheet.middle.x()
        if top < stage.top() - 3 * mm:
            painter.setPen(self._pen("ink", 0.25, Qt.PenStyle.DashDotLine))
            line = QLineF(middle, stage.top() - 3 * mm, middle, top)
            painter.drawLine(line)
            self.shapes.add("centre", plot_lamps.tick_box(line, 0.12 * mm))
        for n in steps((drawn.left() - middle) / sheet.metre,
                       (drawn.right() - middle) / sheet.metre):
            x = middle + n * step * sheet.metre
            text = f"{abs(n) * step:g}" if n else \
                QCoreApplication.translate("StagePlot", "CL")
            wide = sheet.width_of(text, 2.2, bold=not n) + 0.4 * mm
            above = 1.2 * mm if n else 3 * mm
            if n:
                painter.setPen(self._pen("meter_labels", 0.2))
                painter.drawLine(QLineF(x, top - above, x, top))
            self._write(painter, QRectF(
                x - wide / 2, top - above - 3 * mm, wide, 2.8 * mm), text,
                2.2, "meter_labels" if n else "ink", bold=not n)

        # The performer faces the audience: stage right is at the left.
        right = stage.right()
        if not free(QRectF(right + 0.2 * mm, drawn.top(), 6 * mm,
                           drawn.height())):
            right = drawn.right()
        for x, text in (
                (left - 11 * mm, QCoreApplication.translate(
                    "StagePlot", "STAGE RIGHT")),
                (right + 4 * mm, QCoreApplication.translate(
                    "StagePlot", "STAGE LEFT"))):
            wide = sheet.width_of(text, 2.8, bold=True) + 1 * mm
            self._write(painter, QRectF(-wide / 2, -2 * mm, wide, 4 * mm),
                        text, 2.8, "audience", bold=True,
                        turn=QTransform().translate(
                            x, stage.center().y()).rotate(-90))

        # A lamp or an element in front of the stage pushes AUDIENCE aside,
        # a full row of them or a truss down to the next free place, at the
        # worst below everything. Lower down it leaves room for labels above
        # it.
        text = QCoreApplication.translate("StagePlot", "▼  AUDIENCE  ▼")
        wide = sheet.width_of(text, 2.8, bold=True) + 2 * mm
        band = self._audience_marker_rect(stage, mm)
        room = max(0.0, (band.width() - wide) / 2)
        places = [QRectF(band.center().x() + share * room - wide / 2,
                         band.top(), wide, band.height())
                  for share in (0, -0.2, 0.2, -0.4, 0.4, -0.6, 0.6, -0.8, 0.8,
                                -1, 1)]
        lowest = max(0.0, drawn.bottom() + 5.5 * mm - band.top())
        marker = next((p for p in places if free(p)), None)
        if marker is None:
            lower = (places[0].translated(0, down * mm)
                     for down in range(1, int(lowest / mm) + 1))
            marker = next((p for p in lower
                           if free(p.adjusted(0, -7 * mm, 0, 0))),
                          places[0].translated(0, lowest))
        self._write(painter, marker, text, 2.8, "audience", bold=True)

    @staticmethod
    def _audience_marker_rect(stage_rect: QRectF, mm: float) -> QRectF:
        """Rect for the AUDIENCE edge marker. Negative stage-Y is the
        front, drawn at the BOTTOM of the plot (matching the Stage tab),
        so the marker sits below the stage's bottom edge. The numbers across
        are at the top edge, so the bottom band is its own."""
        return QRectF(stage_rect.left(), stage_rect.bottom() + 4.5 * mm,
                      stage_rect.width(), 4 * mm)

    def _draw_element_label(self, painter, element) -> None:
        """Below a riser, an amp ..."""
        mm = self.sheet.mm
        at = self.sheet.at(element.x, element.y)
        wide = self.sheet.width_of(element.label, 2.2) + 0.6 * mm
        self._write(painter, QRectF(
            at.x() - wide / 2,
            at.y() + element.depth * self.sheet.metre / 2 + 0.5 * mm,
            wide, 3 * mm), element.label, 2.2, "gray", owner=element)

    def distances(self, truss) -> str:
        """"D 5.5 m · SR 2 m": how far a truss is from the front edge and
        from the centre line, to the side it is on; on the line only the
        first. It is the middle of the truss, however it is turned, of a
        corner the middle of its joint."""
        x, y = truss.x, truss.y
        if truss.kind == "truss-corner":
            shape = shape_of(truss)
            half = shape.profile / 2
            place = QTransform().rotate(truss.rotation).map(QPointF(
                half - truss.width / 2, half - truss.depth / 2))
            x, y = x + place.x(), y - place.y()
        words = [QCoreApplication.translate("StagePlot", "D {0}").format(
            _metres(y + self._stage_size()[1] / 2))]
        side = side_of(x)
        if side:
            words.append((QCoreApplication.translate("StagePlot", "SR {0}")
                          if side == "SR" else QCoreApplication.translate(
                              "StagePlot", "SL {0}")).format(_metres(abs(x))))
        return " · ".join(words)

    def _draw_truss_text(self, painter, truss) -> None:
        """Label, height and distances of a truss, along it, in the first gap
        between its lamps: above it first, their own labels go below. In two
        lines where one would be longer than the truss. On a corner along the
        outside of an arm, on its open side it would stand nearer to the next
        truss. Of a tower the height is the top, lamps hang at any height
        below."""
        sheet, mm = self.sheet, self.sheet.mm
        w, d = truss.width * sheet.metre, truss.depth * sheet.metre
        text = (QCoreApplication.translate("StagePlot", "Top {0}")
                if is_tower(truss.kind) else QCoreApplication.translate(
                    "StagePlot", "H {0}")).format(_metres(truss.z_height))
        if truss.label:
            text = f"{truss.label} · {text}"
        lines = [f"{text} · {self.distances(truss)}"]
        if truss.kind != "truss-straight" \
                or sheet.width_of(lines[0], 2.2) + mm > w:
            lines = [text, self.distances(truss)]
        text_w = max(sheet.width_of(line, 2.2) for line in lines) + 1 * mm
        text_h = 3 * mm * len(lines)

        def upright(angle):
            """The same line, read from the left (or from below)."""
            return (angle + 90.0) % 180.0 - 90.0
        above = text_h / 2 + 0.3 * mm
        middle = sheet.at(truss.x, truss.y)

        def place(angle, share, length, aside):
            """``aside`` of a line through the middle of the truss."""
            turn = QTransform().translate(
                middle.x(), middle.y()).rotate(angle)
            turn.translate(share * max(0.0, (length - text_w) / 2), aside)
            return turn.rotate(upright(angle) - angle)

        box = QRectF(-text_w / 2, -text_h / 2, text_w, text_h)
        turned = upright(truss.rotation)
        sides = [(turned, w, -d / 2 - above), (turned, w, d / 2 + above)]
        if truss.kind == "truss-corner":
            # The arm that is easier to read first, then above first.
            arms = [(truss.rotation, w, -d / 2 - above),
                    (truss.rotation + 90.0, d, w / 2 + above)]
            sides = sorted(arms, key=lambda arm: round(
                abs(upright(arm[0])), 3)) + sides
        elif truss.kind == "truss-tower":
            # Small: beside it is as good, lamps have their table below.
            aside = w / 2 + text_w / 2 + 0.6 * mm
            sides += [(turned, w + 2 * aside + text_w, 0)]
        turns = [place(angle, share, length, aside)
                 for angle, length, aside in sides
                 for share in (0, -0.25, 0.25, -0.5, 0.5, -0.75, 0.75, -1, 1)
                 if aside or abs(share) == 1]
        # Not on another truss either: it would read as the height of that.
        places = [turn.map(QPolygonF(box)) for turn in turns]
        best, _cost = best_place(self.shapes, places, self.area, but=truss)
        turn = turns[next(n for n, p in enumerate(places) if p is best)]
        high = text_h / len(lines)
        for n, line in enumerate(lines):
            self._write(painter, QRectF(
                box.left(), box.top() + n * high, text_w, high), line, 2.2,
                "subtitle", turn=turn, owner=truss)

    def _layer_index(self) -> dict:
        """Layer name -> short marker ('L1', 'L2', ...), the lowest first.
        A hidden layer keeps its number."""
        return {
            layer.name: f"L{i + 1}"
            for i, layer in enumerate(self.config.layers_by_height())
        }

    def _draw_captions(self, painter, stacks, letters: dict) -> None:
        """What stands at the lamps. The tables of the stacks first: they
        need the most room."""
        sheet, mm = self.sheet, self.sheet.mm
        layers = self._layer_index()
        metal = [(shape.path, shape_of(shape.owner).profile * sheet.metre / 2)
                 for shape in self.shapes.of("metal")]
        self.captions = []
        for symbol in sorted(self.symbols, key=lambda symbol:
                             len(symbol.stack.lamps) == 1):
            caption = plot_lamps.caption_of(
                sheet, self.config, symbol.stack, letters, layers,
                self.height_text)
            at = symbol.turn.map(QPointF(0, 0))
            box = symbol.box()
            # As wide on both sides, so that the text stays centred.
            half = max(at.x() - box.left(), box.right() - at.x())
            anchor = QRectF(at.x() - half, box.top(), 2 * half, box.height())
            places = around(anchor, caption.width, caption.height, 0.5 * mm)
            across = max((half for path, half in metal
                          if path.contains(at)), default=0)
            if across:      # beside the truss it hangs on
                places += around(anchor.united(QRectF(
                    at.x() - across, at.y() - across, 2 * across,
                    2 * across)), caption.width, caption.height, 0.5 * mm)
            near = len(places)
            for gap in (4 * mm, 7.5 * mm):
                places += around(anchor, caption.width, caption.height, gap)
            place, cost = best_place(self.shapes, places, self.area)
            if any(place is far for far in places[near:]):
                self._draw_leader(painter, symbol, place)
            # Else what is below goes through the letters. But never hide a
            # part of another text.
            if cost and not self.shapes.under(place, ("text",)):
                painter.fillRect(place, QColor(STAGE_PLOT["paper"]))
            caption.draw(painter, place)
            self.shapes.add("text", place, symbol.stack)
            self.captions.append((caption, place))

    def _draw_leader(self, painter, symbol, place: QRectF) -> None:
        """A thin line from a text to its lamp, when it is further away."""
        at = symbol.turn.map(QPointF(0, 0))
        end = QPointF(min(max(at.x(), place.left()), place.right()),
                      min(max(at.y(), place.top()), place.bottom()))
        box, line = symbol.outline.boundingRect(), QLineF(at, end)
        share = min(half / abs(way) for half, way in (
            (box.width() / 2, line.dx()), (box.height() / 2, line.dy()))
            if abs(way) > 1e-6)
        line.setP1(line.pointAt(min(1.0, share)))
        painter.setPen(self._pen("subtitle", 0.15))
        painter.drawLine(line)
        self.shapes.add("leader", plot_lamps.tick_box(line), symbol.stack)

    def _draw_mark_names(self, painter, spots: dict) -> None:
        from gui.theme_tokens import THEMES
        sheet, mm = self.sheet, self.sheet.mm
        for shape in self.shapes.of("mark"):
            if not isinstance(shape.owner, str):
                continue        # the middle of a circle
            wide = sheet.width_of(shape.owner, 2.0) + 0.6 * mm
            place, _cost = best_place(self.shapes, around(
                shape.box, wide, 3 * mm, 0.6 * mm), self.area)
            painter.setFont(sheet.font(2.0))
            painter.setPen(QPen(QColor(THEMES["dark"]["accent"]), 0.3 * mm))
            painter.drawText(place, int(Qt.AlignmentFlag.AlignCenter),
                             shape.owner)
            self.shapes.add("text", place, shape.owner)

    # ── Around the drawing ────────────────────────────────────────────

    def _draw_title_block(self, painter, notes: List[str]) -> None:
        sheet, mm = self.sheet, self.sheet.mm
        margin, right = MARGIN_MM * mm, sheet.page.width() - MARGIN_MM * mm
        middle = int(Qt.AlignmentFlag.AlignLeft
                     | Qt.AlignmentFlag.AlignVCenter)
        painter.setPen(self._pen("ink", 0.3))
        painter.setFont(sheet.font(4.5, bold=True))
        painter.drawText(
            QRectF(margin, margin, right - margin, 6 * mm), middle,
            QCoreApplication.translate(
                "StagePlot", "{0} · Stage Plot").format(self.title))
        painter.setFont(sheet.font(2.6))
        painter.setPen(self._pen("subtitle", 0.2))
        shown, total = len(self.fixtures()), len(self.config.fixtures)
        count = QCoreApplication.translate(
            "StagePlot", "{0} fixtures").format(total) if shown == total \
            else QCoreApplication.translate(
                "StagePlot", "{0} of {1} fixtures").format(shown, total)
        wide, deep = self._stage_size()
        subtitle = "    ".join([
            QCoreApplication.translate(
                "StagePlot", "Stage {0} m × {1} m").format(
                    f"{wide:g}", f"{deep:g}"),
            QCoreApplication.translate(
                "StagePlot", "Scale 1:{0}").format(sheet.scale),
            count, datetime.date.today().isoformat()])
        row = QRectF(margin, margin + 6 * mm, right - margin, 5 * mm)
        painter.drawText(row, middle, subtitle)
        if notes:
            # What is missing, in the same row and set off from it.
            row.setLeft(margin + 6 * mm + sheet.width_of(subtitle, 2.6))
            font = sheet.font(2.6, bold=True)
            fits = QFontMetricsF(font)
            text = "    ".join(notes)
            if fits.horizontalAdvance(text) > row.width():
                text = "    ".join([self.not_shown(short=True)] + [
                    n for n in notes if n != self.not_shown()])
            painter.setFont(font)
            painter.setPen(self._pen("ink", 0.2))
            painter.drawText(row, middle, fits.elidedText(
                text.strip(), Qt.TextElideMode.ElideRight, row.width()))
        painter.setPen(self._pen("gray", 0.2))
        line = margin + (TITLE_MM - 1.5) * mm
        painter.drawLine(QLineF(margin, line, right, line))

    def _sections(self, stacks, letters: dict) -> list:
        """What the legend explains: only what is on this page."""
        fixtures = self.fixtures()
        groups = []
        for name, letter in letters.items():
            group = self.config.groups[name]
            count = sum(name in f.groups for f in fixtures)
            if not count and any(name in f.groups
                                 for f in self.config.fixtures):
                continue        # all of it is hidden
            role = f", {group.lighting_role}" if group.lighting_role else ""

            def sign(painter, box, letter=letter, color=group.color):
                high = 3.2 * self.sheet.mm
                plot_lamps.draw_letter(painter, self.sheet, QRectF(
                    box.left(), box.center().y() - high / 2,
                    max(high, self.sheet.width_of(letter, 2.3, True)
                        + 1 * self.sheet.mm), high), letter, color, 2.3)
            groups.append(Row(name, f" ({count}{role})", sign))

        layers, marker = [], self._layer_index()
        for layer in self.config.layers_by_height():
            if layer.visible or self.include_hidden:
                count = sum(f.layer == layer.name for f in fixtures)
                layers.append(Row(
                    f"{marker[layer.name]} = {layer.name}",
                    f" ({_metres(layer.z_height)}, {count})"))
        hidden = [Row(name, f" ({self._amount(*things)})")
                  for name, *things in self._left_out()]
        return [
            Section(QCoreApplication.translate("StagePlot", "Groups"), groups),
            Section(QCoreApplication.translate("StagePlot", "Layers"), layers),
            Section(QCoreApplication.translate("StagePlot", "Not shown"),
                    hidden),
            Section(QCoreApplication.translate("StagePlot", "Signs"),
                    self._signs(stacks), may_end=False)]

    def _signs(self, stacks) -> list:
        lamps = [lamp for stack in stacks for lamp in stack.lamps]
        kinds = {e.kind for e in self.elements() if is_truss(e.kind)}

        def lamp(stands=False, tick=False):
            def draw(painter, box):
                mm = self.sheet.mm
                body = QRectF(box.left() + 0.8 * mm,
                              box.center().y() - 1.1 * mm, 2.2 * mm, 2.2 * mm)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(self._pen("ink", 0.25))
                painter.drawRect(body)
                if stands:
                    out = 0.7 * mm
                    painter.drawRect(body.adjusted(-out, -out, out, out))
                if tick:
                    painter.setPen(self._pen("ink", 0.35))
                    painter.drawLine(QLineF(
                        body.right(), body.center().y(),
                        body.right() + 2.2 * mm, body.center().y()))
            return draw

        def number(painter, box):
            mm = self.sheet.mm
            box = QRectF(box.left() + 0.6 * mm, box.center().y() - 1.25 * mm,
                         2.5 * mm, 2.5 * mm)
            painter.fillRect(box, QColor(STAGE_PLOT["ink"]))
            painter.setPen(QColor(STAGE_PLOT["paper"]))
            painter.setFont(self.sheet.font(2.0, bold=True))
            painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), str(
                min(len(s.lamps) for s in stacks if len(s.lamps) > 1)))

        rows = []
        if any(not lamp.stands and lamp.light is None for lamp in lamps):
            rows.append(Row(QCoreApplication.translate(
                "StagePlot", "Hangs, shines straight down"), sign=lamp()))
        if any(lamp.stands for lamp in lamps):
            rows.append(Row(QCoreApplication.translate(
                "StagePlot", "Stands (double edge), shines up"),
                sign=lamp(stands=True)))
        if any(lamp.light is not None for lamp in lamps):
            rows.append(Row(QCoreApplication.translate(
                "StagePlot", "Line: the light goes to this side"),
                sign=lamp(tick=True)))
        if any(len(stack.lamps) > 1 for stack in stacks):
            rows.append(Row(QCoreApplication.translate(
                "StagePlot", "Lamps in one place, listed from the top"),
                sign=number))
        rows.append(Row(QCoreApplication.translate(
            "StagePlot", "CL = centre line")))
        if kinds or any(self.height_text(lamp.fixture) for lamp in lamps):
            rows.append(Row(QCoreApplication.translate(
                "StagePlot", "H = height above the stage floor")))
        if "truss-tower" in kinds:
            rows.append(Row(QCoreApplication.translate(
                "StagePlot", "Top = height of a tower")))
        if kinds:
            rows.append(Row(QCoreApplication.translate(
                "StagePlot", "D = truss middle to front edge")))
            if any(" · " in self.distances(e) for e in self.elements()
                   if is_truss(e.kind)):
                rows.append(Row(QCoreApplication.translate(
                    "StagePlot", "SR, SL = truss middle to centre line")))
        if "truss-corner" in kinds:
            rows.append(Row(QCoreApplication.translate(
                "StagePlot", "Middle of a corner = its joint")))
        return rows

    def _draw_scale_bar(self, painter, column: QRectF) -> None:
        """At the foot of the legend, whatever stands above it. Half of it is
        filled, so that two lengths can be compared."""
        sheet, mm = self.sheet, self.sheet.mm
        foot = QRectF(column.left(), column.bottom() - FOOT_MM * mm,
                      column.width(), FOOT_MM * mm)
        length = bar_length(sheet.metre, SCALE_BAR_MM * mm)
        painter.setPen(self._pen("ink", 0.2))
        painter.setFont(sheet.font(2.8, bold=True))
        painter.drawText(
            QRectF(foot.left(), foot.top() + 2 * mm, foot.width(), 4.6 * mm),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            QCoreApplication.translate(
                "StagePlot", "Scale 1:{0}").format(sheet.scale))
        # From its first to its last edge it is exactly as long as it says.
        bar = QRectF(foot.left(), foot.top() + 7.5 * mm,
                     length * sheet.metre, 1.4 * mm)
        painter.fillRect(bar, QColor(STAGE_PLOT["ink"]))
        line = 0.25 * mm
        painter.fillRect(QRectF(
            bar.center().x(), bar.top() + line, bar.width() / 2 - line,
            bar.height() - 2 * line), QColor(STAGE_PLOT["paper"]))
        painter.setFont(sheet.font(2.3))
        for share, text in ((0, "0"), (0.5, ""), (1, _metres(length))):
            if text:
                wide = sheet.width_of(text, 2.3) + 0.4 * mm
                x = bar.left() + share * bar.width() - (
                    0 if not share else wide / 2)
                painter.drawText(QRectF(x, bar.bottom() + 0.6 * mm, wide,
                                        3.4 * mm),
                                 int(Qt.AlignmentFlag.AlignCenter), text)
