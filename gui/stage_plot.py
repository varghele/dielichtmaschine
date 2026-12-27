# gui/stage_plot.py
"""Stage plot export: the rig plot a touring engineer hands to the venue.

Draws directly from the Configuration onto any QPaintDevice (vector PDF
via QPdfWriter or raster PNG via QImage), independent of the interactive
StageView (no selection chrome, no theme colors, print-friendly white
background).

What the page promises: everything that is counted is on it, however far
from the stage it stands; it has a usual scale and is true to it; a height is
printed wherever the layer does not give it; hidden layers are left out and
named (or printed on request). Two things are left to the user of the page: a
desk far in the house stands at the edge with its distance (``_far``), and
marks for aiming are only on it when they are asked for.

The audience is at the bottom, as on the Stage tab (negative stage-Y). The
sides are named as the performer sees them, and depth counts from the front
edge: on the plot only (decided by the user on 2026-12-27, number 9 in
docs/stage-setup-plan.md).

First everything with a fixed place is drawn (the stage, elements, lamps),
then the texts look for theirs (gui/plot_texts.py). Each of them is in
``shapes`` with its outline (gui/plot_sheet.py). The lamps are in
gui/plot_lamps.py, the legend in gui/plot_legend.py, the title block in
gui/plot_title.py, what stands far in the house in gui/plot_far.py. What found
no place is said last, in the title. A PDF goes on with the patch pages
(gui/plot_patch.py).
"""

from __future__ import annotations

import datetime
import math
import os
from typing import NamedTuple, Optional

from PyQt6.QtCore import (
    QBuffer, QCoreApplication, QIODevice, QLineF, QMarginsF, QPointF, QRectF,
    Qt,
)
from PyQt6.QtGui import (
    QBrush, QColor, QImage, QPageLayout, QPageSize, QPainter, QPainterPath,
    QPdfWriter, QPen, QPolygonF, QTransform,
)

from config.models import atomic_write, primary_group
from utils.stage_element_catalog import is_tower, is_truss
from utils.truss_shape import shape_of
from gui import plot_lamps, truss_drawing
from gui.plot_far import SIDE, Strip, metres as _metres
from gui.plot_legend import TEXT, WIDTH_MM, Legend, Row, Section
from gui.plot_patch import PatchPages, lamp_details
from gui.plot_sheet import (
    SOFT, Shapes, Sheet, bar_length, largest_scale, side_of,
)
from gui.plot_texts import REACH_MM, TABLE_REACH_MM, Label, Places
from gui.plot_title import ALL_NOTE_ROWS, NOTE_ROWS, TitleBlock
from gui.theme_tokens import STAGE_PLOT
from utils.patch_list import lamp_types, tidy

# Paper presets, lying: name -> (width_mm, height_mm, QPageSize id).
PAPER_PRESETS = {
    "A4": (297.0, 210.0, QPageSize.PageSizeId.A4),
    "A3": (420.0, 297.0, QPageSize.PageSizeId.A3),
    "A2": (594.0, 420.0, QPageSize.PageSizeId.A2),
}

#: A page is laid out for this many dots per inch, whatever the picture has:
#: so PDF and PNG of a rig say the same.
DPI = 300
#: The lines of a truss, those in the picture of any other element, and the
#: narrowest bay of a truss.
LINE_MM, THIN_MM = 0.3, 0.2
SMALLEST_BAY_MM = 1.6

#: The edge of the page. What has to do with texts is in tm (``Sheet``): it
#: grows with the paper.
MARGIN_MM = 8.0
#: The room below the drawing for AUDIENCE. Of that the least above the strip
#: with what is far away, and what is better: a lamp at the front edge has its
#: text there.
BELOW_MM, ABOVE_FAR_MM, BETTER_MM = 10.0, 2.4, 6.0
#: The foot of the legend, where the scale bar always is.
FOOT_MM, SCALE_BAR_MM = 15.0, 42.0
#: So near to the front edge a thing always stays at its place.
NEAR_M = 2.0
#: What the lamp key of a picture may cost: 1:80 for 1:75, not more.
KEY_COST = 1.1
#: The sizes of the texts that do not stand at a lamp.
EDGE_NUMBER, THING = 2.4, 2.3
#: From the stage to the numbers of the depth, and to the names of the sides.
NUMBER_GAP_MM, SIDE_GAP_MM = 1.6, 1.5


def nice_label_step(ppm: float, min_px: float) -> float:
    """Smallest step from {1, 2, 5, 10, ...} meters whose spacing on
    paper is at least ``min_px``."""
    step = 1.0
    while step * ppm < min_px:
        step *= 2 if str(step)[0] in "15" else 2.5
    return step


class Layout(NamedTuple):
    """How the page is divided. ``area`` is that of the drawing with what
    stands at its lower edge (``far``), ``middle`` that of the stage,
    ``key_on`` the page with the lamp key (0 for none), ``key_note`` where it
    is when the legend has no line for that."""
    legend: Legend
    place: QRectF
    area: QRectF
    scale: int
    far: list
    middle: QPointF
    key_on: int = 1
    key_note: str = ""

    @property
    def grade(self) -> tuple:
        """The less the better."""
        return self.legend.cut, self.scale


class StagePlotRenderer:
    """Renders a Configuration as a printable stage plot."""

    def __init__(self, config, title: str = "", include_hidden: bool = False,
                 show_marks: bool = False, patch_list: bool = True,
                 portrait: bool = False):
        """``patch_list``: a PDF has the patch pages behind the plot. Without
        them it still has a second page when the lamp key or the notes find no
        room on the first. A PNG is one picture and never has more.
        ``portrait``: the paper stands."""
        self.config = config
        self.include_hidden = include_hidden
        self.show_marks, self.portrait = show_marks, portrait
        self.patch_list = patch_list
        self.pages = 1          # of the file drawn last
        self.key_on = 1         # the page with the lamp key, 0 for none
        self.key_note = ""      # where it is, when the legend has no room
        self.codes = plot_lamps.TypeCodes([])   # of the lamp types
        #: The elements at the lower edge, not at their place, the nearest
        #: first, and how they stand there.
        self.far: list = []
        self.strip: Optional[Strip] = None
        self.sheet: Optional[Sheet] = None      # of the page drawn last
        self.shapes: Optional[Shapes] = None    # and all that is on it
        self.area = QRectF()    # of the page, without title and legend
        self.symbols: list = []
        self.hidden: list = []
        self.captions: list = []    # [plot_texts.Placed] of the lamps
        self.leaders: list = []     # and all texts with a line
        #: Lamps without a text and with less than all of it, and [(element
        #: or mark, what is not said of it)]: there was no room.
        self.unlabelled = self.incomplete = 0
        self.left_out: list = []
        if not title:
            loaded_from = getattr(config, '_loaded_from', None)
            title = (os.path.splitext(os.path.basename(loaded_from))[0]
                     if loaded_from else "Stage Plot")
        self.title = title

    @property
    def unnamed(self) -> int:
        """How many elements and marks have no name on the page."""
        return len(self.left_out)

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
    def amount(lamps, elements) -> str:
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

    def not_shown(self, short: bool = False,
                  shorten=lambda name: name) -> str:
        """The line that names what the page leaves out, "" for nothing:
        "Not shown: Front Truss (16 lamps)". ``short`` gives the sums,
        ``shorten`` is for the names."""
        hidden = self._left_out()
        if not hidden:
            return ""
        if short and len(hidden) > 1:
            lamps, elements = (sum((layer[i] for layer in hidden), [])
                               for i in (1, 2))
            what = QCoreApplication.translate(
                "StagePlot", "{0} layers ({1})").format(
                    len(hidden), self.amount(lamps, elements))
        else:
            what = ", ".join(f"{shorten(name)} ({self.amount(*things)})"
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
        page_id = PAPER_PRESETS[paper][2]
        w_mm, h_mm = self.size_mm(paper)
        patch = PatchPages(self, DPI / 25.4)
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        writer = QPdfWriter(buffer)
        writer.setTitle(tidy(self.config.plot_title.show) or self.title)
        writer.setResolution(DPI)

        def turn_to(page_id):
            writer.setPageLayout(QPageLayout(
                QPageSize(page_id), QPageLayout.Orientation.Portrait
                if self.portrait else QPageLayout.Orientation.Landscape,
                QMarginsF(0, 0, 0, 0)))

        turn_to(page_id)
        px_per_mm = DPI / 25.4
        painter = self._begin(writer)
        try:
            self._paint(painter, w_mm * px_per_mm, h_mm * px_per_mm,
                        px_per_mm, patch)
            for n in range(patch.count):
                turn_to(PatchPages.PAPER)
                if not writer.newPage():
                    raise OSError("The page could not be drawn.")
                patch.draw(painter, n)
        finally:
            painter.end()
        self._save(path, buffer)

    def size_mm(self, paper: str) -> tuple:
        """Width and height of the page."""
        size = PAPER_PRESETS[paper][:2]
        return size[::-1] if self.portrait else size

    def render_png(self, path: str, paper: str = "A4", dpi: int = 300) -> None:
        w_mm, h_mm = self.size_mm(paper)
        px_per_mm = DPI / 25.4
        image = QImage(int(w_mm * px_per_mm), int(h_mm * px_per_mm),
                       QImage.Format.Format_ARGB32)
        image.fill(QColor(STAGE_PLOT["paper"]))
        painter = self._begin(image)
        try:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._paint(painter, w_mm * px_per_mm, h_mm * px_per_mm,
                        px_per_mm)
        finally:
            painter.end()
        if dpi != DPI:
            # The finished picture, not the painter: Qt smears bold letters
            # on a scaled one.
            image = image.scaled(
                round(w_mm * dpi / 25.4), round(h_mm * dpi / 25.4),
                transformMode=Qt.TransformationMode.SmoothTransformation)
        # Programs that print it need to know how large it is.
        image.setDotsPerMeterX(round(dpi / 0.0254))
        image.setDotsPerMeterY(round(dpi / 0.0254))
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buffer, "PNG"):
            raise OSError("The picture could not be made.")
        self._save(path, buffer)

    @staticmethod
    def _begin(device) -> QPainter:
        painter = QPainter()
        # Qt reports a device it cannot paint on only here.
        if not painter.begin(device):
            raise OSError("The page could not be drawn.")
        return painter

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
               px_per_mm: float, patch: Optional[PatchPages] = None) -> None:
        """The plot. ``patch`` are the pages that follow: they are laid out
        here, because the plot says how many they are, and they what it had
        no room for."""
        mm = px_per_mm
        sheet = self.sheet = Sheet(page_w, page_h, mm)
        self.shapes = Shapes(12 * mm)
        self.unlabelled = self.incomplete = 0
        self.left_out = []
        painter.fillRect(sheet.page, QColor(STAGE_PLOT["paper"]))
        stacks = plot_lamps.stacks(self.config, self.fixtures())
        letters = plot_lamps.group_letters(self.config)
        self.codes = plot_lamps.TypeCodes(lamp_types(
            self.config, self.fixtures()))
        # Whether the page has these is only known at the end.
        maybe = [Row(QCoreApplication.translate(
            "StagePlot", "Thin line: from a text to its place"),
            sign=self._sign_leader), Row(QCoreApplication.translate(
                "StagePlot", "Dashed: lamp under another one"),
                sign=self._sign_hidden)]
        if self.show_marks and self.config.spots:
            maybe.append(Row(QCoreApplication.translate(
                "StagePlot", "Mark for aiming, not a lamp"),
                sign=self._sign_mark))
        sections = self._sections(stacks, letters)
        sections[-1].rows.extend(maybe)
        margin = MARGIN_MM * mm
        title, layout = self._lay_out(sheet.page.adjusted(
            margin, margin, -margin, -margin), stacks, sections, patch)
        legend, place = layout.legend, layout.place

        # A mark far out in the house must not shrink the whole rig.
        marks = {name: spot for name, spot in self.config.spots.items()
                 if self.area.contains(sheet.at(spot.x, spot.y))} \
            if self.show_marks else {}
        self._draw_stage(painter)
        self._draw_stage_elements(painter)
        self._draw_far(painter)
        self._draw_lamps(painter, stacks)
        self._draw_marks(painter, marks)
        self._draw_codes(painter)
        # From here on only texts.
        drawn = self._drawn(stacks)
        self._draw_numbers(painter, drawn)
        self._draw_edges(painter, drawn)
        self._draw_texts(painter, letters)
        for row, there in zip(maybe, (self.leaders, any(self.hidden), marks)):
            if not there:
                legend.leave_out(row)
        named = [e for e in self.elements() if is_truss(e.kind)
                 and not any(e is thing for thing, _text in self.left_out)]
        for row, needs in self._of_trusses:
            if not any(map(needs, named)):
                legend.leave_out(row)
        legend.draw(painter, place)
        self._draw_scale_bar(painter, legend.bar.translated(place.topLeft()))
        if patch:
            patch.lay_out(with_key=self.key_on > 1,
                          with_patch=self.patch_list and bool(stacks),
                          with_notes=title.notes_cut)
        self.pages = 1 + (patch.count if patch else 0)
        facts, missing = title.draw(
            painter, margin, margin,
            f"1 / {self.pages}" if self.pages > 1 else "")
        self._draw_facts(painter, facts, missing, title.dated, [
            name for name in self.config.spots if name not in marks]
            if self.show_marks else [])

    def _lay_out(self, page: QRectF, stacks, sections: list, patch) -> tuple:
        """(title block, Layout). Sets the scale, the place of the stage, the
        area of the drawing and what stands at its lower edge.

        The notes are rows of the title, over the whole width. When the
        drawing gets larger by it, they are a list in the legend."""
        info = self.config.plot_title

        def title(rows):
            return TitleBlock(
                self.sheet, info, self.title,
                QCoreApplication.translate("StagePlot", "{0} · Stage Plot"),
                page.width(), rows, more_later=bool(patch),
                numbered=bool(patch))

        def with_key(block, lists):
            return block, self._with_key(page.adjusted(
                0, block.height, 0, 0), stacks, lists, patch)

        found = with_key(title(NOTE_ROWS if patch else ALL_NOTE_ROWS),
                         sections)
        if info.notes.strip():
            notes, _all = self.sheet.wrapped(
                info.notes, TEXT, False, (WIDTH_MM - 1) * self.sheet.tm, 1000)
            other = with_key(title(0), [*sections[:-1], Section(
                QCoreApplication.translate("StagePlot", "Notes"),
                [Row(line) for line in notes if line], may_end=False),
                sections[-1]])
            one, two = found[1], other[1]
            # Of a picture with its lamp key and one without the first may be
            # a hair smaller, as in ``_with_key``.
            if (two.legend.cut, two.scale * (
                    1.0 if two.key_on else KEY_COST)) < (
                    one.legend.cut, one.scale * (
                        1.0 if one.key_on else KEY_COST)):
                found = other
        layout = found[1]
        self.key_on, self.key_note = layout.key_on, layout.key_note
        self.sheet.set_scale(layout.scale)
        self.sheet.middle, self.far = layout.middle, layout.far
        self.strip = self._strip(self.far, layout.middle.x(), layout.area)
        self.area = layout.area.adjusted(0, 0, 0, -self.strip.height)
        return found

    def _with_key(self, whole: QRectF, stacks, sections: list, patch
                  ) -> Layout:
        """The lamp key is on the plot when neither the scale nor another list
        suffers from it. Else it goes to page 2 and the plot says so: in the
        legend, or in the title when even that line would cost something. A
        picture has no page 2: there the key may cost a hair of the scale
        (``KEY_COST``), then it is one line for a type, without the mode, and
        at last the plot says that there is no room."""
        key, *others = sections

        def layout(rows):
            return self._best_layout(whole, stacks, [
                key._replace(rows=rows), *others])

        without = layout([])
        if not key.rows:
            return without
        most = without.scale * (1.0 if patch else KEY_COST)
        for rows in (key.rows,) if patch else (
                key.rows, [self._short(row) for row in key.rows]):
            found = layout(rows)
            if not found.legend.cut and found.scale <= most:
                return found
        there = 2 if patch else 0
        found = layout([Row(QCoreApplication.translate(
            "StagePlot", "See page {0}").format(2) if patch
            else QCoreApplication.translate(
                "StagePlot", "No room, they are in the PDF"))])
        if found.grade <= without.grade:
            return found._replace(key_on=there)
        return without._replace(
            key_on=there, key_note=QCoreApplication.translate(
                "StagePlot", "Lamp types: page {0}").format(2) if patch
            else QCoreApplication.translate(
                "StagePlot", "Lamp types: in the PDF"))

    @staticmethod
    def _short(row: Row) -> Row:
        """A lamp type in one line: "Hero Spot 60 · 14 ch (6)"."""
        _mode, details = row.below
        return row._replace(rest=" · " + details.split(" · ")[1] + row.rest,
                            below=())

    def _best_layout(self, whole: QRectF, stacks, sections: list) -> Layout:
        """The one with the largest scale. The legend stands beside the drawing, on an upright
        page also below it."""
        sheet, mm, tm = self.sheet, self.sheet.mm, self.sheet.tm
        # Around the drawing: the numbers and the names of the sides.
        side = sheet.line_of(SIDE, bold=True)
        left = NUMBER_GAP_MM * tm + sheet.width_of("-88", EDGE_NUMBER) \
            + 0.4 * tm + SIDE_GAP_MM * tm + side
        top = 3.3 * tm + sheet.line_of(EDGE_NUMBER, bold=True)
        right, bottom = SIDE_GAP_MM * tm + side, BELOW_MM * tm
        best = None
        for below in (True, False) if self.portrait else (False,):
            # The drawing keeps at least half of the page.
            legend = Legend(
                sheet, sections, whole.height() * (0.5 if below else 1.0),
                whole.width() if below else 0.5 * sheet.page.width(),
                FOOT_MM * tm, below)
            if below:
                place = QRectF(whole.left(), whole.bottom() - legend.height,
                               legend.width, legend.height)
                area = QRectF(whole.topLeft(), QPointF(
                    whole.right(), place.top() - 4 * mm))
            else:
                place = QRectF(whole.right() - legend.width, whole.top(),
                               legend.width, whole.height())
                area = QRectF(whole.topLeft(), QPointF(
                    place.left() - 4 * mm, whole.bottom()))
            found = Layout(legend, place, area, *self._largest(
                stacks, area, area.adjusted(left, top, -right, -bottom)))
            if best is None or found.grade < best.grade:
                best = found
        return best

    def _largest(self, stacks, area: QRectF, room: QRectF) -> tuple:
        """(scale, what stands at the lower edge instead of at its place,
        middle of the stage). An element far in front of the stage goes there
        when the scale is larger then, as few of them as it takes, the
        farthest first."""
        sheet, best = self.sheet, None
        away = self._in_the_house(stacks)

        for near in range(len(away), -1, -1):
            self.far = away[near:]

            def drawn_at(scale):
                """(the box, the middle of the stage across, what the edge
                needs beyond the room for AUDIENCE)."""
                sheet.set_scale(scale)
                sheet.middle = QPointF()
                box = self._drawn(stacks)
                x = room.center().x() - box.center().x()
                strip = self._strip(self.far, x, area).height
                return box, x, max(0.0, strip - (
                    BELOW_MM - ABOVE_FAR_MM) * sheet.tm)

            def size_at(scale):
                box, _x, far = drawn_at(scale)
                return box.width(), box.height() + far

            scale = largest_scale(size_at, (room.width(), room.height()))
            if best is None or scale < best[0]:
                box, x, far = drawn_at(scale)
                spare = room.height() - far - box.height()
                above = spare / 2 if not self.far else min(spare / 2, max(
                    0.0, spare - (BETTER_MM - ABOVE_FAR_MM) * sheet.tm))
                best = scale, self.far, QPointF(
                    x, room.top() + above - box.top())
        return best

    def _in_the_house(self, stacks) -> list:
        """The elements that stand more than ``NEAR_M`` in front of the stage
        and carry no lamp, the nearest first. Never a truss: that is part of
        the rig, and so is a lamp, wherever it is."""
        front = -self._stage_size()[1] / 2 - NEAR_M
        lamps = [lamp.fixture for stack in stacks for lamp in stack.lamps]
        found = []
        for element in self.elements():
            if is_truss(element.kind):
                continue
            turn = QTransform().rotate(element.rotation)
            half = QRectF(-element.width / 2, -element.depth / 2,
                          element.width, element.depth)
            nearest = element.y - turn.mapRect(half).top()
            back = turn.inverted()[0]
            if nearest <= front and not any(half.contains(back.map(
                    QPointF(lamp.x - element.x, element.y - lamp.y)))
                    for lamp in lamps):
                found.append((-nearest, element))
        return [element for _far, element in sorted(
            found, key=lambda pair: pair[0])]

    def _strip(self, far: list, middle_x: float, area: QRectF) -> Strip:
        return Strip(self.sheet, far, [
            self._element_shape(element).boundingRect().width()
            for element in far], -self._stage_size()[1] / 2, middle_x, area,
            self._audience())

    @staticmethod
    def _audience() -> str:
        return QCoreApplication.translate("StagePlot", "▼  AUDIENCE  ▼")

    def _notes(self, lost: list) -> list:
        """What the page does not have, for the title row, the numbers
        first."""
        notes = []
        if self.unlabelled:
            notes.append(QCoreApplication.translate(
                "StagePlot", "No room for a label: {0}").format(
                    self.amount([None] * self.unlabelled, [])))
        if self.incomplete:
            notes.append(QCoreApplication.translate(
                "StagePlot", "Label not complete: {0}").format(
                    self.amount([None] * self.incomplete, [])))
        if self.unnamed:
            notes.append(QCoreApplication.translate(
                "StagePlot", "Other names left out: {0}").format(
                    self.unnamed))
        return notes + self._names_left_out(lost)

    def _names_left_out(self, lost: list, short: bool = False,
                        shorten=lambda name: name) -> list:
        """The notes with names in them, hidden layers and marks off the
        page. ``short`` counts several, ``shorten`` is for a single name."""
        notes = [self.not_shown(short, shorten)]
        if lost:
            notes.append(QCoreApplication.translate(
                "StagePlot", "Marks off the page: {0}").format(
                    len(lost) if short and len(lost) > 1
                    else ", ".join(map(shorten, lost))))
        return [note for note in notes if note]

    def _drawn(self, stacks) -> QRectF:
        """The box of the stage with all lamps and elements on the page, at
        the scale of the sheet: symbols do not get smaller with it."""
        sheet = self.sheet
        box = self._stage_rect()
        for element in self.elements():
            shape = self._element_shape(element).boundingRect()
            if any(element is other for other in self.far):
                # Only its place across is true.
                shape = QRectF(shape.left(), box.center().y(), shape.width(),
                               0.0)
            box = box.united(shape)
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
        for element in self._at_their_place():
            placed = self._placed(element)
            painter.save()
            painter.setTransform(placed, True)
            truss_drawing.draw(
                painter, element, sheet.metre, QColor(STAGE_PLOT["truss"]),
                LINE_MM * mm, SMALLEST_BAY_MM * mm,
                self._pen("gray", 0.25, Qt.PenStyle.DashLine), THIN_MM * mm)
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
                rim = QPainterPath()
                for out in (0.2 * mm, -0.2 * mm):
                    wide, deep = (size * sheet.metre / 2 + out for size in (
                        element.width, element.depth))
                    if wide > 0 and deep > 0:
                        rim.addRect(QRectF(-wide, -deep, 2 * wide, 2 * deep))
                self.shapes.add("rim", placed.map(rim), element)

    def _at_their_place(self) -> list:
        return [element for element in self.elements()
                if not any(element is other for other in self.far)]

    def _draw_far(self, painter) -> None:
        """What is too far in the house for the page, below a broken line:
        its true place across, its distance in words."""
        strip, sheet, top = self.strip, self.sheet, self.area.bottom()
        if not strip.boxes:
            return
        line, text, box = strip.break_line(top)
        painter.setPen(self._pen("ink", 0.25))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolyline(line)
        self.shapes.add("edge", line.boundingRect())
        self._write(painter, box, text, THING, "ink")
        self.shapes.add("text", box)
        for place, elements, number in strip.boxes:
            body = place.translated(0, top)
            painter.setPen(self._pen("gray", 0.3))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(body)
            for element in elements:
                self.shapes.add("element", body, element)
            if number:
                painter.setPen(self._pen("ink", 0.2))
                painter.setFont(sheet.font(THING, True))
                painter.drawText(body, int(Qt.AlignmentFlag.AlignCenter),
                                 number)
        for place, text in strip.texts:
            box = place.translated(0, top)
            self._write(painter, box, text, THING, "ink")
            self.shapes.add("text", box)

    def _draw_lamps(self, painter, stacks) -> None:
        """The symbols; ``self.symbols`` has them for the texts. A higher one
        lies over a lower one, but nothing of a lamp disappears: its arrow
        and, when it is mostly covered, its edge are drawn on top."""
        sheet = self.sheet
        self.symbols = [plot_lamps.symbol_of(
            sheet, stack, sheet.at(stack.top.fixture.x, stack.top.fixture.y))
            for stack in stacks]
        #: For each symbol those that cover it, [] when it can be seen.
        self.hidden = plot_lamps.covered(self.symbols)
        for symbol in self.symbols:
            plot_lamps.draw_symbol(painter, sheet, symbol, bool(self.codes))
            self.shapes.add("lamp", symbol.outline, symbol.stack)
        for symbol, above in zip(self.symbols, self.hidden):
            if above:
                plot_lamps.draw_hidden(painter, sheet, symbol)
        for symbol in self.symbols:
            for tick in symbol.ticks:
                plot_lamps.draw_arrow(painter, sheet, tick)
                self.shapes.add("tick", plot_lamps.tick_box(
                    tick, 0.4 * plot_lamps.HEAD_MM * sheet.mm), symbol.stack)

    def _draw_codes(self, painter) -> None:
        """The letters of the lamp types in their symbols, but not where
        another lamp, an arrow or a mark lies on them: then the text has
        it."""
        if not self.codes:
            return
        sheet, outlines = self.sheet, [
            symbol.outline.boundingRect() for symbol in self.symbols]
        others = [shape.box for shape in self.shapes.of("tick", "mark")]
        for n, symbol in enumerate(self.symbols):
            fixture = symbol.stack.top.fixture
            code = self.codes.of(fixture)
            box = plot_lamps.code_box(sheet, symbol, code)
            if any(other.intersects(box) for other in others) or any(
                    outline.intersects(box) and
                    self.symbols[n + 1 + k].outline.intersects(box)
                    for k, outline in enumerate(outlines[n + 1:])):
                continue
            plot_lamps.draw_code(painter, sheet, box.center(), symbol.body,
                                 fixture.type, code, sheet.mm)
            self.shapes.add("code", box, symbol.stack)

    def _codes_to_say(self) -> dict:
        """{id of a lamp: letter of its type} for the lamps that do not show
        it: it is covered, or there are several types in one place."""
        seen = {id(shape.owner) for shape in self.shapes.of("code")
                if not self.shapes.under(shape.box, ("count",))}
        return {id(lamp.fixture): self.codes.of(lamp.fixture)
                for symbol in self.symbols for lamp in symbol.stack.lamps
                if id(symbol.stack) not in seen or len({
                    self.codes.of(other.fixture)
                    for other in symbol.stack.lamps}) > 1} \
            if self.codes else {}

    def _draw_numbers(self, painter, drawn: QRectF) -> None:
        """How many lamps a symbol stands for, over everything else and where
        it hides nothing, within the room of the drawing."""
        solid = ("count",), ("lamp", "tick", "mark"), ("code",), ("edge",)
        for n, symbol in enumerate(self.symbols):
            if symbol.count is None:
                continue
            places = [place for place in plot_lamps.number_places(
                self.sheet, symbol) if drawn.contains(place)]
            # In a crowd it may lie on a lamp, but hardly on another number.
            box = min(places, key=lambda place: [len(self.shapes.under(
                place, kinds, but=symbol.stack)) for kinds in solid],
                default=symbol.count)
            self.symbols[n] = symbol._replace(count=box)
            self.shapes.add("count", box, symbol.stack)
            plot_lamps.draw_badge(painter, self.sheet, box,
                                  str(len(symbol.stack.lamps)))

    def _draw_marks(self, painter, spots: dict) -> None:
        size = 1.6 * self.sheet.mm
        for name, spot in spots.items():
            at = self.sheet.at(spot.x, spot.y)
            self._draw_mark(painter, at)
            self.shapes.add("mark", QRectF(
                at.x() - size, at.y() - size, 2 * size, 2 * size), name)

    def _draw_mark(self, painter, at: QPointF) -> None:
        from gui.widgets.fixture_icons import _paint_symbol_icon

        # Spike marks wear the brand accent on the plot too (the plot
        # already prints group colours, so colour is at home here).
        from gui.theme_tokens import THEMES
        mm, ink = self.sheet.mm, QColor(THEMES["dark"]["accent"])
        size = 1.6 * mm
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

    # ── Texts ─────────────────────────────────────────────────────────

    def _write(self, painter, box: QRectF, text: str, size: float, ink: str,
               bold: bool = False,
               turn: Optional[QTransform] = None) -> None:
        """A text in the middle of its box, which ``turn`` brings to its
        place, on white ground."""
        painter.save()
        if turn is not None:
            painter.setTransform(turn, True)
        painter.fillRect(box, QColor(STAGE_PLOT["paper"]))
        painter.setFont(self.sheet.font(size, bold))
        painter.setPen(self._pen(ink, 0.2))
        painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter
                                  | Qt.TextFlag.TextDontClip), text)
        painter.restore()

    def _draw_edges(self, painter, drawn: QRectF) -> None:
        """The numbers along the back and the left side, metres from the
        centre line and from the front edge, the names of the sides, and
        AUDIENCE. They stand at the stage, or outside of what is there."""
        sheet, tm = self.sheet, self.sheet.tm
        stage = self._stage_rect()
        solid = ("lamp", "count", "tick", "metal", "element", "mark")
        high = sheet.line_of(EDGE_NUMBER, bold=True)
        apart = max(8 * tm, sheet.width_of("-88", EDGE_NUMBER) + 2 * tm)
        step = nice_label_step(sheet.metre, apart)

        def write(box, text, size, ink, bold=False, turn=None):
            self._write(painter, box, text, size, ink, bold, turn)
            self.shapes.add("text", box if turn is None
                            else turn.map(QPolygonF(box)))

        def free(box):
            return not self.shapes.under(box, solid)

        def steps(start, end):
            return range(math.ceil(start / step - 1e-6),
                         math.floor(end / step + 1e-6) + 1)

        def tick(*ends):
            line = QLineF(*ends)
            painter.setPen(self._pen("meter_labels", 0.2))
            painter.drawLine(line)
            self.shapes.add("edge", plot_lamps.tick_box(line, 0.1 * sheet.mm))

        # Depth, 0 at the front edge.
        left = stage.left()
        if not free(QRectF(left - 9 * tm, drawn.top(), 8.8 * tm,
                           drawn.height())):
            left = drawn.left()
        outside = left
        for n in steps((stage.bottom() - drawn.bottom()) / sheet.metre,
                       (stage.bottom() - drawn.top()) / sheet.metre):
            y = stage.bottom() - n * step * sheet.metre
            text = f"{n * step:g}"
            wide = sheet.width_of(text, EDGE_NUMBER, bold=not n) + 0.4 * tm
            tick(left - 1.2 * tm, y, left, y)
            box = QRectF(left - NUMBER_GAP_MM * tm - wide, y - high / 2,
                         wide, high)
            outside = min(outside, box.left())
            write(box, text, EDGE_NUMBER, "meter_labels", bold=not n)
        # Across, to both sides of the centre line.
        top, line_top = stage.top(), 3 * sheet.mm
        if not free(QRectF(drawn.left(), top - 5 * tm, drawn.width(),
                           4.8 * tm)):
            top = drawn.top()
        middle = sheet.middle.x()
        if top < stage.top() - line_top:
            painter.setPen(self._pen("ink", 0.25, Qt.PenStyle.DashDotLine))
            line = QLineF(middle, stage.top() - line_top, middle, top)
            painter.drawLine(line)
            self.shapes.add("centre", plot_lamps.tick_box(
                line, 0.12 * sheet.mm))
        for n in steps((drawn.left() - middle) / sheet.metre,
                       (drawn.right() - middle) / sheet.metre):
            x = middle + n * step * sheet.metre
            text = f"{abs(n) * step:g}" if n else \
                QCoreApplication.translate("StagePlot", "CL")
            wide = sheet.width_of(text, EDGE_NUMBER, bold=not n) + 0.4 * tm
            above = 1.2 * tm if n else max(3 * tm, line_top + 0.2 * tm)
            if n:
                tick(x, top - above, x, top)
            write(QRectF(
                x - wide / 2, top - above - high - 0.1 * tm, wide, high),
                text, EDGE_NUMBER, "meter_labels" if n else "ink",
                bold=not n)

        # The performer faces the audience: stage right is at the left.
        right, high = stage.right(), sheet.line_of(SIDE, bold=True)
        if not free(QRectF(right + 0.2 * tm, drawn.top(), 6 * tm,
                           drawn.height())):
            right = drawn.right()
        for x, text in (
                (outside - SIDE_GAP_MM * tm - high / 2,
                 QCoreApplication.translate("StagePlot", "STAGE RIGHT")),
                (right + SIDE_GAP_MM * tm + high / 2,
                 QCoreApplication.translate("StagePlot", "STAGE LEFT"))):
            wide = sheet.width_of(text, SIDE, bold=True) + 1 * tm
            write(QRectF(-wide / 2, -high / 2, wide, high), text, SIDE,
                  "audience", bold=True, turn=QTransform().translate(
                      x, stage.center().y()).rotate(-90))

        # A lamp or an element in front of the stage pushes AUDIENCE aside,
        # a full row of them or a truss down to the next free place, at the
        # worst below everything. Lower down it leaves room for labels above
        # it.
        text = self._audience()
        if self.strip.audience is not None:     # beside what is far away
            write(self.strip.audience.translated(0, self.area.bottom()),
                  text, SIDE, "audience", bold=True)
            return
        wide = sheet.width_of(text, SIDE, bold=True) + 2 * tm
        band = self._audience_marker_rect(stage, tm)
        room = max(0.0, (band.width() - wide) / 2)
        places = [QRectF(band.center().x() + share * room - wide / 2,
                         band.top(), wide, band.height())
                  for share in (0, -0.2, 0.2, -0.4, 0.4, -0.6, 0.6, -0.8, 0.8,
                                -1, 1)]
        lowest = max(0.0, drawn.bottom() + 5.5 * tm - band.top())
        marker = next((p for p in places if free(p)), None)
        if marker is None:
            lower = (places[0].translated(0, down * tm)
                     for down in range(1, int(lowest / tm) + 1))
            marker = next((p for p in lower
                           if free(p.adjusted(0, -7 * tm, 0, 0))),
                          places[0].translated(0, lowest))
        write(marker, text, SIDE, "audience", bold=True)

    @staticmethod
    def _audience_marker_rect(stage_rect: QRectF, mm: float) -> QRectF:
        """Rect for the AUDIENCE edge marker. Negative stage-Y is the
        front, drawn at the BOTTOM of the plot (matching the Stage tab),
        so the marker sits below the stage's bottom edge. The numbers across
        are at the top edge, so the bottom band is its own."""
        return QRectF(stage_rect.left(), stage_rect.bottom() + 4.5 * mm,
                      stage_rect.width(), 4 * mm)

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

    def _draw_texts(self, painter, letters: dict) -> None:
        """All texts that look for a place. Those of the trusses first: they
        stand in the gaps between the lamps. When a lamp cannot say all of it
        then, a long one may be in the way: the trusses come last if that is
        better. A rig that is too full for that anyway is not tried twice."""
        fixed = len(self.shapes.all)

        def attempt(steps):
            self.left_out = []
            drawings = [draw for step in steps for draw in step()]
            return ((self.unlabelled, self.unnamed, self.incomplete),
                    drawings, self.captions, self.shapes.all[fixed:],
                    self.left_out)

        trusses = self._place_truss_texts

        def lamps():
            return self._place_captions(letters)

        best = attempt((trusses, lamps))
        if (self.unlabelled or self.incomplete) and not self._full and any(
                is_truss(element.kind) for element in self.elements()):
            for shape in best[3]:
                self.shapes.remove(shape)
            other = attempt((lamps, trusses))
            if other[0] < best[0]:
                best = other
            else:
                for shape in other[3]:
                    self.shapes.remove(shape)
                for shape in best[3]:
                    self.shapes.put(shape)
        (self.unlabelled, _unnamed, self.incomplete), drawings, \
            self.captions, _shapes, self.left_out = best
        drawings += self._place_names()
        self.leaders = []
        for draw in drawings:
            draw(painter)

    def _place_truss_texts(self) -> list:
        """Label, height and distances of the trusses. Of a tower the height
        is the top, lamps hang at any height below. Returns what draws them:
        functions that want a painter."""
        drawings = []
        places = Places(self.shapes, self.area, self.sheet.tm)
        for truss in self.elements():
            if not is_truss(truss.kind):
                continue
            text = (QCoreApplication.translate("StagePlot", "Top {0}")
                    if is_tower(truss.kind) else QCoreApplication.translate(
                        "StagePlot", "H {0}")).format(
                            _metres(truss.z_height))
            if truss.label:
                text = f"{truss.label} · {text}"
            texts = [text, self.distances(truss)]
            along = self._place_along(truss, texts)
            if along is not None:
                drawings.append(along)
                continue
            # Nowhere along it: aside, with a line to its metal.
            caption = plot_lamps.Caption(self.sheet, [
                [plot_lamps.Cell("name", line, THING,
                                 color=STAGE_PLOT["subtitle"])]
                for line in texts])
            metal = self._placed(truss).map(
                truss_drawing.outline(truss, self.sheet.metre))
            tiny = 0.01 * self.sheet.mm
            best = None
            for n in range(96):
                at = metal.pointAtPercent(n / 96)
                box = QRectF(at.x(), at.y(), 0, 0).adjusted(
                    -tiny, -tiny, tiny, tiny)
                if self.shapes.under(box, ("lamp", "count", "text")):
                    continue
                label = Label(truss, box, [plot_lamps.Offer(caption, 0.0)],
                              TABLE_REACH_MM)
                found = places.find(label)
                if found and (best is None or found.cost < best.cost):
                    best = found
            if best is None:
                self.left_out.append((truss, " · ".join(texts)))
            else:
                places.keep(best)
                drawings.append(self._drawing(best))
        return drawings

    def _place_along(self, truss, texts: list):
        """The text of a truss along it, in the first gap between its lamps:
        above it first, their own labels go below. In two lines where one
        would be longer than the truss, or is in the way. On a corner along
        the outside of an arm, on its open side it would stand nearer to the
        next truss. Not on another truss either: it would read as the height
        of that. None when there is no free place."""
        sheet, tm = self.sheet, self.sheet.tm
        w, d = truss.width * sheet.metre, truss.depth * sheet.metre
        high = sheet.line_of(THING)
        middle = sheet.at(truss.x, truss.y)

        def upright(angle):
            """The same line, read from the left (or from below)."""
            return (angle + 90.0) % 180.0 - 90.0
        turned = upright(truss.rotation)

        versions = [texts]
        if truss.kind == "truss-straight":
            one = [" · ".join(texts)]
            if sheet.width_of(one[0], THING) + tm <= w:
                versions.insert(0, one)
        best = None
        for lines in versions:
            text_w = max(sheet.width_of(line, THING)
                         for line in lines) + 1 * tm
            text_h = high * len(lines)
            above = text_h / 2 + 0.4 * tm

            def place(angle, share, length, aside):
                """``aside`` of a line through the middle of the truss."""
                turn = QTransform().translate(
                    middle.x(), middle.y()).rotate(angle)
                turn.translate(share * max(0.0, (length - text_w) / 2),
                               aside)
                return turn.rotate(upright(angle) - angle)

            sides = [(turned, w, -d / 2 - above), (turned, w, d / 2 + above)]
            if truss.kind == "truss-corner":
                # The arm that is easier to read first, then above first.
                arms = [(truss.rotation, w, -d / 2 - above),
                        (truss.rotation + 90.0, d, w / 2 + above)]
                sides = sorted(arms, key=lambda arm: round(
                    abs(upright(arm[0])), 3)) + sides
            elif truss.kind == "truss-tower":
                # Small: beside it is as good.
                aside = w / 2 + text_w / 2 + 0.6 * tm
                sides += [(turned, w + 2 * aside + text_w, 0)]
            box = QRectF(-text_w / 2, -text_h / 2, text_w, text_h)
            for angle, length, aside in sides:
                for share in (0, -0.12, 0.12, -0.25, 0.25, -0.37, 0.37, -0.5,
                              0.5, -0.62, 0.62, -0.75, 0.75, -0.87, 0.87, -1,
                              1):
                    if not aside and abs(share) != 1:
                        continue
                    turn = place(angle, share, length, aside)
                    outline = turn.map(QPolygonF(box))
                    if not self.area.contains(outline.boundingRect()):
                        continue
                    cost = self.shapes.cost(outline, but=truss)
                    # On other metal only when there is nothing else at all.
                    if cost < SOFT["metal"] and (
                            best is None or cost < best[0]):
                        best = cost, turn, box, lines
                    if not cost:
                        break
                if best and not best[0]:
                    break
            if best:
                break
        if best is None:
            return None
        _cost, turn, box, lines = best
        self.shapes.add("text", turn.map(QPolygonF(box)), truss)

        def draw(painter):
            for n, line in enumerate(lines):
                self._write(painter, QRectF(
                    box.left(), box.top() + n * high, box.width(), high),
                    line, THING, "subtitle", turn=turn)
        return draw

    def _layer_index(self) -> dict:
        """Layer name -> short marker ('L1', 'L2', ...), the lowest first.
        A hidden layer keeps its number."""
        return {
            layer.name: f"L{i + 1}"
            for i, layer in enumerate(self.config.layers_by_height())
        }

    def _place_captions(self, letters: dict) -> list:
        """What stands at the lamps. The tables of the stacks first: they
        need the most room. Then row by row, as one reads."""
        sheet, mm = self.sheet, self.sheet.mm
        layers, codes = self._layer_index(), self._codes_to_say()
        metal = [(shape.path, shape_of(shape.owner).profile * sheet.metre / 2)
                 for shape in self.shapes.of("metal")]
        labels = []
        for symbol, above in zip(self.symbols, self.hidden):
            count = len(symbol.stack.lamps)
            at = symbol.turn.map(QPointF(0, 0))
            # Beside the truss it hangs on.
            across = max((half for path, half in metal
                          if path.contains(at)), default=0)
            labels.append(Label(
                symbol.stack, symbol.box(), plot_lamps.offers_of(
                    sheet, self.config, symbol.stack, letters, layers,
                    self.height_text,
                    lambda fixture: codes.get(id(fixture), "")),
                REACH_MM if count == 1 else TABLE_REACH_MM,
                wide=symbol.box().united(QRectF(
                    at.x() - across, at.y() - across, 2 * across,
                    2 * across)) if across else None,
                at=at, weight=count, body=symbol.outline.toFillPolygon(),
                number=symbol.count, strict=True,
                passes=[other.stack for other in above]))
        labels.sort(key=lambda label: (
            label.weight == 1, round(label.at.y() / mm),
            round(label.at.x() / mm)))
        places = Places(self.shapes, self.area, sheet.tm)
        self.captions = places.place(labels)
        self._full = places.work <= 0
        self.incomplete = sum(placed.label.weight for placed in self.captions
                              if not placed.offer.complete)
        self.unlabelled = sum(label.weight for label in labels) - sum(
            placed.label.weight for placed in self.captions)
        return [self._drawing(placed) for placed in self.captions]

    def _drawing(self, placed):
        def draw(painter):
            placed.offer.caption.draw(painter, placed.box)
            if placed.line is not None:
                painter.setPen(self._pen("subtitle", 0.15))
                painter.drawLine(placed.line)
                self.leaders.append(placed)
        return draw

    def _place_names(self) -> list:
        """The names of risers, amps ... in them or beside, and of the marks
        for aiming."""
        from gui.theme_tokens import THEMES
        sheet, labels = self.sheet, []

        def add(owner, name, anchor, color, inside, **more):
            offers = [plot_lamps.Offer(plot_lamps.Caption(sheet, [[
                plot_lamps.Cell("name", sheet.shortened(
                    name, THING, False, wide * sheet.tm), THING,
                    color=color)]]), cost)
                for wide, cost in ((plot_lamps.LONG_MM, 0.0),
                                   (plot_lamps.SHORT_MM, 5.0))]
            labels.append(Label(owner, anchor, offers, REACH_MM,
                                inside=inside, **more))

        for element in self._at_their_place():
            if element.label and not is_truss(element.kind):
                shape = self._element_shape(element)
                add(element, element.label, shape.boundingRect(),
                    STAGE_PLOT["subtitle"], True, body=shape)
        for shape in self.shapes.of("mark"):
            if isinstance(shape.owner, str):    # not the middle of a circle
                add(shape.owner, shape.owner, shape.box,
                    THEMES["dark"]["accent"], False, passes=[
                        lamp.owner for lamp in self.shapes.under(
                            shape.box, ("lamp",))])
        found = Places(self.shapes, self.area, sheet.tm).place(labels)
        there = {id(placed.label) for placed in found}
        self.left_out += [
            (label.owner, label.owner if isinstance(label.owner, str) else
             f"{tidy(label.owner.label)} · {self.distances(label.owner)}")
            for label in labels if id(label) not in there]
        return [self._drawing(placed) for placed in found]

    # ── Around the drawing ────────────────────────────────────────────

    def _draw_facts(self, painter, facts: QRectF, missing: QRectF,
                    dated: bool, lost: list) -> None:
        """Size, scale, count and date in the row ``facts`` below the title,
        and what is not on the page in the next one. ``dated``: the date is
        in the title block. ``lost``: the marks that are off the page."""
        shown, total = len(self.fixtures()), len(self.config.fixtures)
        count = QCoreApplication.translate(
            "StagePlot", "{0} fixtures").format(total) if shown == total \
            else QCoreApplication.translate(
                "StagePlot", "{0} of {1} fixtures").format(shown, total)
        wide, deep = self._stage_size()
        self._draw_fact(painter, self.sheet, facts, "    ".join(filter(None, [
            QCoreApplication.translate(
                "StagePlot", "Stage {0} m × {1} m").format(
                    f"{wide:g}", f"{deep:g}"),
            QCoreApplication.translate(
                "StagePlot", "Scale 1:{0}").format(self.sheet.scale),
            count, "" if dated else datetime.date.today().isoformat(),
            self.key_note])), False)
        size, text = self._fitting(
            self.sheet, self._notes(lost), lost, missing.width())
        self._draw_fact(painter, self.sheet, missing, text, True, (size,))

    @staticmethod
    def _draw_fact(painter, sheet, row: QRectF, text: str, bold: bool,
                   sizes=(2.8, 2.6, 2.4, 2.2, 2.1)) -> None:
        """A row below the title, smaller when it is too long, and never
        longer than its room."""
        size = next((size for size in sizes if sheet.width_of(
            text, size, bold) <= row.width()), sizes[-1])
        painter.setFont(sheet.font(size, bold))
        painter.setPen(QColor(STAGE_PLOT["ink" if bold else "subtitle"]))
        painter.drawText(row, int(Qt.AlignmentFlag.AlignLeft
                                  | Qt.AlignmentFlag.AlignVCenter
                                  | Qt.TextFlag.TextDontClip),
                         sheet.metrics(size, bold).elidedText(
                             text, Qt.TextElideMode.ElideRight,
                             row.width() + 0.1))

    def draw_patch_facts(self, painter, sheet, facts: QRectF,
                         missing: QRectF, dated: bool) -> None:
        """The rows below the title of a patch page: the date, if the title
        block does not have it, and the layers that are left out as on the
        plot."""
        rows = [facts, missing]
        if not dated:
            self._draw_fact(painter, sheet, rows.pop(0),
                            datetime.date.today().isoformat(), False)
        size, text = self._fitting(sheet, [self.not_shown()], [],
                                   rows[0].width())
        self._draw_fact(painter, sheet, rows[0], text, True, (size,))

    def _fitting(self, sheet, notes: list, lost: list, room: float) -> tuple:
        """(size, text) of the notes in the title. Too long, it counts the
        hidden layers and the marks, then it shortens a name in its middle,
        then the text gets smaller: a number is never cut."""
        numbers = notes[:len(notes) - len(self._names_left_out(lost))]
        for size in (2.8, 2.6, 2.4, 2.2, 2.1):
            fits = sheet.metrics(size, True)

            def shorter(name, wide):
                return fits.elidedText(
                    name, Qt.TextElideMode.ElideMiddle, wide * sheet.tm)
            for text in ("    ".join(notes), *(
                    "    ".join(numbers + self._names_left_out(
                        lost, True, lambda name: shorter(name, wide)))
                    for wide in (1000, 40, 30, 22, 15, 10))):
                if sheet.width_of(text, size, True) <= room:
                    return size, text
        return size, text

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
                high = self.sheet.line_of(2.5, True)
                plot_lamps.draw_letter(painter, self.sheet, QRectF(
                    box.left(), box.center().y() - high / 2,
                    max(high, self.sheet.width_of(letter, 2.5, True)
                        + 1 * self.sheet.tm), high), letter, color, 2.5)
            groups.append(Row(name, f" ({count}{role})", sign))

        layers, marker = [], self._layer_index()
        for layer in self.config.layers_by_height():
            if layer.visible or self.include_hidden:
                height = QCoreApplication.translate(
                    "StagePlot", "H {0}").format(_metres(layer.z_height))
                lamps = self.amount(
                    [f for f in fixtures if f.layer == layer.name], [])
                layers.append(Row(
                    f"{marker[layer.name]} = {layer.name}",
                    f" ({', '.join(filter(None, (height, lamps)))})"))
        hidden = [Row(name, f" ({self.amount(*things)})")
                  for name, *things in self._left_out()]
        return [
            Section(QCoreApplication.translate("StagePlot", "Lamp types"),
                    self._key()),
            Section(QCoreApplication.translate("StagePlot", "Groups"), groups),
            Section(QCoreApplication.translate("StagePlot", "Layers"), layers),
            Section(QCoreApplication.translate("StagePlot", "Not shown"),
                    hidden),
            Section(QCoreApplication.translate("StagePlot", "Signs"),
                    self._signs(stacks), may_end=False)]

    def _key(self) -> list:
        """The lamp key: symbol, maker and model with their count, below them
        mode, channels and what else the fixture file says."""
        rows = []
        for kind in lamp_types(self.config, self.fixtures()):
            lamp = plot_lamps.lamp_of(self.config, kind.sample.fixture)

            def sign(painter, box, lamp=lamp):
                plot_lamps.draw_type(painter, self.sheet, box, lamp,
                                     self.codes.of(lamp.fixture))
            mode, *more = lamp_details(kind.sample)
            rows.append(Row(
                kind.sample.called,
                f" ({len(kind.lamps)})", sign,
                (mode, "".join(f" · {text}" for text in more))))
        return rows

    def _signs(self, stacks) -> list:
        lamps = [lamp for stack in stacks for lamp in stack.lamps]
        kinds = {e.kind for e in self.elements() if is_truss(e.kind)}

        def lamp(stands=False, tick=False):
            def draw(painter, box):
                tm = self.sheet.tm
                body = QRectF(box.left() + 0.8 * tm,
                              box.center().y() - 1.1 * tm, 2.2 * tm, 2.2 * tm)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(self._pen("ink", 0.25))
                painter.drawRect(body)
                if stands:
                    out = 0.7 * tm
                    painter.drawRect(body.adjusted(-out, -out, out, out))
                if tick:
                    plot_lamps.draw_arrow(painter, self.sheet, QLineF(
                        body.right(), body.center().y(),
                        body.right() + 2.2 * tm, body.center().y()))
            return draw

        def number(painter, box):
            text = str(min(len(s.lamps) for s in stacks if len(s.lamps) > 1))
            wide, high = plot_lamps.badge_size(self.sheet, text)
            plot_lamps.draw_badge(painter, self.sheet, QRectF(
                box.left() + 0.6 * self.sheet.tm, box.center().y() - high / 2,
                wide, high), text)

        #: [(row, whether a truss needs it)]: only when that has its text.
        self._of_trusses = []

        def of_trusses(text, needs=lambda truss: True):
            rows.append(Row(text))
            self._of_trusses.append((rows[-1], needs))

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
                "StagePlot", "Arrow: the light goes to this side"),
                sign=lamp(tick=True)))
        if any(len(stack.lamps) > 1 for stack in stacks):
            rows.append(Row(QCoreApplication.translate(
                "StagePlot", "Lamps in one place, top first"),
                sign=number))
        rows.append(Row(QCoreApplication.translate(
            "StagePlot", "CL = centre line")))
        if kinds or self.config.stage_layers or any(
                self.height_text(lamp.fixture) for lamp in lamps):
            rows.append(Row(QCoreApplication.translate(
                "StagePlot", "H = height above the stage floor")))
        if "truss-tower" in kinds:
            of_trusses(QCoreApplication.translate(
                "StagePlot", "Top = height of a tower"),
                lambda truss: is_tower(truss.kind))
        if kinds:
            of_trusses(QCoreApplication.translate(
                "StagePlot", "D = truss middle to front edge"))

            def beside(truss):
                return " · " in self.distances(truss)
            if any(beside(e) for e in self.elements() if is_truss(e.kind)):
                of_trusses(QCoreApplication.translate(
                    "StagePlot", "SR, SL = truss middle to centre line"),
                    beside)
        if "truss-corner" in kinds:
            rows.append(Row(QCoreApplication.translate(
                "StagePlot", "Middle of a corner = its joint")))
        return rows

    def _sign_leader(self, painter, box: QRectF) -> None:
        """As at a text, which it ends at."""
        tm, middle = self.sheet.tm, box.center().y()
        painter.setPen(self._pen("subtitle", 0.15))
        painter.drawLine(QLineF(box.left() + 0.6 * tm, middle,
                                box.left() + 5.4 * tm, middle))

    def _sign_mark(self, painter, box: QRectF) -> None:
        self._draw_mark(painter, QPointF(
            box.left() + 2.6 * self.sheet.tm, box.center().y()))

    def _sign_hidden(self, painter, box: QRectF) -> None:
        painter.setPen(plot_lamps.dashed(self.sheet))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        half = 1.4 * self.sheet.tm
        painter.drawRect(QRectF(box.left() + 0.5 * self.sheet.tm,
                                box.center().y() - half, 2 * half, 2 * half))

    def _draw_scale_bar(self, painter, foot: QRectF) -> None:
        """At the foot of the legend, whatever stands above it. Half of it is
        filled, so that two lengths can be compared."""
        sheet, tm = self.sheet, self.sheet.tm
        length = bar_length(sheet.metre, SCALE_BAR_MM * tm)
        painter.setPen(self._pen("ink", 0.2))
        painter.setFont(sheet.font(2.8, bold=True))
        painter.drawText(
            QRectF(foot.left(), foot.top() + 2 * tm, foot.width(), 4.6 * tm),
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            QCoreApplication.translate(
                "StagePlot", "Scale 1:{0}").format(sheet.scale))
        # From its first to its last edge it is exactly as long as it says.
        bar = QRectF(foot.left(), foot.top() + 7.5 * tm,
                     length * sheet.metre, 1.4 * tm)
        painter.fillRect(bar, QColor(STAGE_PLOT["ink"]))
        line = 0.25 * sheet.mm
        painter.fillRect(QRectF(
            bar.center().x(), bar.top() + line, bar.width() / 2 - line,
            bar.height() - 2 * line), QColor(STAGE_PLOT["paper"]))
        painter.setFont(sheet.font(2.5))
        for share, text in ((0, "0"), (0.5, ""), (1, _metres(length))):
            if text:
                wide = sheet.width_of(text, 2.5) + 0.4 * tm
                x = bar.left() + share * bar.width() - (
                    0 if not share else wide / 2)
                painter.drawText(QRectF(x, bar.bottom() + 0.6 * tm, wide,
                                        3.4 * tm),
                                 int(Qt.AlignmentFlag.AlignCenter), text)
