"""The paper of the printed plot: its scale, and what stands where on it.

``Sheet`` is the way from metres of the stage to the page. ``Shapes`` has the
outline of everything that is drawn, in the units of the page and with the
width of its lines, so that a text can ask what it would lie on. Whatever
draws something on the plot adds it there, texts too.
"""

from itertools import count
from typing import NamedTuple

from PyQt6.QtCore import QPointF, QRectF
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
    them to the millimetre."""

    def __init__(self, width: float, height: float, mm: float):
        self.page = QRectF(0, 0, width, height)
        self.mm = mm
        self.scale, self.metre = 0, 0.0
        self.middle = QPointF()     # of the stage

    def set_scale(self, scale: int) -> None:
        """1 to ``scale``, true to a hair: a metre is 1000/scale mm."""
        self.scale, self.metre = scale, 1000.0 * self.mm / scale

    def at(self, x: float, y: float) -> QPointF:
        """A place of the stage on the page: the audience is at the bottom."""
        return QPointF(self.middle.x() + x * self.metre,
                       self.middle.y() - y * self.metre)

    def font(self, size_mm: float, bold: bool = False) -> QFont:
        # Brand family (registered by gui.fonts at app start / the visual
        # test conftest); Qt falls back to a system sans if unregistered.
        font = QFont("Barlow")
        font.setPixelSize(max(4, int(size_mm * self.mm)))
        font.setBold(bold)
        return font

    def width_of(self, text: str, size_mm: float, bold: bool = False) -> float:
        return QFontMetricsF(self.font(size_mm, bold)).horizontalAdvance(text)


def side_of(x: float) -> str:
    """The side of the stage as the performer sees it who faces the audience:
    "SR" is stage right, on the LEFT of the page, "SL" stage left, "" the
    centre line. (Some comments in the code call +X stage right: that is the
    right of somebody in the audience.)"""
    return "" if abs(x) < 0.005 else "SR" if x < 0 else "SL"


class Shape(NamedTuple):
    """Something drawn: what kind of thing (``Shapes.KINDS``), its outline
    and whose it is (a lamp, an element, a name)."""
    kind: str
    path: QPainterPath
    box: QRectF
    owner: object


class Shapes:
    """Everything that is drawn on a page."""

    KINDS = ("lamp",        # a symbol with its edge and its number
             "leader",      # the line from a text to its lamp
             "tick",        # the line where the light of a lamp goes
             "metal",       # a truss
             "element",     # any other stage element
             "edge",        # the outline of the stage
             "centre",      # the centre line
             "mark",        # a mark for aiming
             "text")

    def __init__(self, cell: float):
        self.all = []
        self._cell = max(1.0, cell)
        self._cells = {}

    def _around(self, box: QRectF):
        size = self._cell
        for x in range(int(box.left() // size), int(box.right() // size) + 1):
            for y in range(int(box.top() // size),
                           int(box.bottom() // size) + 1):
                yield x, y

    def add(self, kind: str, shape, owner=None) -> Shape:
        """``shape`` is a box, a polygon or a path."""
        assert kind in self.KINDS
        shape = Shape(kind, _path(shape), _box(shape), owner)
        self.all.append(shape)
        for cell in self._around(shape.box):
            self._cells.setdefault(cell, []).append(shape)
        return shape

    def of(self, *kinds) -> list:
        return [shape for shape in self.all if shape.kind in kinds]

    def under(self, shape, kinds=KINDS, but=None) -> list:
        """What a box, polygon or path would lie on, except what belongs to
        ``but``."""
        box, seen, path = _box(shape), set(), None
        found = []
        for cell in self._around(box):
            for other in self._cells.get(cell, ()):
                if id(other) in seen:
                    continue
                seen.add(id(other))
                if other.kind not in kinds \
                        or but is not None and other.owner is but \
                        or not other.box.intersects(box):
                    continue
                path = path or _path(shape)
                if other.path.intersects(path):
                    found.append(other)
        return found


def _box(shape) -> QRectF:
    return QRectF(shape) if isinstance(shape, QRectF) else \
        shape.boundingRect()


def _path(shape) -> QPainterPath:
    if isinstance(shape, QPainterPath):
        return shape
    path = QPainterPath()
    if isinstance(shape, QRectF):
        path.addRect(shape)
    else:
        path.addPolygon(QPolygonF(shape))
        path.closeSubpath()
    return path


#: How bad it is for a text to lie on something; off the page is worst.
WORSE = {"text": 100, "lamp": 100, "tick": 40, "mark": 40, "leader": 30,
         "edge": 20, "metal": 10, "centre": 4, "element": 1}
OFF_PAGE = 1000


def best_place(shapes: Shapes, places, page: QRectF, but=None):
    """The first of ``places`` (boxes or polygons) that lies on nothing, else
    the one that lies on the least. With what it costs, 0 for a free one."""
    best = None
    for place in places:
        cost = sum(WORSE[kind] for kind in {
            shape.kind for shape in shapes.under(place, but=but)})
        if not page.contains(_box(place)):
            cost += OFF_PAGE
        if best is None or cost < best[1]:
            best = place, cost
        if not cost:
            break
    return best


def around(anchor: QRectF, width: float, height: float, gap: float) -> list:
    """The places of a text beside something: below, above, right, left, then
    the four corners."""
    middle = anchor.center()
    left, right = anchor.left() - gap - width, anchor.right() + gap
    above, below = anchor.top() - gap - height, anchor.bottom() + gap
    across, down = middle.x() - width / 2, middle.y() - height / 2
    return [QRectF(x, y, width, height) for x, y in (
        (across, below), (across, above), (right, down), (left, down),
        (right, below), (left, below), (right, above), (left, above))]
