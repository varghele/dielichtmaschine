"""The patch pages behind the printed plot: every printed lamp by universe and
address, for whoever patches it.

They are A4 whatever the plot is, in its direction: a large sheet is for the
wall, a list for the hand. A column is as wide as its longest text; when they
do not all fit, the names share what is left and go on in a second and third
line. A row is never cut by the end of a page, and each page says whose it is,
which one, and what its columns are.

The rows are made in utils/patch_list.py. ``PatchPages`` lays them out before
the plot is drawn, because the plot says how many pages there are.
"""

from typing import NamedTuple, Optional

from PyQt6.QtCore import QCoreApplication, QLineF, QRectF, Qt
from PyQt6.QtGui import QColor, QPageSize, QPen

from gui import plot_lamps
from gui.plot_sheet import Sheet, side_of
from gui.plot_title import TitleBlock
from gui.theme_tokens import STAGE_PLOT
from utils.patch_list import (
    by_truss, hangs_on, lamp_types, patch_list, tidy, total)
from utils.stage_element_catalog import CATALOG, is_truss

#: All in tm (``Sheet``), the margins in mm.
MARGIN_MM = 8.0
HEADING, TEXT, HEAD = 3.2, 2.5, 2.3
#: Between two columns, above and below the text of a row, between two blocks.
GAP_MM, PAD_MM, BLOCK_MM = 2.2, 0.45, 4.0
#: The narrowest column of names, and the lines a cell may have.
NARROW_MM, LINES = 12.0, 3
#: The symbol in the lamp key.
SIGN_MM = 6.0
#: So many names of a list, then "and 3 more".
NAMES = 8


def amount(value: float) -> str:
    """12, 2.9, 1234.5: a number without zeros at its end."""
    return f"{round(value, 1):.1f}".removesuffix(".0")


def lamp_details(lamp) -> list:
    """What the lamp key says of a type (``patch_list.Patched``) below its
    name: the mode, then channels, power and weight as far as the file has
    them, and what is not known."""
    texts = [lamp.mode or "?", channels_of(lamp)]
    if lamp.watts is not None:
        texts.append(QCoreApplication.translate(
            "StagePlot", "{0} W").format(amount(lamp.watts)))
    if lamp.kilos is not None:
        texts.append(QCoreApplication.translate(
            "StagePlot", "{0} kg").format(amount(lamp.kilos)))
    if not lamp.in_file:
        texts.append(QCoreApplication.translate(
            "StagePlot", "no fixture file"))
    elif not lamp.mode_in_file:
        texts.append(QCoreApplication.translate(
            "StagePlot", "unknown mode"))
    return texts


def channels_of(lamp) -> str:
    return QCoreApplication.translate("StagePlot", "{0} ch").format(
        "?" if lamp.channels is None else lamp.channels)


class Column(NamedTuple):
    """``may_wrap``: it gives way when the columns are too wide together.
    ``right``: numbers, one below the other."""
    heading: str
    may_wrap: bool = False
    right: bool = False
    bold: bool = False


class Item(NamedTuple):
    """Something on a page: its height and what draws it, a function of the
    painter and the box."""
    high: float
    draw: object


class Table:
    """Rows of texts in columns that are the same on all pages. A ``sign`` of
    a row is drawn before its first column."""

    def __init__(self, sheet, columns: list, rows: list, width: float,
                 signs: bool = False):
        self.sheet, self.columns = sheet, columns
        tm = sheet.tm
        self.left = (SIGN_MM + 1.5) * tm if signs else 0.0
        natural = [max([sheet.width_of(column.heading, HEAD, True)] + [
            sheet.width_of(row[n], TEXT, column.bold) for row in rows])
            + 0.3 * tm for n, column in enumerate(columns)]
        room = width - self.left - GAP_MM * tm * (len(columns) - 1)
        self.widths = self._fitted(natural, room)
        # What is left makes the gaps wider, but keeps a row together.
        spare = max(0.0, room - sum(self.widths))
        self.gap = GAP_MM * tm + min(4.0 * tm, spare / max(
            1, len(columns) - 1))
        self.width = self.left + sum(self.widths) \
            + self.gap * (len(columns) - 1)

    def _fitted(self, natural: list, room: float) -> list:
        """The columns that may wrap share what the others leave: those that
        need less than their part get all they need."""
        wraps = [n for n, column in enumerate(self.columns)
                 if column.may_wrap]
        left = room - sum(wide for n, wide in enumerate(natural)
                          if n not in wraps)
        widths = list(natural)
        for done, n in enumerate(sorted(wraps, key=natural.__getitem__)):
            part = max(NARROW_MM * self.sheet.tm, left / (len(wraps) - done))
            widths[n] = min(natural[n], part)
            left -= widths[n]
        return widths

    def _places(self, box: QRectF):
        x = box.left() + self.left
        for column, wide in zip(self.columns, self.widths):
            yield column, QRectF(x, box.top(), wide, box.height())
            x += wide + self.gap

    def _write(self, painter, place, lines, size, column, ink, bold):
        sheet, tm = self.sheet, self.sheet.tm
        high = sheet.line_of(size, bold)
        painter.setPen(QPen(QColor(STAGE_PLOT[ink])))
        painter.setFont(sheet.font(size, bold))
        side = Qt.AlignmentFlag.AlignRight if column.right \
            else Qt.AlignmentFlag.AlignLeft
        for n, line in enumerate(lines):
            painter.drawText(
                QRectF(place.left(), place.top() + PAD_MM * tm + n * high,
                       place.width(), high),
                int(side | Qt.AlignmentFlag.AlignVCenter
                    | Qt.TextFlag.TextDontClip), line)

    def _line(self, painter, box, ink, mm):
        painter.setPen(QPen(QColor(STAGE_PLOT[ink]), mm * self.sheet.mm))
        painter.drawLine(QLineF(box.left(), box.bottom(),
                                box.left() + self.width, box.bottom()))

    def header(self) -> Item:
        def draw(painter, box):
            for column, place in self._places(box):
                self._write(painter, place, [column.heading], HEAD, column,
                            "subtitle", True)
            self._line(painter, box, "ink", 0.25)
        return Item(self.sheet.line_of(HEAD, True)
                    + 2 * PAD_MM * self.sheet.tm, draw)

    def row(self, texts: list, sign=None) -> Item:
        tm = self.sheet.tm
        cells = [self.sheet.wrapped(text, TEXT, column.bold, wide, LINES)[0]
                 for text, column, wide in zip(
                     texts, self.columns, self.widths)]
        high = max(len(lines) for lines in cells) * self.sheet.line_of(
            TEXT, True) + 2 * PAD_MM * tm
        if sign is not None:
            high = max(high, 4.4 * tm)

        def draw(painter, box):
            if sign is not None:
                sign(painter, QRectF(box.left(), box.top(), SIGN_MM * tm,
                                     box.height()))
            for (column, place), lines in zip(self._places(box), cells):
                self._write(painter, place, lines, TEXT, column, "ink",
                            column.bold)
            self._line(painter, box, "grid", 0.2)
        return Item(high, draw)


class PatchPages:
    """The pages for the lamps that ``plot`` (StagePlotRenderer) prints."""

    PAPER = QPageSize.PageSizeId.A4

    def __init__(self, plot, mm: float):
        self.plot = plot
        wide, high = plot.size_mm("A4")
        self.sheet = Sheet(wide * mm, high * mm, mm)
        margin = MARGIN_MM * mm
        self.title = TitleBlock(
            self.sheet, plot.config.plot_title, plot.title,
            QCoreApplication.translate("StagePlot", "{0} · Patch List")
            if plot.patch_list else QCoreApplication.translate(
                "StagePlot", "{0} · Stage Plot"),
            self.sheet.page.width() - 2 * margin, 0, numbered=True)
        self.room = self.sheet.page.adjusted(
            margin, margin + self.title.height, -margin, -margin)
        self.pages = []     # [[(place from the top, Item)]]
        self.foot = []      # the lines at the end of each page

    @property
    def count(self) -> int:
        return len(self.pages)

    # -- what is on them -------------------------------------------------

    def lay_out(self, with_key: bool, with_patch: bool,
                with_notes: bool) -> None:
        """``with_key``: the lamp key had no room on the plot, ``with_notes``:
        it does not have all of the notes."""
        self.pages, self._at = [[]], 0.0
        # What the columns mean: these pages are read without the plot.
        self.foot = self._lines(QCoreApplication.translate(
            "StagePlot", "SR, SL = stage right, stage left of the centre line "
            "(CL), as seen facing the audience. Depth (D) from the front edge. "
            "Height above the stage floor."), ink="subtitle") \
            if with_patch else []
        self.room.setBottom(self.sheet.page.bottom() - MARGIN_MM
                            * self.sheet.mm - sum(
                                line.high for line in self.foot))
        if with_key:
            self._put_key()
        if self.plot.left_out and (with_key or with_patch or with_notes):
            self._put_left_out()
        if with_patch:
            self._put_patch()
        if with_notes:
            self._put_notes()
        self.pages = [page for page in self.pages if page]

    def _put(self, item: Item, needs: float = 0.0) -> bool:
        """The next thing on the page, or on a new one when it has no room
        there together with what it ``needs`` below it. Whether it is a new
        one."""
        new = bool(self.pages[-1]) and \
            self._at + item.high + needs > self.room.height()
        if new:
            self.pages.append([])
            self._at = 0.0
        self.pages[-1].append((self._at, item))
        self._at += item.high
        return new

    def _space(self) -> None:
        if self.pages[-1]:
            self._at += BLOCK_MM * self.sheet.tm

    def _text(self, text: str, size: float, bold: bool = False,
              ink: str = "ink", more: str = "") -> Item:
        """A line. ``more`` stands behind it, not bold."""
        sheet = self.sheet

        def draw(painter, box):
            flags = int(Qt.AlignmentFlag.AlignLeft
                        | Qt.AlignmentFlag.AlignVCenter
                        | Qt.TextFlag.TextDontClip)
            painter.setPen(QPen(QColor(STAGE_PLOT[ink])))
            painter.setFont(sheet.font(size, bold))
            painter.drawText(box, flags, text)
            if more:
                painter.setFont(sheet.font(TEXT))
                painter.drawText(box.adjusted(
                    sheet.width_of(text, size, bold) + 3 * sheet.tm, 0, 0, 0),
                    flags, more)
        return Item(sheet.line_of(size, bold) + 2 * PAD_MM * sheet.tm, draw)

    def _lines(self, text: str, bold: bool = False, ink: str = "ink"
               ) -> list:
        """A text as long as it is."""
        lines, _all = self.sheet.wrapped(text, TEXT, bold, self.room.width(),
                                         100000)
        return [self._text(line, TEXT, bold, ink) for line in lines]

    def _put_table(self, heading: str, more: str, notes: list, table: Table,
                   rows: list) -> None:
        """The heading, the notes, the columns and at least the first row stay
        together; on each further page heading and columns come again."""
        header = table.header()
        self._space()
        below = [*notes, header, rows[0]]
        self._put(self._text(heading, HEADING, True, more=more), min(
            sum(item.high for item in below), 0.6 * self.room.height()))
        for note in notes:
            self._put(note, header.high + rows[0].high
                      if note is notes[-1] else 0.0)
        self._put(header, rows[0].high)
        self._put_rows(rows, [self._again(heading), header])

    def _again(self, heading: str) -> Item:
        return self._text(QCoreApplication.translate(
            "StagePlot", "{0} (continued)").format(heading), HEADING, True)

    def _put_rows(self, rows: list, again: list) -> None:
        """``again`` is what each further page of them begins with."""
        for row in rows:
            if self._at + row.high > self.room.height():
                self.pages.append([])
                self._at = 0.0
                for item in again:
                    self._put(item)
            self._put(row)

    def _put_key(self) -> None:
        config = self.plot.config
        kinds = lamp_types(config, self.plot.fixtures())
        columns = [Column(QCoreApplication.translate("StagePlot", "Model"),
                          True),
                   Column(QCoreApplication.translate("StagePlot", "Mode"),
                          True),
                   Column(QCoreApplication.translate("StagePlot", "Each lamp"),
                          True),
                   Column(QCoreApplication.translate("StagePlot", "Lamps"),
                          right=True, bold=True)]
        rows = []
        for kind in kinds:
            mode, *more = lamp_details(kind.sample)
            rows.append([kind.sample.called,
                         mode, " · ".join(more), str(len(kind.lamps))])
        table = Table(self.sheet, columns, rows, self.room.width(), True)

        def sign(kind):
            lamp = plot_lamps.lamp_of(config, kind.sample.fixture)
            code = self.plot.codes.of(kind.sample.fixture)
            return lambda painter, box: plot_lamps.draw_type(
                painter, self.sheet, box, lamp, code)
        self._put_table(
            QCoreApplication.translate("StagePlot", "Lamp types"), "", [],
            table, [table.row(texts, sign(kind))
                    for texts, kind in zip(rows, kinds)])

    def _put_left_out(self) -> None:
        """The names the plot had no room for: those of trusses first, they
        have the heights."""
        texts = [text for _thing, text in sorted(
            self.plot.left_out, key=lambda item: not is_truss(
                getattr(item[0], "kind", "")))]
        lines = self._lines("; ".join(texts))
        heading = QCoreApplication.translate(
            "StagePlot", "Not named on the plot")
        self._space()
        self._put(self._text(heading, HEADING, True), lines[0].high)
        self._put_rows(lines, [self._again(heading)])

    def _cells(self, lamp, marked: set) -> list:
        config, fixture = self.plot.config, lamp.fixture
        side, x = side_of(fixture.x), f"{abs(round(fixture.x, 2)):g} m"
        depth = fixture.y + float(config.stage_height or 6.0) / 2
        address = f"U{lamp.row['universe']}.{lamp.first}"
        if lamp.last > lamp.first:
            address += f"-{lamp.last}"
        return [
            address + (" !" if id(fixture) in marked else ""),
            str(lamp.row["number"]), lamp.name,
            lamp.called, lamp.mode or "?",
            ("?" if lamp.channels is None else str(lamp.channels))
            + ("" if lamp.mode_in_file else " *"),
            ", ".join(map(tidy, fixture.groups)), hangs_on(config, fixture),
            f"{round(lamp.row['z'], 2) + 0.0:g} m",
            f"{side} {x}" if side else QCoreApplication.translate(
                "StagePlot", "CL"),
            f"{round(depth, 2) + 0.0:g} m"]

    def _put_patch(self) -> None:
        columns = [
            Column(QCoreApplication.translate("StagePlot", "Address"),
                   bold=True),
            Column("#", right=True, bold=True),
            Column(QCoreApplication.translate("StagePlot", "Name"), True),
            Column(QCoreApplication.translate("StagePlot", "Model"), True),
            Column(QCoreApplication.translate("StagePlot", "Mode"), True),
            Column(QCoreApplication.translate("StagePlot", "Ch"), right=True),
            Column(QCoreApplication.translate("StagePlot", "Groups"), True),
            Column(QCoreApplication.translate("StagePlot", "Truss or layer"),
                   True),
            Column(QCoreApplication.translate("StagePlot", "Height"),
                   right=True),
            Column(QCoreApplication.translate("StagePlot", "Side"),
                   right=True),
            Column(QCoreApplication.translate("StagePlot", "Depth"),
                   right=True)]
        universes = patch_list(self.plot.config, self.plot.fixtures())
        cells = []
        for universe in universes:
            marked = {id(lamp.fixture) for lamps in (
                universe.beyond, *(shared.lamps for shared in universe.twice))
                for lamp in lamps}
            cells.append([self._cells(lamp, marked)
                          for lamp in universe.lamps])
        # Without numbers, or without trusses and layers, no empty column.
        used = [n for n in range(len(columns))
                if any(row[n] for rows in cells for row in rows)]
        cells = [[[row[n] for n in used] for row in rows] for rows in cells]
        table = Table(self.sheet, [columns[n] for n in used], sum(cells, []),
                      self.room.width())
        for universe, rows in zip(universes, cells):
            heading = QCoreApplication.translate(
                "StagePlot", "Universe {0}").format(universe.universe)
            if universe.name and universe.name not in (
                    heading, f"Universe {universe.universe}"):
                heading += f" · {universe.name}"
            taken = QCoreApplication.translate(
                "StagePlot", "{0} of 512 channels used").format(universe.used)
            self._put_table(
                self.sheet.metrics(HEADING, True).elidedText(
                    heading, Qt.TextElideMode.ElideRight,
                    0.6 * self.room.width()),
                f"{taken} · {self.plot.amount(universe.lamps, [])}",
                self._warnings(universe), table,
                [table.row(texts) for texts in rows])
        self._put_total(universes)

    def _warnings(self, universe) -> list:
        """What the venue has to know before it patches this universe."""
        shown = set(map(id, self.plot.fixtures()))

        def named(lamps):
            names = [lamp.name if id(lamp.fixture) in shown
                     else QCoreApplication.translate(
                         "StagePlot", "{0} (not shown)").format(lamp.name)
                     for lamp in lamps]
            if len(names) > NAMES:
                names[NAMES - 1:] = [QCoreApplication.translate(
                    "StagePlot", "and {0} more").format(
                        len(names) - NAMES + 1)]
            return ", ".join(names)

        found = []
        for shared in universe.twice:
            address = f"U{universe.universe}.{shared.first}"
            if shared.last > shared.first:
                address += f"-{shared.last}"
            found += self._lines(QCoreApplication.translate(
                "StagePlot", "! Used more than once: {0} by {1}").format(
                    address, named(shared.lamps)), True)
        if universe.beyond:
            found += self._lines(QCoreApplication.translate(
                "StagePlot", "! Past channel 512: {0}").format(
                    named(universe.beyond)), True)
        guessed = [lamp for lamp in universe.lamps if not lamp.mode_in_file]
        if guessed:
            found += self._lines(QCoreApplication.translate(
                "StagePlot", "* No fixture file, or not with this mode: the "
                "channels are those of the project"))
        return found

    def _sums(self, lamps: list, *whats) -> list:
        """"Power 200 W (not known: 1 lamp)" for each of ``whats``, as far as
        anything is known of it."""
        parts = []
        for what in whats:
            text = {
                "channels": QCoreApplication.translate(
                    "StagePlot", "{0} channels"),
                "watts": QCoreApplication.translate(
                    "StagePlot", "Power {0} W"),
                "kilos": QCoreApplication.translate(
                    "StagePlot", "Weight {0} kg")}[what]
            found = total(lamps, what)
            if found.unknown == len(lamps):
                continue
            text = text.format(amount(found.value))
            parts.append(text if not found.unknown
                         else QCoreApplication.translate(
                             "StagePlot", "{0} (not known: {1})").format(
                                 text, self.plot.amount(
                                     [None] * found.unknown, [])))
        return parts

    def _put_total(self, universes: list) -> None:
        lamps = sum((universe.lamps for universe in universes), [])
        self._space()
        lines = self._lines(" · ".join([
            self.plot.amount(lamps, []), (
                QCoreApplication.translate("StagePlot", "{0} universe")
                if len(universes) == 1 else QCoreApplication.translate(
                    "StagePlot", "{0} universes")).format(len(universes)),
            *self._sums(lamps, "channels", "watts", "kilos")]))
        self._put(self._text(QCoreApplication.translate(
            "StagePlot", "Total"), HEADING, True), sum(
                line.high for line in lines))
        for line in lines:
            self._put(line)
        self._put_trusses(lamps)

    def _put_trusses(self, lamps: list) -> None:
        """What hangs on each truss: a rigger asks for that, not for the sum
        of all."""
        trusses = by_truss(self.plot.config, lamps)
        if trusses[0][0] is None:
            return      # nothing hangs
        rows = []
        for truss, there in trusses:
            name = QCoreApplication.translate(
                "StagePlot", "Not on a truss") if truss is None \
                else tidy(truss.label) or CATALOG[truss.kind].label
            rows.append(self._lines(f"{name}: " + " · ".join([
                self.plot.amount(there, []),
                *self._sums(there, "kilos", "watts")])))
        heading = QCoreApplication.translate("StagePlot", "On each truss")
        self._space()
        self._put(self._text(
            heading, HEADING, True, more=QCoreApplication.translate(
                "StagePlot", "the lamps alone, without truss, clamps and "
                "cables")), sum(line.high for line in rows[0]))
        self._put_rows(sum(rows, []), [self._again(heading)])

    def _put_notes(self) -> None:
        lines = self._lines(self.plot.config.plot_title.notes)
        heading = QCoreApplication.translate("StagePlot", "Notes")
        self._space()
        self._put(self._text(heading, HEADING, True), lines[0].high)
        self._put_rows(lines, [self._again(heading)])

    # -- drawing ---------------------------------------------------------

    def draw(self, painter, page: int) -> None:
        """Page ``page`` of these, counted from 0. The plot is page 1."""
        sheet = self.sheet
        painter.fillRect(sheet.page, QColor(STAGE_PLOT["paper"]))
        margin = MARGIN_MM * sheet.mm
        facts, missing = self.title.draw(
            painter, margin, margin, f"{page + 2} / {self.count + 1}")
        self.plot.draw_patch_facts(painter, sheet, facts, missing,
                                   self.title.dated)
        at = self.room.bottom()
        for line in self.foot:
            line.draw(painter, QRectF(self.room.left(), at,
                                      self.room.width(), line.high))
            at += line.high
        for at, item in self.pages[page]:
            item.draw(painter, QRectF(
                self.room.left(), self.room.top() + at, self.room.width(),
                item.high))
