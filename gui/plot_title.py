"""The title block at the top of each printed page: what the user wrote about
the project (``PlotTitle`` in config/models.py), only the fields with something
in them, and the name of the file.

At the left stand the heading, the facts of the page and what it leaves out,
each in its row. Version with date, contact, venue and file stand beside them
at the right, where a short one costs the drawing nothing. What is too long
for that, and the notes, get rows of their own below, over the whole width.
What is too long for its rows ends in "…", and nothing lies on anything."""

import datetime
from typing import NamedTuple

from PyQt6.QtCore import QCoreApplication, QLineF, QRectF, Qt
from PyQt6.QtGui import QColor, QPen

from gui.theme_tokens import STAGE_PLOT
from utils.patch_list import tidy

#: All in tm (``Sheet``). The sizes of the texts, and how high the rows are at
#: least: the heading, the two below it, those of the user. Then the end with
#: the line.
TITLE, FACT, SMALL = 4.5, 2.8, 2.6
TITLE_MM, FACT_MM, ROW_MM, END_MM = 5.8, 3.4, 4.2, 1.4
#: What the left side always keeps, the rows beside it, and how high they are.
LEFT_MM, BESIDE_ROWS, BESIDE_MM = 165.0, 3, 3.95
#: So many rows a single entry may take, and the notes on the plot when the
#: whole of them is on a later page, or nowhere else.
ENTRY_ROWS, NOTE_ROWS, ALL_NOTE_ROWS = 2, 3, 8
#: Between two entries of a row, and between the two sides.
APART_MM, GAP_MM = 5.0, 6.0


class Piece(NamedTuple):
    """A text of the block, from its left top."""
    x: float
    y: float
    text: str
    bold: bool


class Entry(NamedTuple):
    """"Contact:" and who that is. ``bold``: it is what is looked for."""
    label: str
    value: str
    bold: bool


class TitleBlock:
    """``heading`` is the text of the page with {0} for its title, ``file``
    the name of the project. ``note_rows`` 0 leaves the notes out,
    ``notes_cut`` says that there are more than it shows; ``more_later``:
    all of them are on the last page then. ``numbered``: there will be a page
    number. ``dated``: the date is in it, beside the version."""

    def __init__(self, sheet, info, file: str, heading: str, width: float,
                 note_rows: int, more_later: bool = False,
                 numbered: bool = False):
        self.sheet, self.width = sheet, width
        self._title = max(TITLE_MM * sheet.tm, sheet.line_of(TITLE, True))
        self._fact = max(FACT_MM * sheet.tm, 0.97 * sheet.line_of(FACT, True))
        show, version = tidy(info.show), tidy(info.version)
        self.heading = heading.format(show or file)
        contact = ", ".join(filter(None, map(tidy, (info.name,
                                                    info.contact))))
        self.dated = bool(version)
        if version:
            version += f" · {datetime.date.today().isoformat()}"
        entries = [Entry(*entry) for entry in (
            (QCoreApplication.translate("StagePlot", "Version:"), version,
             True),
            (QCoreApplication.translate("StagePlot", "Contact:"), contact,
             True),
            (QCoreApplication.translate("StagePlot", "Venue:"),
             tidy(info.venue), False),
            (QCoreApplication.translate("StagePlot", "File:"),
             file if show else "", False)) if entry[1]]
        self._number = sheet.width_of("88 / 88", TITLE, True) \
            + 4 * sheet.tm if numbered else 0.0
        # In a large font it reaches down to the second row.
        self._numbered_rows = 1 if self._title <= TITLE_MM * sheet.tm else 2
        self.pieces, self.left = [], width
        self._below(self._beside(entries))
        self.notes_cut = False
        if note_rows and info.notes.strip():
            self.notes_cut = self._add_notes(
                info.notes, note_rows, more_later)
        self.height = self._row() + END_MM * sheet.tm

    def _label(self, entry: Entry) -> float:
        """The width of the label with the space behind it."""
        return self.sheet.width_of(f"{entry.label} ", SMALL)

    def _wide(self, entry: Entry) -> float:
        return self._label(entry) + self.sheet.width_of(
            entry.value, SMALL, entry.bold)

    def _put(self, entry: Entry, x: float, y: float) -> None:
        self.pieces += [Piece(x, y, entry.label, False),
                        Piece(x + self._label(entry), y, entry.value,
                              entry.bold)]

    def _beside(self, entries: list) -> list:
        """The entries that have room at the right, each in a row of its own
        while there are any. Returns the others."""
        tm = self.sheet.tm
        rows, others = [], []

        def taken(n):       # by the page number
            return self._number if n < self._numbered_rows else 0.0

        def most(n):
            return self.width - (LEFT_MM + GAP_MM) * tm - taken(n)

        for entry in entries:
            wide = self._wide(entry)
            if len(rows) < BESIDE_ROWS and wide <= most(len(rows)):
                rows.append([[entry], wide])
                continue
            for n, row in enumerate(rows):
                longer = row[1] + APART_MM * tm + wide
                if longer <= most(n):
                    row[0].append(entry)
                    row[1] = longer
                    break
            else:
                others.append(entry)
        if rows:
            left = self.width - max(
                wide + taken(n) for n, (_entries, wide) in enumerate(rows))
            for n, (row, _wide) in enumerate(rows):
                x = left
                for entry in row:
                    self._put(entry, x, (0.4 + n * BESIDE_MM) * tm)
                    x += self._wide(entry) + APART_MM * tm
            self.left = left - GAP_MM * tm
        return others

    def _row(self) -> float:
        """The top of the next row below."""
        return self._title + 2 * self._fact \
            + ROW_MM * self._rows * self.sheet.tm

    def _below(self, entries: list) -> None:
        """The entries that share the rows over the whole width."""
        self._rows, x = 0, self.width
        for entry in entries:
            wide = self._wide(entry)
            if self._rows and x + wide <= self.width:
                self._rows -= 1
                self._put(entry, x, self._row())
            else:
                x = 0.0
                room = self.width - self._label(entry)
                lines = [entry.value] if wide <= self.width \
                    else self.sheet.wrapped(entry.value, SMALL, entry.bold,
                                            room, ENTRY_ROWS)[0]
                self.pieces.append(Piece(0.0, self._row(), entry.label,
                                         False))
                for line in lines[:-1]:
                    self.pieces.append(Piece(
                        self._label(entry), self._row(), line, entry.bold))
                    self._rows += 1
                self.pieces.append(Piece(
                    self._label(entry), self._row(), lines[-1], entry.bold))
                if len(lines) > 1:      # nothing behind the end of a long one
                    x = self.width
            self._rows += 1
            x += wide + APART_MM * self.sheet.tm

    def _wrapped(self, text: str, most: int) -> tuple:
        return self.sheet.wrapped(text, SMALL, False, self.width, most)

    def _add_notes(self, notes: str, most: int, more_later: bool) -> bool:
        """Short lines share a row: each one is taken from the drawing."""
        text = QCoreApplication.translate("StagePlot", "Notes: {0}")
        joined = " · ".join(filter(None, map(tidy, notes.splitlines())))
        rows, all_there = self._wrapped(text.format(joined), most)
        if not all_there and more_later:
            text = QCoreApplication.translate(
                "StagePlot", "Notes (all of them on the last page): {0}")
            rows, _all = self._wrapped(text.format(joined), most)
        for row in rows:
            self.pieces.append(Piece(0.0, self._row(), row, False))
            self._rows += 1
        return not all_there

    def draw(self, painter, left: float, top: float, page: str = "") -> tuple:
        """``page`` is "2 / 4". Returns the two free rows below the heading:
        for the facts, and for what is not on the page."""
        sheet, tm = self.sheet, self.sheet.tm
        middle = int(Qt.AlignmentFlag.AlignLeft
                     | Qt.AlignmentFlag.AlignVCenter
                     | Qt.TextFlag.TextDontClip)

        def write(row, text, size, bold):
            painter.setPen(QPen(QColor(STAGE_PLOT["ink"])))
            painter.setFont(sheet.font(size, bold))
            painter.drawText(row, middle, text)

        wide = sheet.width_of(page, TITLE, True) if page else 0.0
        if page:
            write(QRectF(left + self.width - wide, top, wide, self._title),
                  page, TITLE, True)
        room = min(self.left, self.width - self._number)
        write(QRectF(left, top, room, self._title),
              sheet.metrics(TITLE, True).elidedText(
                  self.heading, Qt.TextElideMode.ElideMiddle, room),
              TITLE, True)
        for x, y, text, bold in self.pieces:
            write(QRectF(left + x, top + y, self.width - x, ROW_MM * tm),
                  text, SMALL, bold)
        painter.setPen(QPen(QColor(STAGE_PLOT["gray"]), 0.2 * sheet.mm))
        line = top + self.height - 0.9 * tm
        painter.drawLine(QLineF(left, line, left + self.width, line))
        return tuple(QRectF(left, top + self._title + n * self._fact,
                            self.left, self._fact) for n in range(2))
