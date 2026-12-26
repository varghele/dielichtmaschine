# gui/stage_plot.py
"""Stage plot export: the rig plot a touring engineer hands to the venue.

Draws directly from the Configuration onto any QPaintDevice — vector PDF
via QPdfWriter or raster PNG via QImage — independent of the interactive
StageView (no selection chrome, no theme colors, print-friendly white
background).

Contents: title block (config name, date, stage dims, scale, fixture
count, what is not shown), the stage rectangle with grid + meter labels +
AUDIENCE edge marker, every fixture as its chassis symbol in group color
with an orientation tick and a name + universe.address(+layer)(+height)
label, trusses with their height, stage marks (spots), and a legend column
listing groups, stage layers, and a scale bar. Labels avoid each other and
the symbols via a greedy candidate-position search (choose_label_rect).

What the page promises: everything that is counted is on it, however far
from the stage it stands; a height is printed wherever the layer does not
give it; hidden layers are left out and named (or printed on request).

Orientation matches the Stage tab's 2D view: negative stage-Y (the
audience side) is the bottom edge of the plot.
"""

from __future__ import annotations

import datetime
import math
import os
from typing import List, NamedTuple, Optional

from PyQt6.QtCore import (
    QBuffer, QIODevice, QLineF, QMarginsF, QPointF, QRectF, Qt,
)
from PyQt6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QImage, QPageLayout, QPageSize,
    QPainter, QPainterPath, QPdfWriter, QPen, QPolygonF, QTransform,
)

from config.models import atomic_write, primary_group
from utils.fixture_capabilities import chassis_from_legacy_type
from utils.orientation import plan_symbol_angle
from utils.stage_element_catalog import is_tower, is_truss
from utils.truss_shape import shape_of
from gui import truss_drawing
from gui.stage_items import BAR_TYPES
from gui.theme_tokens import STAGE_PLOT
from gui.widgets.fixture_icons import (
    ACCENT_LAMPS,
    ACCENT_PIXELS,
    paint_fixture_icon,
)

# Landscape paper presets: name -> (width_mm, height_mm, QPageSize id).
PAPER_PRESETS = {
    "A4": (297.0, 210.0, QPageSize.PageSizeId.A4),
    "A3": (420.0, 297.0, QPageSize.PageSizeId.A3),
    "A2": (594.0, 420.0, QPageSize.PageSizeId.A2),
}

#: The size of a lamp symbol on paper, whatever the scale. Bars are twice
#: as wide.
SYMBOL_MM = 5.5

#: The lines of a truss, and its narrowest bay.
LINE_MM = 0.3
SMALLEST_BAY_MM = 1.6


def choose_label_rect(anchor: QRectF, label_w: float, label_h: float,
                      occupied: List[QRectF], gap: float = 2.0,
                      metal=(), wide: Optional[QRectF] = None) -> QRectF:
    """Pick a label rectangle near ``anchor`` that avoids ``occupied``.

    Greedy: try below, above, right, left, then the four diagonals; the
    first candidate that intersects nothing wins. If everything
    collides, fall back to "below" — an overlapping label beats a
    missing one on a crowded plot.

    ``metal``: the outlines of trusses, which it avoids too when it can,
    if need be beside ``wide``, the lamp and the metal it hangs on.
    """
    places = _label_places(anchor, label_w, label_h, gap)
    further = _label_places(wide, label_w, label_h, gap) if wide else []
    free = [[rect for rect in rects
             if not any(rect.intersects(o) for o in occupied)]
            for rects in (places, further)]
    if metal:
        for rect in free[0] + free[1]:
            if not _crosses(rect, metal):
                return rect
    return free[0][0] if free[0] else places[0]


def _crosses(rect: QRectF, metal) -> bool:
    return any(path.boundingRect().intersects(rect) and path.intersects(rect)
               for path in metal)


def _label_places(anchor: QRectF, label_w: float, label_h: float,
                  gap: float) -> List[QRectF]:
    cx = anchor.center().x()
    return [
        QRectF(cx - label_w / 2, anchor.bottom() + gap, label_w, label_h),
        QRectF(cx - label_w / 2, anchor.top() - gap - label_h, label_w, label_h),
        QRectF(anchor.right() + gap, anchor.center().y() - label_h / 2, label_w, label_h),
        QRectF(anchor.left() - gap - label_w, anchor.center().y() - label_h / 2, label_w, label_h),
        QRectF(anchor.right() + gap, anchor.bottom() + gap, label_w, label_h),
        QRectF(anchor.left() - gap - label_w, anchor.bottom() + gap, label_w, label_h),
        QRectF(anchor.right() + gap, anchor.top() - gap - label_h, label_w, label_h),
        QRectF(anchor.left() - gap - label_w, anchor.top() - gap - label_h, label_w, label_h),
    ]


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


class _Symbol(NamedTuple):
    """A lamp on the page: centre, angle, the box of the symbol and the
    tick that shows where the light goes."""
    at: QPointF
    angle: float
    box: QRectF
    tick: QLineF

    def tick_box(self, pen: float = 0.0) -> QRectF:
        return QRectF(self.tick.p1(), self.tick.p2()).normalized().adjusted(
            -pen, -pen, pen, pen)

    def label_anchor(self) -> QRectF:
        """What the label stays clear of: the symbol and its own tick. As
        wide on both sides, so that the label stays centred."""
        box = self.box.united(self.tick_box())
        half = max(self.at.x() - box.left(), box.right() - self.at.x())
        return QRectF(self.at.x() - half, box.top(), 2 * half, box.height())


class StagePlotRenderer:
    """Renders a Configuration as a printable stage plot."""

    def __init__(self, config, title: str = "", include_hidden: bool = False):
        self.config = config
        self.include_hidden = include_hidden
        self._occupied: List[QRectF] = []   # texts the lamp labels avoid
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

    def not_shown(self, short: bool = False) -> str:
        """The line that names what the page leaves out, "" for nothing:
        "Not shown: Front Truss (16 lamps)". ``short`` gives the sums."""
        hidden = {}
        for things, column in ((self.config.fixtures, 0),
                               (self.config.stage_elements, 1)):
            for thing in things:
                if not self.is_shown(thing):
                    hidden.setdefault(thing.layer, ([], []))[column].append(
                        thing)

        def amount(lamps, elements):
            # The truss of a layer of lamps goes without saying.
            others = [e for e in elements if not is_truss(e.kind)]
            words = [(len(lamps), "lamp"),
                     (len(others), "element"),
                     (0 if lamps else len(elements) - len(others), "truss")]
            return ", ".join(
                f"{n} {word}{'' if n == 1 else 'es' if word == 'truss' else 's'}"
                for n, word in words if n)

        if not hidden:
            return ""
        if short and len(hidden) > 1:
            lamps, elements = (sum((h[i] for h in hidden.values()), [])
                               for i in (0, 1))
            return (f"Not shown: {len(hidden)} layers "
                    f"({amount(lamps, elements)})")
        return "Not shown: " + ", ".join(
            f"{layer.name} ({amount(*hidden[layer.name])})"
            for layer in self.config.layers_by_height()
            if layer.name in hidden)

    def height_text(self, fixture) -> str:
        """"H 4.5 m", or "" for a lamp at the height the legend gives for
        its layer."""
        z = fixture.get_effective_z(primary_group(self.config, fixture))
        layer = self.config.get_stage_layer(fixture.layer)
        if layer is not None and abs(layer.z_height - z) < 0.005:
            return ""
        return f"H {_metres(z)}"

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

    # ── Layout + drawing ──────────────────────────────────────────────

    def _font(self, mm_size: float, px_per_mm: float, bold: bool = False) -> QFont:
        # Brand family (registered by gui.fonts at app start / the visual
        # test conftest); Qt falls back to a system sans if unregistered.
        font = QFont("Barlow")
        font.setPixelSize(max(4, int(mm_size * px_per_mm)))
        font.setBold(bold)
        return font

    def _paint(self, painter: QPainter, page_w: float, page_h: float,
               px_per_mm: float) -> None:
        mm = px_per_mm
        margin = 8 * mm
        title_h = 13 * mm
        legend_w = 54 * mm

        black = QColor(STAGE_PLOT["ink"])
        gray = QColor(STAGE_PLOT["gray"])
        painter.fillRect(QRectF(0, 0, page_w, page_h),
                         QColor(STAGE_PLOT["paper"]))

        plot_rect = QRectF(
            margin, margin + title_h,
            page_w - 2 * margin - legend_w - 4 * mm,
            page_h - 2 * margin - title_h,
        )
        legend_rect = QRectF(
            plot_rect.right() + 4 * mm, margin + title_h,
            legend_w, page_h - 2 * margin - title_h,
        )

        # Stage-to-paper scale: fit the stage and everything printed
        # around it (plus breathing room for the meter labels) into the
        # plot area.
        stage_w = float(self.config.stage_width or 10.0)
        stage_d = float(self.config.stage_height or 6.0)
        pad = 9 * mm
        box = self.bounds()
        ppm = min(
            (plot_rect.width() - 2 * pad) / box.width(),
            (plot_rect.height() - 2 * pad) / box.height(),
        )
        scale_den = max(1, round(1000.0 / (ppm / mm)))

        origin_x = plot_rect.center().x() - box.center().x() * ppm
        origin_y = plot_rect.center().y() - box.center().y() * ppm
        self._occupied = []
        notes = [self.not_shown()]
        # A mark far out in the house must not shrink the whole rig.
        marks = {name: spot for name, spot in self.config.spots.items()
                 if plot_rect.contains(origin_x + spot.x * ppm,
                                       origin_y - spot.y * ppm)}
        lost = [name for name in self.config.spots if name not in marks]
        if lost:
            notes.append(f"Marks off the page: {', '.join(lost)}")
        self._draw_title_block(painter, page_w, margin, title_h, mm,
                               stage_w, stage_d, scale_den, black, gray,
                               [n for n in notes if n])
        self._draw_stage(painter, origin_x, origin_y, stage_w, stage_d,
                         ppm, mm, black, gray)
        self._draw_stage_elements(painter, origin_x, origin_y, ppm, mm, gray)
        occupied = self._draw_fixtures(painter, origin_x, origin_y, ppm, mm, black)
        self._draw_spots(painter, origin_x, origin_y, ppm, mm, marks, occupied)
        self._draw_legend(painter, legend_rect, mm, ppm, black, gray)

    @staticmethod
    def _element_shape(element, ox, oy, ppm) -> QPolygonF:
        """The outline of a stage element on the page."""
        turn = QTransform().translate(
            ox + element.x * ppm, oy - element.y * ppm).rotate(element.rotation)
        w, d = element.width * ppm, element.depth * ppm
        return turn.map(QPolygonF(QRectF(-w / 2, -d / 2, w, d)))

    def _metal(self, ox, oy, ppm) -> list:
        """The printed trusses with the outline of their metal on the
        page."""
        return [(e, QTransform().translate(
            ox + e.x * ppm, oy - e.y * ppm).rotate(e.rotation).map(
                truss_drawing.outline(e, ppm)))
                for e in self.elements() if is_truss(e.kind)]

    def _draw_stage_elements(self, painter, ox, oy, ppm, mm, gray) -> None:
        """Static stage elements (risers, wedges, truss shapes, ...)
        under the fixtures, drawn like on the plan (gui/truss_drawing.py),
        plus the user label if set and the height of a truss. Hidden
        layers are skipped like those of the fixtures."""
        for element in self.elements():
            x = ox + element.x * ppm
            y = oy - element.y * ppm
            w = element.width * ppm
            d = element.depth * ppm

            painter.save()
            painter.translate(x, y)
            painter.rotate(element.rotation)
            truss_drawing.draw(
                painter, element, ppm, QColor(STAGE_PLOT["truss"]),
                LINE_MM * mm, SMALLEST_BAY_MM * mm,
                QPen(gray, 0.25 * mm, Qt.PenStyle.DashLine))
            painter.restore()

            if is_truss(element.kind):
                self._draw_truss_text(painter, element, x, y, w, d, ox, oy,
                                      ppm, mm)
            elif element.label:
                painter.setPen(QPen(gray, 0.2 * mm))
                painter.setFont(self._font(2.2, mm))
                painter.drawText(
                    QRectF(x - 20 * mm, y + d / 2 + 0.5 * mm, 40 * mm, 4 * mm),
                    Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop,
                    element.label)

    def _draw_truss_text(self, painter, truss, x, y, w, d, ox, oy, ppm,
                         mm) -> None:
        """Label and height of a truss, along it, in the first gap between
        its lamps: above it first, their own labels go below. On a corner
        along the outside of an arm, on its open side it would stand nearer
        to the next truss. Of a tower it is the top, lamps hang at any height
        below."""
        text = f"{'Top' if is_tower(truss.kind) else 'H'} " \
            f"{_metres(truss.z_height)}"
        if truss.label:
            text = f"{truss.label} · {text}"
        font = self._font(2.2, mm)
        text_w = QFontMetricsF(font).horizontalAdvance(text) + 1 * mm
        text_h = 3 * mm

        def upright(angle):
            """The same line, read from the left (or from below)."""
            return (angle + 90.0) % 180.0 - 90.0
        # Not on another truss either: it would read as the height of that.
        taken = [QPolygonF(o) for o in
                 self._lamp_boxes(ox, oy, ppm, mm) + self._occupied]
        taken += [self._element_shape(e, ox, oy, ppm) for e in self.elements()
                  if is_truss(e.kind) and e is not truss]
        above = (text_h + 0.6 * mm) / 2

        def place(angle, share, length, aside):
            """``aside`` of a line through the middle of the truss."""
            turn = QTransform().translate(x, y).rotate(angle)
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
        places = [place(angle, share, length, aside)
                  for angle, length, aside in sides
                  for share in (0, -0.25, 0.25, -0.5, 0.5, -0.75, 0.75, -1, 1)]
        turn = next((p for p in places
                     if not any(p.map(QPolygonF(box)).intersects(o)
                                for o in taken)), places[0])
        painter.save()
        painter.setTransform(turn, True)
        painter.setFont(font)
        painter.setPen(QPen(QColor(STAGE_PLOT["subtitle"]), 0.2 * mm))
        painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text)
        painter.restore()
        steps = max(1, math.ceil(text_w / text_h))
        for i in range(steps):
            part = QRectF(box.left() + i * text_w / steps, box.top(),
                          text_w / steps, text_h)
            self._occupied.append(turn.mapRect(part))

    def _draw_title_block(self, painter, page_w, margin, title_h, mm,
                          stage_w, stage_d, scale_den, black, gray,
                          notes: List[str]) -> None:
        painter.setPen(QPen(black, 0.3 * mm))
        painter.setFont(self._font(4.5, mm, bold=True))
        painter.drawText(
            QRectF(margin, margin, page_w - 2 * margin, 6 * mm),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            f"{self.title} · Stage Plot",
        )
        painter.setFont(self._font(2.6, mm))
        painter.setPen(QPen(QColor(STAGE_PLOT["subtitle"]), 0.2 * mm))
        shown, total = len(self.fixtures()), len(self.config.fixtures)
        count = str(total) if shown == total else f"{shown} of {total}"
        subtitle = (
            f"Stage {stage_w:g} m × {stage_d:g} m    "
            f"Scale ≈ 1:{scale_den}    "
            f"{count} fixtures    "
            f"{datetime.date.today().isoformat()}"
        )
        painter.drawText(
            QRectF(margin, margin + 6 * mm, page_w - 2 * margin, 5 * mm),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            subtitle,
        )
        if notes:
            # What is missing, in the same row and set off from it.
            left = (margin + 6 * mm
                    + QFontMetricsF(painter.font()).horizontalAdvance(subtitle))
            row = QRectF(left, margin + 6 * mm, page_w - margin - left, 5 * mm)
            font = self._font(2.6, mm, bold=True)
            fits = QFontMetricsF(font)
            text = "    ".join(notes)
            if fits.horizontalAdvance(text) > row.width():
                text = "    ".join([self.not_shown(short=True)]
                                   + [n for n in notes
                                      if not n.startswith("Not shown")])
            painter.setFont(font)
            painter.setPen(QPen(black, 0.2 * mm))
            painter.drawText(
                row,
                int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                fits.elidedText(text.strip(), Qt.TextElideMode.ElideRight,
                                row.width()))
        painter.setPen(QPen(gray, 0.2 * mm))
        painter.drawLine(
            int(margin), int(margin + title_h - 1.5 * mm),
            int(page_w - margin), int(margin + title_h - 1.5 * mm),
        )

    def _draw_stage(self, painter, ox, oy, stage_w, stage_d, ppm, mm,
                    black, gray) -> None:
        hw, hd = stage_w / 2 * ppm, stage_d / 2 * ppm
        stage_rect = QRectF(ox - hw, oy - hd, 2 * hw, 2 * hd)

        # Grid first (light), then the outline on top.
        grid_m = float(getattr(self.config, 'grid_size', 0.5) or 0.5)
        painter.setPen(QPen(QColor(STAGE_PLOT["grid"]), 0.15 * mm))
        step = grid_m * ppm
        x = ox
        while x <= stage_rect.right() + 0.5:
            painter.drawLine(int(x), int(stage_rect.top()), int(x), int(stage_rect.bottom()))
            painter.drawLine(int(2 * ox - x), int(stage_rect.top()),
                             int(2 * ox - x), int(stage_rect.bottom()))
            x += step
        y = oy
        while y <= stage_rect.bottom() + 0.5:
            painter.drawLine(int(stage_rect.left()), int(y), int(stage_rect.right()), int(y))
            painter.drawLine(int(stage_rect.left()), int(2 * oy - y),
                             int(stage_rect.right()), int(2 * oy - y))
            y += step

        painter.setPen(QPen(black, 0.4 * mm))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(stage_rect)

        # Meter labels along the top (X) and left (Y) edges, centered on
        # 0 like the Stage tab. The plot is flipped so the audience sits
        # at the bottom, so the X numbers live along the TOP edge and the
        # AUDIENCE marker owns the bottom band.
        painter.setFont(self._font(2.2, mm))
        painter.setPen(QPen(QColor(STAGE_PLOT["meter_labels"]), 0.2 * mm))
        label_step = nice_label_step(ppm, 8 * mm)

        m = 0.0
        while m <= stage_w / 2 + 0.01:
            for sign in ((1,) if m == 0 else (1, -1)):
                x = ox + sign * m * ppm
                painter.drawText(
                    QRectF(x - 5 * mm, stage_rect.top() - 4 * mm, 10 * mm, 3.5 * mm),
                    int(Qt.AlignmentFlag.AlignCenter),
                    f"{sign * m:g}",
                )
            m += label_step
        m = 0.0
        while m <= stage_d / 2 + 0.01:
            for sign in ((1,) if m == 0 else (1, -1)):
                y = oy - sign * m * ppm
                painter.drawText(
                    QRectF(stage_rect.left() - 8.5 * mm, y - 1.75 * mm, 8 * mm, 3.5 * mm),
                    int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                    f"{sign * m:g}",
                )
            m += label_step

        # Audience edge marker. Negative stage-Y is the front, which the
        # Stage tab (and therefore this plot) draws at the bottom. The X
        # meter labels now sit along the TOP edge, so this marker owns the
        # bottom band on its own.
        painter.setFont(self._font(2.8, mm, bold=True))
        painter.setPen(QPen(QColor(STAGE_PLOT["audience"]), 0.2 * mm))
        # A lamp or an element in front of the stage pushes it aside, a full
        # row of them or a truss down to the next free place, at the worst
        # below everything. Lower down it leaves room for labels above it.
        text = "▼  AUDIENCE  ▼"
        width = QFontMetricsF(painter.font()).horizontalAdvance(text) + 2 * mm
        band = self._audience_marker_rect(stage_rect, mm)
        room = max(0.0, (band.width() - width) / 2)
        places = [QRectF(band.center().x() + share * room - width / 2,
                         band.top(), width, band.height())
                  for share in (0, -0.2, 0.2, -0.4, 0.4, -0.6, 0.6, -0.8, 0.8,
                                -1, 1)]
        middle = places[0]
        front = oy + self.bounds().bottom() * ppm
        lowest = max(0.0, front + 9.5 * mm - band.top())
        taken = [QPolygonF(o) for o in self._lamp_boxes(ox, oy, ppm, mm)]
        taken += [self._element_shape(e, ox, oy, ppm) for e in self.elements()]

        def free(place, above=0.0):
            box = QPolygonF(place.adjusted(0, -above, 0, 0))
            return not any(box.intersects(o) for o in taken)

        marker = next((p for p in places if free(p)), None)
        if marker is None:
            lower = (middle.translated(0, step * mm)
                     for step in range(1, int(lowest / mm) + 1))
            marker = next((p for p in lower if free(p, above=7 * mm)),
                          middle.translated(0, lowest))
        painter.drawText(marker, int(Qt.AlignmentFlag.AlignCenter), text)
        self._occupied.append(marker)

    @staticmethod
    def _audience_marker_rect(stage_rect: QRectF, mm: float) -> QRectF:
        """Rect for the AUDIENCE edge marker. Negative stage-Y is the
        front, drawn at the BOTTOM of the plot (matching the Stage tab),
        so the marker sits below the stage's bottom edge. The X meter
        labels moved to the top edge, so the bottom band is its own."""
        return QRectF(stage_rect.left(), stage_rect.bottom() + 4.5 * mm,
                      stage_rect.width(), 4 * mm)

    def _layer_index(self) -> dict:
        """Layer name -> short marker ('L1', 'L2', ...), the lowest first.
        A hidden layer keeps its number."""
        return {
            layer.name: f"L{i + 1}"
            for i, layer in enumerate(self.config.layers_by_height())
        }

    def _place_symbol(self, fixture, ox, oy, ppm, mm) -> _Symbol:
        """Where the symbol and its tick are on the page. A symbol has a
        size on paper, not on the stage."""
        is_bar = fixture.type in BAR_TYPES
        size = SYMBOL_MM * mm
        half = size * (1.0 if is_bar else 0.5)
        at = QPointF(ox + fixture.x * ppm, oy - fixture.y * ppm)
        angle = plan_symbol_angle(*fixture.get_effective_orientation(
            primary_group(self.config, fixture))[1:], bar=is_bar)
        # Orientation tick: short line out of the symbol to where the light
        # goes, the right of the symbol, of a bar its top.
        start, way = ((QPointF(0, -size / 4), QPointF(0, -1.8 * mm)) if is_bar
                      else (QPointF(half, 0), QPointF(1.8 * mm, 0)))
        turn = QTransform().translate(at.x(), at.y()).rotate(angle)
        return _Symbol(
            at, angle, QRectF(at.x() - half, at.y() - half, 2 * half, 2 * half),
            QLineF(turn.map(start), turn.map(start + way)))

    def _lamp_boxes(self, ox, oy, ppm, mm) -> List[QRectF]:
        """The page the symbols of all printed lamps take, with ticks."""
        boxes = []
        for fixture in self.fixtures():
            symbol = self._place_symbol(fixture, ox, oy, ppm, mm)
            boxes += [symbol.box, symbol.tick_box(0.3 * mm)]
        return boxes

    def _draw_fixtures(self, painter, ox, oy, ppm, mm, black) -> List[QRectF]:
        """Draw symbols first, then labels (so no symbol paints over a
        label). Returns the occupied rects for the spot pass to respect."""
        layer_marker = self._layer_index()
        symbol_size = SYMBOL_MM * mm
        occupied = self._occupied + self._lamp_boxes(ox, oy, ppm, mm)
        trusses = self._metal(ox, oy, ppm)
        metal = [path for _, path in trusses]
        label_jobs = []

        for fixture in self.fixtures():
            group = primary_group(self.config, fixture)
            group_color = QColor(group.color) if group else QColor(160, 160, 160)
            symbol = self._place_symbol(fixture, ox, oy, ppm, mm)

            painter.save()
            painter.translate(symbol.at)
            painter.rotate(symbol.angle)
            painter.setPen(QPen(black, 0.25 * mm))
            painter.setBrush(group_color)
            chassis = chassis_from_legacy_type(fixture.type)
            accent = (ACCENT_PIXELS if fixture.type == "PIXELBAR"
                      else ACCENT_LAMPS if fixture.type == "SUNSTRIP" else None)
            # Mapped types draw their North Star stage-plot symbol in the
            # group color; unknown types keep the legacy primitives (accent
            # only applies there).
            paint_fixture_icon(painter, chassis, symbol_size, accent=accent,
                               fixture_type=fixture.type)
            painter.restore()
            painter.setPen(QPen(black, 0.25 * mm))
            painter.drawLine(symbol.tick)

            # The number that is on the lamp itself, if it has one.
            line1 = str(fixture.number or fixture.name)
            line2 = f"U{fixture.universe}.{fixture.address}"
            if fixture.layer and fixture.layer in layer_marker:
                line2 += f"  {layer_marker[fixture.layer]}"
            height = self.height_text(fixture)
            if height:
                line2 += f"  {height}"
            anchor, wide = symbol.label_anchor(), None
            across = max((shape_of(truss).profile * ppm / 2 for truss, path
                          in trusses if path.contains(symbol.at)), default=0)
            if across:
                wide = anchor.united(QRectF(
                    symbol.at.x() - across, symbol.at.y() - across,
                    2 * across, 2 * across))
            label_jobs.append((anchor, wide, line1, line2))

        painter.setPen(QPen(black, 0.2 * mm))
        name_font = self._font(2.2, mm, bold=True)
        addr_font = self._font(2.0, mm)
        name_metrics = QFontMetricsF(name_font)
        addr_metrics = QFontMetricsF(addr_font)

        def write(font, box, text, on_metal):
            painter.setFont(font)
            if on_metal:        # else its lines go through the letters
                fits = QFontMetricsF(font)
                letters = QPainterPath()
                letters.addText(
                    QPointF(box.center().x() - fits.horizontalAdvance(text) / 2,
                            box.center().y() + (
                                fits.ascent() - fits.descent()) / 2),
                    font, text)
                painter.strokePath(letters, QPen(
                    QColor(STAGE_PLOT["paper"]), 0.9 * mm,
                    Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                    Qt.PenJoinStyle.RoundJoin))
            painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text)

        for anchor, wide, line1, line2 in label_jobs:
            label_w = max(name_metrics.horizontalAdvance(line1),
                          addr_metrics.horizontalAdvance(line2)) + 1 * mm
            label_h = 2 * 1.25 * name_font.pixelSize()
            rect = choose_label_rect(anchor, label_w, label_h, occupied,
                                     gap=0.8 * mm, metal=metal, wide=wide)
            occupied.append(rect)
            on_metal = _crosses(rect, metal)
            upper = QRectF(rect.x(), rect.y(), rect.width(), rect.height() / 2)
            write(name_font, upper, line1, on_metal)
            write(addr_font, upper.translated(0, upper.height()), line2,
                  on_metal)
        return occupied

    def _draw_spots(self, painter, ox, oy, ppm, mm, spots: dict,
                    occupied: List[QRectF]) -> None:
        from gui.widgets.fixture_icons import _paint_symbol_icon

        # Spike marks wear the brand accent on the plot too (the plot
        # already prints group colours, so colour is at home here).
        from gui.theme_tokens import THEMES
        ink = QColor(THEMES["dark"]["accent"])
        painter.setPen(QPen(ink, 0.3 * mm))
        painter.setFont(self._font(2.0, mm))
        size = 1.6 * mm
        box = 4.4 * mm  # spike-mark symbol box (bigger than the old X)
        for name, spot in spots.items():
            x = ox + spot.x * ppm
            y = oy - spot.y * ppm
            # The spike-mark symbol (screen 04 asset); primitive X as
            # the fallback if the SVG is missing.
            painter.save()
            painter.translate(x, y)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(ink))
            drew = _paint_symbol_icon(painter, "spike-mark", box)
            painter.restore()
            if not drew:
                painter.setPen(QPen(ink, 0.3 * mm))
                painter.drawLine(int(x - size), int(y - size),
                                 int(x + size), int(y + size))
                painter.drawLine(int(x - size), int(y + size),
                                 int(x + size), int(y - size))
            painter.setPen(QPen(ink, 0.3 * mm))
            anchor = QRectF(x - size, y - size, 2 * size, 2 * size)
            rect = choose_label_rect(anchor, len(name) * 1.4 * mm, 3 * mm,
                                     occupied, gap=0.6 * mm)
            occupied.append(rect)
            painter.drawText(rect, int(Qt.AlignmentFlag.AlignCenter), name)

    def _draw_legend(self, painter, rect: QRectF, mm, ppm, black, gray) -> None:
        x = rect.x()
        y = rect.y()
        row_h = 4.6 * mm
        swatch = 3.2 * mm

        def heading(text):
            nonlocal y
            painter.setFont(self._font(2.8, mm, bold=True))
            painter.setPen(QPen(black, 0.2 * mm))
            painter.drawText(QRectF(x, y, rect.width(), row_h),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                             text)
            y += row_h

        def row(text, color=None):
            nonlocal y
            text_x = x
            if color is not None:
                painter.setPen(QPen(black, 0.15 * mm))
                painter.setBrush(QColor(color))
                painter.drawRect(QRectF(x, y + (row_h - swatch) / 2, swatch, swatch))
                text_x = x + swatch + 1.5 * mm
            painter.setFont(self._font(2.3, mm))
            painter.setPen(QPen(QColor(STAGE_PLOT["legend_text"]), 0.15 * mm))
            painter.drawText(QRectF(text_x, y, rect.right() - text_x, row_h),
                             int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                             text)
            y += row_h

        fixtures = self.fixtures()
        groups = []
        for name, group in self.config.groups.items():
            count = sum(1 for f in fixtures if name in f.groups)
            if count or not any(name in f.groups
                                for f in self.config.fixtures):
                groups.append((name, group, count))
        if groups:
            heading("Groups")
            for name, group, count in groups:
                role = f", {group.lighting_role}" if group.lighting_role else ""
                row(f"{name} ({count}{role})", color=group.color)
            y += 2 * mm

        layers = [layer for layer in self.config.layers_by_height()
                  if layer.visible or self.include_hidden]
        if layers:
            heading("Layers")
            marker = self._layer_index()
            for layer in layers:
                count = sum(1 for f in fixtures if f.layer == layer.name)
                row(f"{marker[layer.name]} = {layer.name} "
                    f"({_metres(layer.z_height)}, {count})")
            y += 2 * mm

        if (any(self.height_text(f) for f in fixtures)
                or any(is_truss(e.kind) for e in self.elements())):
            row("H = height above the stage floor")
            if any(is_tower(e.kind) for e in self.elements()):
                row("Top = height of a tower")
            y += 2 * mm

        # Scale bar: as many whole meters as fit in ~35 mm.
        bar_meters = max(1, int((35 * mm) / ppm))
        bar_px = bar_meters * ppm
        heading("Scale")
        painter.setPen(QPen(black, 0.4 * mm))
        painter.drawLine(int(x), int(y + 2 * mm), int(x + bar_px), int(y + 2 * mm))
        for tick_x in (x, x + bar_px):
            painter.drawLine(int(tick_x), int(y + 1 * mm), int(tick_x), int(y + 3 * mm))
        painter.setFont(self._font(2.3, mm))
        painter.drawText(QRectF(x, y + 3.2 * mm, bar_px, 4 * mm),
                         int(Qt.AlignmentFlag.AlignCenter), f"{bar_meters} m")
