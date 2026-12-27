"""Stage elements in their true size, for the plan and for the printed plot.

A truss is drawn in metres: an 8 m truss measures 8 m from the outside of one
end to the outside of the other, and has a bay every half metre (where the
metal is: utils/truss_shape.py). A backdrop is a rectangle of the same
lines: its picture, stretched to 6 m, would be the heaviest thing on the page.
The other elements are their picture (resources/stageplot), without its empty
margin, on paper with thin lines of one width.

Everything here is drawn around 0/0 and not turned. The painter stands in the
middle of the element and has its rotation. ``ppm`` is the painter's pixels
per metre. The width of a line does not grow with the element: a number of
pixels on the screen, of millimetres on paper.
"""

import re
from functools import lru_cache
from math import cos, hypot, sin

from PyQt6.QtCore import QByteArray, QPointF, QRectF, Qt
from PyQt6.QtGui import QImage, QPainter, QPainterPath, QPen
from PyQt6.QtSvg import QSvgRenderer

from utils.stage_element_catalog import is_truss, symbol_path
from utils.truss_shape import bays, truss_shape

#: The lines across the metal are thinner than its edges.
_THIN = 0.6


def _box(width: float, depth: float, ppm: float, pad: float = 0.0) -> QRectF:
    """The size of an element, ``pad`` pixels larger on each side."""
    w = width * ppm / 2 + pad
    d = depth * ppm / 2 + pad
    return QRectF(-w, -d, 2 * w, 2 * d)


def outline(element, ppm: float, pad: float = 0.0) -> QPainterPath:
    """The edge of an element, ``pad`` pixels further out all around: the
    two arms of a corner, a circle with its hole. The path is shared, do
    not change it."""
    return _outline(element.kind, element.width, element.depth, ppm, pad)


@lru_cache(maxsize=256)
def _outline(kind, width, depth, ppm, pad) -> QPainterPath:
    path = QPainterPath()
    box = _box(width, depth, ppm, pad)
    if kind == "truss-circle":
        path.addEllipse(box)
        inner = truss_shape(kind, width, depth).profile * ppm + 2 * pad
        hole = box.adjusted(inner, inner, -inner, -inner)
        # Without a hole a large pad would turn it inside out.
        if hole.width() > 0 and hole.height() > 0:
            path.addEllipse(hole)
    elif kind == "truss-corner":
        arm = truss_shape(kind, width, depth).profile * ppm + 2 * pad
        x, y = box.left() + arm, box.top() + arm
        path.moveTo(box.topLeft())
        for corner in (box.topRight(), QPointF(box.right(), y), QPointF(x, y),
                       QPointF(x, box.bottom()), box.bottomLeft()):
            path.lineTo(corner)
        path.closeSubpath()
    else:
        path.addRect(box)
    return path


def drawn_bays(length: float, ppm: float, smallest: float) -> int:
    """The bays of a length on the page: every one, or half of them, a
    quarter and so on, when they would be narrower than ``smallest``."""
    count = bays(length)
    parts = 1
    while parts < count and length * ppm * parts / count < smallest:
        parts *= 2
    return max(1, round(count / parts))


@lru_cache(maxsize=256)
def _bracing(kind, width, depth, ppm, inset, smallest) -> QPainterPath:
    """The lines across the metal: the ends of the bays and one diagonal in
    each. ``inset`` is how far they stay inside the edge."""
    path = QPainterPath()
    shape = truss_shape(kind, width, depth)
    box = _box(width, depth, ppm, -inset)
    profile = shape.profile * ppm

    def line(start, end):
        path.moveTo(start)
        path.lineTo(end)

    def bay_lines(count, side, first=0):
        """``side(n, outer)`` is the end of bay n on either edge."""
        for n in range(count):
            if n >= first:
                line(side(n, True), side(n, False))
            line(side(n, n % 2 == 0), side(n + 1, n % 2 == 1))

    if kind == "truss-tower":
        line(box.topLeft(), box.bottomRight())
        line(box.topRight(), box.bottomLeft())
    elif kind == "truss-circle":
        outer = box.width() / 2, box.height() / 2
        inner = tuple(r + 2 * inset - profile for r in outer)
        count = drawn_bays(shape.length, ppm, smallest)

        def ring(n, outside):
            angle = shape.angle_at(shape.length * n / count)
            x, y = outer if outside else inner
            return QPointF(x * cos(angle), y * sin(angle))

        bay_lines(count, ring)
    elif kind == "truss-corner":
        x = box.left() + profile - 2 * inset
        y = box.top() + profile - 2 * inset
        line(box.topLeft(), QPointF(x, y))      # the joint
        left = width * -ppm / 2 + profile
        top = depth * -ppm / 2 + profile
        right_arm = width - shape.profile
        front_arm = depth - shape.profile
        across = drawn_bays(right_arm, ppm, smallest)
        down = drawn_bays(front_arm, ppm, smallest)
        bay_lines(across, lambda n, outside: QPointF(
            min(left + right_arm * ppm * n / across, box.right()),
            box.top() if outside else y))
        bay_lines(down, lambda n, outside: QPointF(
            box.left() if outside else x,
            min(top + front_arm * ppm * n / down, box.bottom())))
    else:
        count = drawn_bays(width, ppm, smallest)
        bay_lines(count, lambda n, outside: QPointF(
            max(box.left(), min(box.right(),
                                width * ppm * (n / count - 0.5))),
            box.top() if outside else box.bottom()), first=1)
    return path


@lru_cache(maxsize=32)
def _thin_picture(kind: str, line: float) -> QSvgRenderer:
    """The picture with lines that are ``line`` pixels of the device wide,
    however it is stretched: at 1:50 those of a drum riser were 1.2 mm. Its
    edge is the middle of its outermost lines."""
    try:
        with open(symbol_path(kind), encoding="utf-8") as file:
            text = file.read()
    except OSError:
        return QSvgRenderer()

    def with_lines(wide: float) -> str:
        return re.sub(r'stroke-width="[^"]*"', f'stroke-width="{wide:.3f}"',
                      text)
    bare = _without_margin(QSvgRenderer(QByteArray(with_lines(0.1).encode())))
    renderer = QSvgRenderer(QByteArray(re.sub(
        r"<(rect|path|circle|ellipse|line|polyline|polygon)\b",
        r'<\1 vector-effect="non-scaling-stroke"',
        with_lines(line)).encode()))
    if bare.isValid():
        renderer.setViewBox(bare.viewBoxF().adjusted(0.05, 0.05, -0.05, -0.05))
    return renderer


@lru_cache(maxsize=32)
def _picture(kind: str) -> QSvgRenderer:
    """The picture of an element without its empty margin."""
    return _without_margin(QSvgRenderer(symbol_path(kind)))


def _without_margin(renderer: QSvgRenderer) -> QSvgRenderer:
    if renderer.isValid():
        whole = renderer.viewBoxF()
        fine = 20       # pixels per unit of the picture
        image = QImage((whole.size() * fine).toSize(),
                       QImage.Format.Format_Alpha8)
        image.fill(0)
        painter = QPainter(image)
        renderer.render(painter)
        painter.end()
        ink = _ink(image)
        if not ink.isEmpty():
            renderer.setViewBox(QRectF(
                whole.x() + ink.x() / fine, whole.y() + ink.y() / fine,
                ink.width() / fine, ink.height() / fine))
    return renderer


def _ink(image: QImage) -> QRectF:
    """The box of what is drawn on a picture of nothing but its cover."""
    import numpy as np
    data = np.frombuffer(image.constBits().asstring(image.sizeInBytes()),
                         np.uint8).reshape(
                             image.height(), -1)[:, :image.width()]
    ys, xs = (np.flatnonzero((data > 127).any(axis=axis)) for axis in (1, 0))
    if not len(xs):
        return QRectF()
    return QRectF(xs[0], ys[0], xs[-1] + 1 - xs[0], ys[-1] + 1 - ys[0])


def draw(painter, element, ppm: float, colour, line: float, smallest: float,
         missing=None, thin: float = 0.0) -> None:
    """Draw an element. A truss and a backdrop get lines of ``colour``,
    ``line`` pixels wide, a truss no bay narrower than ``smallest`` pixels.
    ``missing`` is the pen for an element without a picture, ``thin`` the
    width of all lines in a picture, in pixels; 0 lets them grow with it."""
    painter.setBrush(Qt.BrushStyle.NoBrush)
    if element.kind == "backdrop":
        body = _box(element.width, element.depth, ppm)
        line = min(line, body.width() / 2, body.height() / 2)
        painter.setPen(QPen(colour, line, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.FlatCap,
                            Qt.PenJoinStyle.MiterJoin))
        painter.drawRect(body.adjusted(line / 2, line / 2,
                                       -line / 2, -line / 2))
        return
    if not is_truss(element.kind):
        body = _box(element.width, element.depth, ppm)
        if thin:
            # The painter may be scaled, its thin lines are not.
            turn = painter.worldTransform()
            picture = _thin_picture(element.kind, round(
                thin * hypot(turn.m11(), turn.m12()), 3))
            # The outside of the line is the outside of the element.
            half = min(thin, body.width() / 2, body.height() / 2) / 2
            body.adjust(half, half, -half, -half)
        else:
            picture = _picture(element.kind)
        if picture.isValid():
            picture.render(painter, body)
        elif missing is not None:
            painter.setPen(missing)
            painter.drawRect(body)
        return
    # The outside of the line is the outside of the truss.
    size = element.kind, element.width, element.depth
    profile = truss_shape(*size).profile * ppm
    line = min(line, profile / 2)
    pen = QPen(colour, line, Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap,
               Qt.PenJoinStyle.MiterJoin)
    painter.setPen(pen)
    painter.drawPath(outline(element, ppm, -line / 2))
    if profile > 4 * line:      # else the lines run into each other
        pen.setWidthF(line * _THIN)
        painter.setPen(pen)
        painter.drawPath(_bracing(*size, ppm, line / 2, smallest))
