"""The paper of the printed plot: its scale, and what stands where on it.

``Sheet`` is the way from metres of the stage to the page. ``Shapes`` has the
outline of everything that is drawn, in the units of the page and with the
width of its lines, so that a text can ask what it would lie on. Whatever
draws something on the plot adds it there, texts too.
"""

from itertools import count
from math import ceil, inf, sqrt
from typing import NamedTuple

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QFont, QFontMetricsF, QPainterPath, QPolygonF

#: The scales a ruler has, 1 to this many. Beyond the last ones they go on
#: with a zero more: 1:1000, 1:1250.
SCALES = (20, 25, 40, 50, 60, 75, 80, 100, 125, 150, 200, 250, 500)

#: The lengths of the scale bar and the steps of the numbers at the edge.
STEPS = (1, 2, 5)


def scales():
    """The usual scales, the largest first."""
    yield from SCALES
    for zeros in count(1):
        yield from (scale * 10 ** zeros for scale in SCALES if scale >= 100
                    and scale * 10 ** zeros > SCALES[-1])


def largest_scale(size_at, room) -> int:
    """The largest usual scale at which all of it has room. ``size_at(scale)``
    is the size (width, height) on the page, ``room`` that of the paper."""
    for scale in scales():
        wide, high = size_at(scale)
        if (wide <= room[0] and high <= room[1]) or scale >= 100000:
            return scale


def bar_length(metre: float, room: float) -> float:
    """The longest 1, 2 or 5 (or 0.1, 0.2, 10, 20 ...) metres in ``room``."""
    found = 0.001
    for power in range(-3, 5):
        for step in STEPS:
            length = step * 10.0 ** power
            if length * metre <= room:
                found = max(found, length)
    return round(found, 3)


class Sheet:
    """A page. All its lengths are in the units of the painter, ``mm`` of
    them to the millimetre. Texts and what belongs to them (rows, gaps, the
    boxes of the letters) are in ``tm``, a millimetre that grows with the
    paper: as large as it says at A4, a fifth more at A3, two fifths at A2.
    A larger sheet is read from further away, but it is to hold more, too. An
    upright page has the texts of the one that lies."""

    def __init__(self, width: float, height: float, mm: float):
        self.page = QRectF(0, 0, width, height)
        self.mm = mm
        self.tm = mm * max(1.0, sqrt(max(width, height) / mm / 297.0))
        self._metrics, self._widths = {}, {}
        self.scale, self.metre = 0, 0.0
        self.middle = QPointF()     # of the stage

    def set_scale(self, scale: int) -> None:
        """1 to ``scale``, true to a hair: a metre is 1000/scale mm."""
        self.scale, self.metre = scale, 1000.0 * self.mm / scale

    def at(self, x: float, y: float) -> QPointF:
        """A place of the stage on the page: the audience is at the bottom."""
        return QPointF(self.middle.x() + x * self.metre,
                       self.middle.y() - y * self.metre)

    def font(self, size: float, bold: bool = False) -> QFont:
        """The font of ``size`` tm: the one place that makes them."""
        # Brand family (registered by gui.fonts at app start / the visual
        # test conftest); Qt falls back to a system sans if unregistered.
        font = QFont("Barlow")
        # Never below the size it says.
        font.setPixelSize(max(4, ceil(size * self.tm - 1e-6)))
        font.setBold(bold)
        return font

    def metrics(self, size: float, bold: bool = False) -> QFontMetricsF:
        found = self._metrics.get((size, bold))
        if found is None:
            found = self._metrics[size, bold] = QFontMetricsF(
                self.font(size, bold))
        return found

    def width_of(self, text: str, size: float, bold: bool = False) -> float:
        key = text, size, bold
        found = self._widths.get(key)
        if found is None:
            found = self._widths[key] = self.metrics(
                size, bold).horizontalAdvance(text)
        return found

    def line_of(self, size: float, bold: bool = False) -> float:
        """The height of a line, measured: fonts of one size differ in it."""
        return self.metrics(size, bold).height() + 0.1 * self.tm

    def shortened(self, text: str, size: float, bold: bool,
                  width: float) -> str:
        """A text that fits into ``width`` and keeps its end, where the
        number of a lamp stands: "Front Par LED 18x12W 4" is
        "Front P… 4"."""
        if self.width_of(text, size, bold) <= width:
            return text
        fits = self.metrics(size, bold)
        start, space, end = text.rstrip().rpartition(" ")
        end = f"… {end}" if space else ""
        room = width - fits.horizontalAdvance(end)
        if not end or room < 2 * fits.averageCharWidth():
            return fits.elidedText(text, Qt.TextElideMode.ElideLeft, width)
        while start and fits.horizontalAdvance(start) > room:
            start = start[:-1]
        return start.rstrip() + end

    def wrapped(self, text: str, size: float, bold: bool, width: float,
                most: int) -> tuple:
        """(lines, whether that is all): at most ``most`` lines that fit into
        ``width``, broken between words, within one only when it is too long
        for a line. What is left out leaves "…"."""
        advance = self.metrics(size, bold).horizontalAdvance
        lines = []
        for paragraph in text.strip().splitlines():
            line = ""
            for word in paragraph.split():
                longer = f"{line} {word}" if line else word
                if advance(longer) <= width:
                    line = longer
                    continue
                if line:
                    lines.append(line)
                while advance(word) > width and len(word) > 1:
                    end = 1
                    while advance(word[:end + 1]) <= width:
                        end += 1
                    lines.append(word[:end])
                    word = word[end:]
                    if len(lines) > most:
                        break
                line = word
                if len(lines) > most:
                    break
            lines.append(line)
            if len(lines) > most:
                break
        if len(lines) <= most:
            return lines, True
        last = lines[most - 1]
        while last and advance(f"{last} …") > width:
            last = last[:-1]
        return [*lines[:most - 1], f"{last.rstrip()} …".strip()], False


def side_of(x: float) -> str:
    """The side of the stage as the performer sees it who faces the audience:
    "SR" is stage right, on the LEFT of the page, "SL" stage left, "" the
    centre line. (Some comments in the code call +X stage right: that is the
    right of somebody in the audience.)"""
    return "" if abs(x) < 0.005 else "SR" if x < 0 else "SL"


class Shape(NamedTuple):
    """Something drawn: what kind of thing (``Shapes.KINDS``), its outline
    and whose it is (a lamp, an element, a name). ``plain``: it is its box."""
    kind: str
    path: QPainterPath
    box: QRectF
    owner: object
    plain: bool


#: What a text never lies on, and what it costs it to lie on the rest: that
#: many tm further away it takes a free place instead.
SOLID = frozenset(("text", "lamp", "code", "count", "tick", "mark",
                   "leader", "edge"))
SOFT = {"metal": 14.0, "rim": 18.0, "centre": 3.0, "element": 1.5}


class Shapes:
    """Everything that is drawn on a page."""

    KINDS = ("lamp",        # a symbol with its edge
             "code",        # the letter of its type in it
             "count",       # the number of the lamps in one place
             "leader",      # the line from a text to its lamp
             "tick",        # the line where the light of a lamp goes
             "metal",       # a truss
             "element",     # any other stage element
             "rim",         # and its outline: white ground would cut it up
             "edge",        # the outline of the stage, the ticks of numbers
             "centre",      # the centre line
             "mark",        # a mark for aiming
             "text")

    def __init__(self, cell: float):
        self._all = {}
        self._cell = max(1.0, cell)
        self._cells = {}

    @property
    def all(self) -> list:
        return list(self._all.values())

    def _around(self, box: QRectF):
        size = self._cell
        rows = range(int(box.top() // size), int(box.bottom() // size) + 1)
        return [(x, y) for x in range(int(box.left() // size),
                                      int(box.right() // size) + 1)
                for y in rows]

    def add(self, kind: str, shape, owner=None) -> Shape:
        """``shape`` is a box, a polygon or a path."""
        assert kind in self.KINDS
        path, box = path_of(shape), _box(shape)
        shape = Shape(kind, path, box, owner,
                      isinstance(shape, QRectF) or _is_box(path, box))
        self.put(shape)
        return shape

    def put(self, shape: Shape) -> None:
        """One that was there before."""
        self._all[id(shape)] = shape
        box = shape.box
        entry = (box.left(), box.top(), box.right(), box.bottom(),
                 None if shape.plain else shape.path, shape)
        for cell in self._around(box):
            self._cells.setdefault(cell, []).append(entry)

    def remove(self, shape: Shape) -> None:
        del self._all[id(shape)]
        for cell in self._around(shape.box):
            self._cells[cell] = [entry for entry in self._cells[cell]
                                 if entry[5] is not shape]

    def of(self, *kinds) -> list:
        return [shape for shape in self._all.values() if shape.kind in kinds]

    def under(self, shape, kinds=KINDS, but=None) -> list:
        """What a box, polygon or path would lie on, except what belongs to
        ``but``. What only touches it does not count."""
        found = {}
        for other in self._hits(shape, but):
            if other.kind in kinds:
                found[id(other)] = other
        return list(found.values())

    def cost(self, shape, but=None) -> float:
        """What it costs a text to stand there: 0 for a free place,
        infinite on something ``SOLID``."""
        soft = set()
        for other in self._hits(shape, but):
            if other.kind in SOLID:
                return inf
            soft.add(other.kind)
        return sum(SOFT[kind] for kind in soft)

    def near(self, box: QRectF) -> list:
        """What could be in a box: all in the cells of it."""
        return list({id(entry[5]): entry[5] for cell in self._around(box)
                     for entry in self._cells.get(cell, ())}.values())

    def _hits(self, shape, but):
        """May name one several times. This is asked some ten thousand times
        for a page, so boxes are compared as numbers."""
        box = shape if isinstance(shape, QRectF) else _box(shape)
        plain, path = box is shape, None
        left, top = box.left(), box.top()
        right, bottom = box.right(), box.bottom()
        for cell in self._around(box):
            for x, y, x2, y2, outline, other in self._cells.get(cell, ()):
                if x >= right or x2 <= left or y >= bottom or y2 <= top \
                        or but is not None and other.owner is but:
                    continue
                if not plain or outline is not None:
                    path = path or path_of(shape)
                    if not other.path.intersects(path):
                        continue
                yield other


def _is_box(path: QPainterPath, box: QRectF) -> bool:
    """Whether a path is nothing but the box around it: what is not turned."""
    if path.elementCount() != 5:
        return False
    hair = 1e-6 * (box.width() + box.height())
    points = [path.elementAt(n) for n in range(5)]
    return all(min(abs(point.x - box.left()), abs(point.x - box.right()))
               < hair and min(abs(point.y - box.top()),
                              abs(point.y - box.bottom())) < hair
               for point in points) \
        and all((abs(one.x - two.x) < hair) != (abs(one.y - two.y) < hair)
                for one, two in zip(points, points[1:]))


def _box(shape) -> QRectF:
    return QRectF(shape) if isinstance(shape, QRectF) else \
        shape.boundingRect()


def path_of(shape) -> QPainterPath:
    if isinstance(shape, QPainterPath):
        return shape
    path = QPainterPath()
    if isinstance(shape, QRectF):
        path.addRect(shape)
    else:
        path.addPolygon(QPolygonF(shape))
        path.closeSubpath()
    return path
