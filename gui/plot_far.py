"""What stands too far in the house for the printed plot, at its lower edge:
below a broken line, not to scale, its place across and its distance true.

It takes its height from the drawing, so it is as flat as it can be: AUDIENCE,
which always needs its row in front of the stage, stands in the same one. While
they have room beside each other, each thing is a box as wide as it is with
its text beside it. Else all of them are numbered boxes in one row, those at
the same place one box, with a list below: that needs little more room for
twelve things than for three.
"""

from typing import NamedTuple

from PyQt6.QtCore import QCoreApplication, QPointF, QRectF
from PyQt6.QtGui import QPolygonF

from gui import plot_lamps
from gui.plot_sheet import side_of
from utils.patch_list import tidy
from utils.stage_element_catalog import CATALOG

#: All in tm (``Sheet``): the room for the broken line, where it is in that,
#: a row, a box in it, and what two things in a row are apart.
BREAK_MM, LINE_MM, ROW_MM, BOX_MM, APART_MM = 3.2, 1.5, 3.8, 3.2, 2.0
#: The sizes of the texts, and of AUDIENCE.
TEXT, SIDE = 2.3, 3.0


def metres(value: float) -> str:
    """4 m, 2.6 m, 3.25 m."""
    return f"{round(value, 2) + 0.0:g} m"


class Box(NamedTuple):
    """``place`` is from the left of the page and the top of the strip."""
    place: QRectF
    elements: list
    number: str


class Text(NamedTuple):
    place: QRectF
    text: str


class Strip:
    """The things ``far`` (the nearest first) at the lower edge of ``area``,
    ``front`` metres is the front edge. ``middle_x`` is the centre line on the
    page. Without any it has no height, and no place for the text
    ``audience``, which stands as near to the centre line as it can."""

    def __init__(self, sheet, far: list, widths: list, front: float,
                 middle_x: float, area: QRectF, audience: str):
        self.sheet, self.area = sheet, area
        self._wide = sheet.width_of(audience, SIDE, True) + 2 * sheet.tm
        self.audience = None
        self._things = list(zip(far, widths))
        self._front, self._middle = front, middle_x
        self.boxes, self.texts, self.height = [], [], 0.0
        if far and not self._beside():
            self._numbered()

    def _name(self, element) -> str:
        spec = CATALOG.get(element.kind)
        return self.sheet.shortened(
            tidy(element.label) or (spec.label if spec else element.kind),
            TEXT, False, plot_lamps.LONG_MM * self.sheet.tm)

    def _x(self, element) -> float:
        return self._middle + element.x * self.sheet.metre

    def _box(self, x: float, wide: float, down: float = 0.0) -> QRectF:
        tm = self.sheet.tm
        return QRectF(x - wide / 2, (BREAK_MM + down) * tm, wide,
                      BOX_MM * tm)

    def _line(self, left: float, text: str, down: float = 0.0) -> QRectF:
        sheet, tm = self.sheet, self.sheet.tm
        high = sheet.line_of(TEXT)
        return QRectF(left, (BREAK_MM + down + BOX_MM / 2) * tm - high / 2,
                      sheet.width_of(text, TEXT) + 0.6 * tm, high)

    def _place_audience(self, taken: list, down: float = 0.0) -> bool:
        """In the free part of the row that is nearest to the middle."""
        tm, area = self.sheet.tm, self.area
        spans = [(area.left(), area.left()), *sorted(
            (box.left(), box.right()) for box in taken),
            (area.right(), area.right())]
        best, end = None, area.left()
        for start, stop in spans:
            low, high = end + self._wide / 2, start - self._wide / 2
            if end > area.left():
                low += APART_MM * tm
            if start < area.right():
                high -= APART_MM * tm
            if low <= high:
                at = min(max(self._middle, low), high)
                if best is None or abs(at - self._middle) < abs(
                        best - self._middle):
                    best = at
            end = max(end, stop)
        if best is None:
            return False
        self.audience = QRectF(
            best - self._wide / 2, (BREAK_MM + down + BOX_MM / 2
                                    - ROW_MM / 2) * tm,
            self._wide, ROW_MM * tm)
        return True

    def _beside(self) -> bool:
        """All in one row, each with its text at its right or its left."""
        tm, taken = self.sheet.tm, []
        for element, wide in self._things:
            box = self._box(self._x(element), max(BOX_MM * tm, wide))
            taken.append(box)
            self.boxes.append(Box(box, [element], ""))

        def free(place, but=None):
            room = place.adjusted(-APART_MM * tm, 0, APART_MM * tm, 0)
            return not any(room.intersects(other) for other in taken
                           if other is not but)

        good = all(free(box, box) for box in list(taken))
        for (element, _wide), (box, *_) in zip(self._things, self.boxes):
            text = QCoreApplication.translate(
                "StagePlot", "{0}, {1} from the front edge").format(
                    self._name(element), metres(self._front - element.y))
            right = self._line(box.right() + 0.8 * tm, text)
            place = next((
                place for place in (right, self._line(
                    box.left() - 0.8 * tm - right.width(), text))
                if self.area.left() <= place.left()
                and place.right() <= self.area.right() and free(place, box)),
                None)
            if not good or place is None:
                self.boxes, self.texts = [], []
                return False
            taken.append(place)
            self.texts.append(Text(place, text))
        if not self._place_audience(taken):
            self.boxes, self.texts = [], []
            return False
        self.height = (BREAK_MM + ROW_MM) * tm
        return True

    def _numbered(self) -> None:
        sheet, tm = self.sheet, self.sheet.tm
        numbers = {id(element): str(n + 1)
                   for n, (element, _wide) in enumerate(self._things)}
        for element in sorted((element for element, _wide in self._things),
                              key=lambda element: element.x):
            box = self._around([element], numbers)
            # Those that would lie on each other are one box.
            while self.boxes and box.place.left() \
                    < self.boxes[-1].place.right() + 0.4 * tm:
                box = self._around(self.boxes.pop().elements + box.elements,
                                   numbers)
            self.boxes.append(box)
        x, down = self.area.left(), ROW_MM
        if not self._place_audience([box.place for box in self.boxes]):
            self._place_audience([], down)
            down += ROW_MM
        for element, _wide in self._things:
            side = side_of(element.x)
            text = f"{numbers[id(element)]} " + ", ".join((
                self._name(element), metres(self._front - element.y),
                f"{side} {metres(abs(element.x))}" if side
                else QCoreApplication.translate("StagePlot", "CL")))
            place = self._line(x, text, down)
            if place.right() > self.area.right() and x > self.area.left():
                down += sheet.line_of(TEXT) / tm
                place = self._line(self.area.left(), text, down)
            self.texts.append(Text(place, text))
            x = place.right() + APART_MM * tm
        self.height = (BREAK_MM + down) * tm + sheet.line_of(TEXT) + 0.3 * tm

    def _around(self, elements: list, numbers: dict) -> Box:
        """One box for these, in their middle."""
        tm, sheet = self.sheet.tm, self.sheet
        number = ", ".join(sorted((numbers[id(element)]
                                   for element in elements), key=int))
        wide = max(BOX_MM * tm, sheet.width_of(number, TEXT, True) + 1.2 * tm)
        spots = [self._x(element) for element in elements]
        return Box(self._box((min(spots) + max(spots)) / 2, wide), elements,
                   number)

    def break_line(self, top: float) -> tuple:
        """(the line with two teeth, its text, the box of that)."""
        sheet, tm, area = self.sheet, self.sheet.tm, self.area
        text = QCoreApplication.translate(
            "StagePlot",
            "Further away, not to scale. Metres from the front edge")
        y, high = top + LINE_MM * tm, sheet.line_of(TEXT)
        box = QRectF(area.left() + 3 * tm, y - high / 2,
                     sheet.width_of(text, TEXT) + tm, high)
        x = max(box.right() + 3 * tm, area.center().x())
        teeth = [(-2.4, 0), (-1.5, -1.1), (0, 1.1), (1.5, -1.1), (2.4, 0)]
        return QPolygonF([
            QPointF(area.left(), y),
            *(QPointF(x + across * tm, y + down * tm)
              for across, down in teeth),
            QPointF(area.right(), y)]), text, box
