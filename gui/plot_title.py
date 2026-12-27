"""The title block at the top of each printed page: what the user wrote about
the project (``PlotTitle`` in config/models.py), only the fields with something
in them, and the name of the file. It is as high as its texts are long; what is
too long for its rows ends in "…", and nothing lies on anything."""

from PyQt6.QtCore import QCoreApplication, QLineF, QRectF, Qt
from PyQt6.QtGui import QColor, QPen

from gui.theme_tokens import STAGE_PLOT
from utils.patch_list import tidy

#: All in tm (``Sheet``). The height without the rows of the user, a row of
#: them, and the sizes of the texts.
TITLE_MM, ROW_MM = 14.0, 4.2
TITLE, SMALL = 4.5, 2.6
#: So many rows a single entry may take, and the notes on the plot when the
#: whole of them is on a later page, or nowhere else.
ENTRY_ROWS, NOTE_ROWS, ALL_NOTE_ROWS = 2, 3, 8
SPACE = "    "


class TitleBlock:
    """``heading`` is the text of the page with {0} for its title, ``file``
    the name of the project. ``note_rows`` 0 leaves the notes out,
    ``notes_cut`` says that there are more than it shows; ``more_later``:
    all of them are on the last page then."""

    def __init__(self, sheet, info, file: str, heading: str, width: float,
                 note_rows: int, more_later: bool = False):
        self.sheet, self.width = sheet, width
        show = tidy(info.show)
        self.heading = heading.format(show or file)
        contact = ", ".join(filter(None, map(tidy, (info.name,
                                                    info.contact))))
        entries = [text.format(value) for text, value in (
            (QCoreApplication.translate("StagePlot", "Venue: {0}"),
             tidy(info.venue)),
            (QCoreApplication.translate("StagePlot", "Contact: {0}"),
             contact),
            (QCoreApplication.translate("StagePlot", "Version: {0}"),
             tidy(info.version)),
            (QCoreApplication.translate("StagePlot", "File: {0}"),
             file if show else "")) if value]
        self.rows = []
        for entry in entries:
            longer = f"{self.rows[-1]}{SPACE}{entry}" if self.rows else entry
            if self.rows and self._fits(longer):
                self.rows[-1] = longer
            else:
                self.rows += self._wrapped(entry, ENTRY_ROWS)[0]
        self.notes_cut = False
        if note_rows and info.notes.strip():
            self.notes_cut = self._add_notes(
                info.notes, note_rows, more_later)
        self.height = (TITLE_MM + ROW_MM * len(self.rows)) * sheet.tm

    def _fits(self, text: str) -> bool:
        return self.sheet.width_of(text, SMALL) <= self.width

    def _wrapped(self, text: str, most: int) -> tuple:
        return self.sheet.wrapped(text, SMALL, False, self.width, most)

    def _add_notes(self, notes: str, most: int, more_later: bool) -> bool:
        text = QCoreApplication.translate("StagePlot", "Notes: {0}")
        rows, all_there = self._wrapped(text.format(notes.strip()), most)
        if not all_there:       # short lines share a row
            joined = " · ".join(filter(None, map(tidy, notes.splitlines())))
            rows, all_there = self._wrapped(text.format(joined), most)
            if not all_there and more_later:
                text = QCoreApplication.translate(
                    "StagePlot", "Notes (all of them on the last page): {0}")
                rows, _all = self._wrapped(text.format(joined), most)
        self.rows += rows
        return not all_there

    def draw(self, painter, left: float, top: float, page: str = "") -> QRectF:
        """``page`` is "2 / 4". Returns the free row below the title."""
        sheet, tm = self.sheet, self.sheet.tm
        middle = int(Qt.AlignmentFlag.AlignLeft
                     | Qt.AlignmentFlag.AlignVCenter
                     | Qt.TextFlag.TextDontClip)

        def write(row, text, size, bold, ink):
            painter.setPen(QPen(QColor(STAGE_PLOT[ink])))
            painter.setFont(sheet.font(size, bold))
            painter.drawText(row, middle, text)

        wide = sheet.width_of(page, TITLE, True) if page else 0.0
        if page:
            write(QRectF(left + self.width - wide, top, wide, 6 * tm), page,
                  TITLE, True, "ink")
            wide += 4 * tm
        write(QRectF(left, top, self.width - wide, 6 * tm),
              sheet.metrics(TITLE, True).elidedText(
                  self.heading, Qt.TextElideMode.ElideMiddle,
                  self.width - wide), TITLE, True, "ink")
        at = top + 12.0 * tm
        for text in self.rows:
            write(QRectF(left, at, self.width, ROW_MM * tm), text, SMALL,
                  False, "ink")
            at += ROW_MM * tm
        painter.setPen(QPen(QColor(STAGE_PLOT["gray"]), 0.2 * sheet.mm))
        line = top + self.height - 1.5 * tm
        painter.drawLine(QLineF(left, line, left + self.width, line))
        return QRectF(left, top + 6.8 * tm, self.width, 5 * tm)
