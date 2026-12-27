"""The legend of the printed plot: a column at the right of the page, or
several when the lists are long, on an upright page also below the drawing. It
never leaves its place: a name that is too
long is shortened in its middle and keeps its number and its count, and what
does not fit into the columns is counted ("and 12 more")."""

from typing import NamedTuple

from PyQt6.QtCore import QCoreApplication, QRectF, Qt
from PyQt6.QtGui import QColor, QPen

from gui.theme_tokens import STAGE_PLOT

#: All of it in tm (``Sheet``). A column is as wide as its texts, within
#: these: the scale bar has to fit, a name is shortened (NAMES_MM), what
#: explains a sign is not.
ROW_MM, WIDTH_MM, NAMES_MM, WIDEST_MM, SPACE_MM = 4.7, 46.0, 54.0, 76.0, 5.0
#: Between two sections, in rows.
GAP = 0.45
HEADING, TEXT = 3.0, 2.5
#: The room for a sign at the start of a row.
SIGN_MM = 6.0


class Row(NamedTuple):
    """``name`` may be shortened, ``rest`` never. ``sign(painter, box)``
    draws what the row explains. ``below`` is (name, rest) of a second line
    that stays with the first."""
    name: str
    rest: str = ""
    sign: object = None
    below: tuple = ()

    @property
    def high(self) -> int:
        """In rows."""
        return 2 if self.below else 1


class Section(NamedTuple):
    """``may_end``: a long list may end in "and 12 more"."""
    heading: str
    rows: list
    may_end: bool = True


def more(count: int) -> str:
    return QCoreApplication.translate(
        "StagePlot", "and {0} more").format(count)


def flow(sections, rows: float) -> list:
    """The columns for these sections, each ``rows`` high: lists of (place
    from the top, heading or Row). No heading is the last of a column."""
    columns, at = [[]], 0.0
    for section in sections:
        if at:
            at += GAP
        for n, row in enumerate((section.heading, *section.rows)):
            high = row.high if n else 1
            needs = high if n or not section.rows \
                else 1 + section.rows[0].high
            if at + needs > rows + 1e-6 and columns[-1]:
                columns.append([])
                at = 0.0
            columns[-1].append((at, row))
            at += high
    return columns


def shortened(sections, rows: float, most: int) -> list:
    """The sections, cut until ``most`` columns are enough: always the
    longest list by one more row, so that every section stays."""
    sections = [section for section in sections if section.rows]
    left = [len(section.rows) for section in sections]
    while True:
        cut = [section if count == len(section.rows) else section._replace(
            rows=section.rows[:count] + [Row("", more(
                len(section.rows) - count))])
            for section, count in zip(sections, left)]
        if len(flow(cut, rows)) <= most:
            return cut
        long = max((n for n, section in enumerate(sections)
                    if section.may_end), key=left.__getitem__, default=None)
        if long is None or left[long] <= 0:
            return cut
        # The row for the rest takes one, too.
        left[long] -= 2 if left[long] == len(sections[long].rows) \
            and left[long] > 1 else 1


class Legend:
    """The legend of a page, laid out. As many columns as it needs, together
    at most ``most`` wide, but always one: beside the drawing ``height`` high,
    or with ``below`` as low as they can be, up to ``height``. The scale bar
    has its place ``foot`` below the last one, or beside them. ``cut``: a list
    does not have all its rows."""

    def __init__(self, sheet, sections, height: float, most: float,
                 foot: float = 0.0, below: bool = False):
        self.sheet = sheet
        tm = sheet.tm
        self._row = max(ROW_MM * tm, sheet.line_of(HEADING, True))
        wide = WIDTH_MM * tm
        for section in sections:
            most_wide = (NAMES_MM if section.may_end else WIDEST_MM) * tm
            for row in section.rows:
                for text in (row.name + row.rest, "".join(row.below)):
                    wide = max(wide, min(most_wide, sheet.width_of(
                        text, TEXT) + 0.5 * tm
                        + ((SIGN_MM + 1.0) * tm if row.sign else 0)))
        self._column = wide
        self._next = self._column + SPACE_MM * tm
        most = max(1, int((most + SPACE_MM * tm) / self._next))
        rows = max(1.0, (height - foot) / self._row)
        if below:
            rows = self._lowest(sections, rows, most, foot / self._row)
        kept = shortened(sections, rows, most)
        self.columns = flow(kept, rows)[:most]
        given = {id(row) for section in sections for row in section.rows}
        self.cut = any(id(row) not in given    # "and 12 more"
                       for section in kept for row in section.rows)
        self.width = max(1, len(self.columns)) * self._next - SPACE_MM * tm
        self.height = height
        self.bar = QRectF(0, height - foot, self._column, foot)
        if below:
            beside = len(self.columns) < most
            self.height = max([foot] + [
                self._high(column) + (foot if not beside
                                      and column is self.columns[-1] else 0)
                for column in self.columns])
            self.bar = QRectF(
                (len(self.columns) - (not beside)) * self._next,
                self.height - foot, self._column, foot)

    def _high(self, column) -> float:
        at, last = column[-1]
        return (at + (last.high if isinstance(last, Row) else 1)) * self._row

    @staticmethod
    def _lowest(sections, rows: float, most: int, foot: float) -> float:
        """How many rows the columns have to have so that all of it is as low
        as it can be."""
        best = rows, float("inf")
        for tried in range(3, int(rows) + 1):
            columns = flow([s for s in sections if s.rows], tried)
            if len(columns) > most:
                continue
            at, last = columns[-1][-1]
            high = max(tried, at + (last.high if isinstance(last, Row) else 1)
                       + foot if len(columns) == most else foot)
            if high < best[1]:
                best = tried, high
        return best[0]

    def leave_out(self, row: Row) -> None:
        """A row that has its room, for what only shows when all is drawn,
        and is not needed. Those below it move up."""
        for column in self.columns:
            for n, (_at, there) in enumerate(column):
                if there is row:
                    column[n:] = [(at - row.high, later)
                                  for at, later in column[n + 1:]]
                    return

    def draw(self, painter, box: QRectF) -> None:
        for n, column in enumerate(self.columns):
            left = box.left() + n * self._next
            for at, row in column:
                place = QRectF(left, box.top() + at * self._row,
                               self._column, self._row)
                if isinstance(row, Row):
                    self._draw_row(painter, row, place)
                else:
                    self._write(painter, place, row, HEADING, True, "ink")

    def _draw_row(self, painter, row: Row, place: QRectF) -> None:
        if row.sign is not None:
            wide = SIGN_MM * self.sheet.tm
            row.sign(painter, QRectF(place.left(), place.top(), wide,
                                     place.height()))
            place.setLeft(place.left() + wide + self.sheet.tm)
        for name, rest in filter(None, ((row.name, row.rest), row.below)):
            self._write(painter, place, self.fitted(name, rest, place.width()),
                        TEXT, False, "legend_text")
            # The second line belongs to the first.
            place.translate(0, 0.86 * self._row)

    def fitted(self, name: str, rest: str, width: float) -> str:
        fits = self.sheet.metrics(TEXT)
        # A hair less, else Qt cuts a text of just this width.
        width -= 0.2 * self.sheet.tm
        rest = fits.elidedText(rest, Qt.TextElideMode.ElideRight, width)
        room = width - fits.horizontalAdvance(rest)
        return fits.elidedText(
            name, Qt.TextElideMode.ElideMiddle, max(0.0, room)) + rest

    def _write(self, painter, place, text, size, bold, ink) -> None:
        painter.setPen(QPen(QColor(STAGE_PLOT[ink]), 0.2 * self.sheet.mm))
        painter.setFont(self.sheet.font(size, bold))
        painter.drawText(place, int(Qt.AlignmentFlag.AlignLeft
                                    | Qt.AlignmentFlag.AlignVCenter), text)
