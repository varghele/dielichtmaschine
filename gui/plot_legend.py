"""The legend of the printed plot: a column at the right of the page, or
several when the lists are long. It never leaves its place: a name that is too
long is shortened in its middle and keeps its number and its count, and what
does not fit into the columns is counted ("and 12 more")."""

from typing import NamedTuple, Optional

from PyQt6.QtCore import QCoreApplication, QRectF, Qt
from PyQt6.QtGui import QColor, QFontMetricsF, QPen

from gui.theme_tokens import STAGE_PLOT

ROW_MM, WIDTH_MM, SPACE_MM = 4.6, 54.0, 5.0
#: Between two sections, in rows.
GAP = 0.45
HEADING, TEXT = 2.8, 2.3
#: The room for a sign at the start of a row.
SIGN_MM = 6.0


class Row(NamedTuple):
    """``name`` may be shortened, ``rest`` never. ``sign(painter, box)``
    draws what the row explains."""
    name: str
    rest: str = ""
    sign: object = None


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
            needs = 2 if n == 0 and section.rows else 1
            if at + needs > rows + 1e-6 and columns[-1]:
                columns.append([])
                at = 0.0
            columns[-1].append((at, row))
            at += 1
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
    """The legend of a page, laid out: ``height`` is what it has. As many
    columns as it needs, at most ``most``."""

    def __init__(self, sheet, sections, height: float, most: int):
        self.sheet = sheet
        rows = max(1.0, height / (ROW_MM * sheet.mm))
        self.columns = flow(shortened(sections, rows, most), rows)[:most]
        count = max(1, len(self.columns))
        self.width = (count * WIDTH_MM + (count - 1) * SPACE_MM) * sheet.mm

    def draw(self, painter, box: QRectF) -> None:
        mm = self.sheet.mm
        for n, column in enumerate(self.columns):
            left = box.left() + n * (WIDTH_MM + SPACE_MM) * mm
            for at, row in column:
                place = QRectF(left, box.top() + at * ROW_MM * mm,
                               WIDTH_MM * mm, ROW_MM * mm)
                if isinstance(row, Row):
                    self._draw_row(painter, row, place)
                else:
                    self._write(painter, place, row, HEADING, True, "ink")

    def _draw_row(self, painter, row: Row, place: QRectF) -> None:
        if row.sign is not None:
            wide = SIGN_MM * self.sheet.mm
            row.sign(painter, QRectF(place.left(), place.top(), wide,
                                     place.height()))
            place.setLeft(place.left() + wide + self.sheet.mm)
        self._write(painter, place, self.fitted(row, place.width()), TEXT,
                    False, "legend_text")

    def fitted(self, row: Row, width: float) -> str:
        fits = QFontMetricsF(self.sheet.font(TEXT))
        # A hair less, else Qt cuts a text of just this width.
        room = width - fits.horizontalAdvance(row.rest) - 0.2 * self.sheet.mm
        return fits.elidedText(
            row.name, Qt.TextElideMode.ElideMiddle, max(0.0, room)) + row.rest

    def _write(self, painter, place, text, size, bold, ink) -> None:
        painter.setPen(QPen(QColor(STAGE_PLOT[ink]), 0.2 * self.sheet.mm))
        painter.setFont(self.sheet.font(size, bold))
        painter.drawText(place, int(Qt.AlignmentFlag.AlignLeft
                                    | Qt.AlignmentFlag.AlignVCenter), text)
