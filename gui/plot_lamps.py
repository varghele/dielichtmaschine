"""The lamps on the printed plot: symbols, signs, stacks and group letters.

A bar has the length and depth of its fixture file at the scale of the page
(utils/fixture_size.py), any other lamp its symbol, as wide as the narrower
side of its body and never too small to be read. All signs work in black and
white:

- an arrow out of the symbol shows where the light goes. A lamp that shines
  straight down or up has none.
- a lamp that stands has a second edge around it.
- lamps in one place are one symbol, that of the top one, with their number
  beside it, and a small table from the top down. When they do not all hang
  and shine alike, each row has a small lamp of its own.
- a lamp that is mostly under another one has a dashed edge on top of that.
- the letter of a group stands in a box in the colour of the group, at the
  lamp and in the legend. The box keeps it apart from number and address.
- with several lamp types on the page each has a small letter (``TypeCodes``)
  in its lens, as in the lamp key. A lamp that does not show its lens, or a
  stack of several types, has it in its text.
"""

import re
from math import atan2, cos, degrees, hypot, inf, radians, sin
from typing import NamedTuple, Optional

import numpy as np
from PyQt6.QtCore import QLineF, QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor, QPainterPath, QPen, QPolygonF, QTransform)

from config.models import primary_group
from gui.theme_tokens import STAGE_PLOT
from utils.fixture_size import Footprint, footprint
from utils.free_places import stacks_of
from utils.orientation import (
    BAR_TYPES, PLAN_VERTICAL, mounting_sign, plan_axes, preset_angles)

#: The smallest symbol of a lamp, and the smallest side of a bar.
SYMBOL_MM, BAR_MM = 4.0, 2.0
#: The arrow where the light goes, its head, and how far out the second edge
#: is. Without a head it looked like the line from a text to its lamp.
TICK_MM, HEAD_MM, EDGE_MM = 2.2, 1.1, 0.7
#: A lamp of which less than this share can be seen gets a dashed edge.
SEEN = 0.5
PEN_MM = 0.25
#: Pixels of a bar are drawn down to this size, else fewer of them.
CELL_MM = 1.1
#: The pixels of a bar whose file does not say how many it has.
USUAL_CELLS = {"PIXELBAR": 6, "SUNSTRIP": 5}

#: The number in the black box of a stack, in tm (``Sheet``).
BADGE = 2.1

#: Without I and O, which look like numbers.
LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"
#: Those of the lamp types: none that looks like a number, hangs below its line,
#: or is too wide for a small lens.
SMALL_LETTERS = "abcdefhknrstuvxz"
#: The size of such a letter, in mm: it goes with the symbol.
CODE_MM, LARGEST_CODE_MM = 2.2, 3.2


# -- groups ------------------------------------------------------------------

def _in_order(name: str) -> list:
    """Truss 2 before Truss 10."""
    return [(0, int(part), "") if part.isdecimal() else (1, 0, part)
            for part in re.split(r"(\d+)", name.casefold()) if part]


def group_letters(config) -> dict:
    """{name of a group: its letter}, by the order of the names: that of the
    project is another one after saving and loading. A, B, C ... Z, AA, AB.
    A group that is not printed keeps its letter."""
    names = sorted(config.groups, key=lambda name: (_in_order(name), name))
    return {name: _letter(n, LETTERS) for n, name in enumerate(names)}


def _letter(n: int, letters: str) -> str:
    size = len(letters)
    return (_letter(n // size - 1, letters) if n >= size else "") \
        + letters[n % size]


class TypeCodes:
    """The small letters of these lamp types (``patch_list.lamp_types``), in
    their order. One type alone needs none."""

    def __init__(self, types: list):
        self._of = {id(fixture.fixture): _letter(n, SMALL_LETTERS)
                    for n, kind in enumerate(types) for fixture in kind.lamps
                    } if len(types) > 1 else {}

    def __bool__(self) -> bool:
        return bool(self._of)

    def of(self, fixture) -> str:
        return self._of.get(id(fixture), "")


def ink_on(color: QColor) -> QColor:
    """Black or white, whichever can be read on a colour, also when it is
    printed in grey."""
    light = 0.299 * color.redF() + 0.587 * color.greenF() \
        + 0.114 * color.blueF()
    return QColor(STAGE_PLOT["ink" if light > 0.5 else "paper"])


def draw_letter(painter, sheet, box: QRectF, letter: str, color,
                size_mm: float) -> None:
    """The box of a group: at a lamp and in the legend."""
    color = QColor(color)
    painter.setPen(QPen(QColor(STAGE_PLOT["ink"]), 0.15 * sheet.mm))
    painter.setBrush(color)
    painter.drawRect(box)
    painter.setPen(ink_on(color))
    painter.setFont(sheet.font(size_mm, bold=True))
    painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), letter)


# -- lamps -------------------------------------------------------------------

class Lamp(NamedTuple):
    """A lamp as it is seen from above, at any scale. ``light`` is the angle
    on the page where its light goes, None straight down or up."""
    fixture: object
    z: float
    group: object
    seen: Footprint
    light: Optional[float]
    stands: bool


def lamp_of(config, fixture) -> Lamp:
    group = primary_group(config, fixture)
    mounting, *angles = fixture.get_effective_orientation(group)
    sign, _tilted = mounting_sign(mounting, *angles)
    if not any(angles) and mounting in ("hanging", "standing"):
        # Nobody has set them yet: as after loading.
        angles = preset_angles(mounting)
    right, down, up = plan_axes(*angles)[2]
    upright = hypot(right, down) < PLAN_VERTICAL
    return Lamp(fixture, fixture.get_effective_z(group), group,
                footprint(fixture, *angles),
                None if upright else degrees(atan2(down, right)),
                up > 0 if upright else sign == "standing")


class Stack(NamedTuple):
    """The lamps in one place, from the top down: mostly a single one."""
    lamps: list

    @property
    def top(self) -> Lamp:
        return self.lamps[0]

    @property
    def mixed(self) -> bool:
        """They do not all hang and shine alike."""
        return len({(lamp.stands, None if lamp.light is None
                     else round(lamp.light) % 360)
                    for lamp in self.lamps}) > 1


def stacks(config, fixtures) -> list:
    """All printed lamps, the lowest first, so that a higher one is drawn
    over it."""
    lamps = [lamp_of(config, fixture) for fixture in fixtures]
    return [Stack([lamps[n] for n in stack]) for stack in reversed(stacks_of(
        [(lamp.fixture.x, lamp.fixture.y, lamp.z) for lamp in lamps]))]


# -- symbols -----------------------------------------------------------------

class Symbol(NamedTuple):
    """A stack on the page. ``body`` is not turned and has its middle at 0/0,
    ``turn`` brings it to its place. ``whole`` is the body with its edges,
    ``outline`` the same on the page, ``count`` the box of the number or
    None."""
    stack: Stack
    turn: QTransform
    body: QRectF
    whole: QRectF
    outline: QPainterPath
    ticks: list
    count: Optional[QRectF]

    def box(self) -> QRectF:
        """All of it."""
        box = self.outline.boundingRect()
        for tick in self.ticks:
            box = box.united(tick_box(tick))
        return box if self.count is None else box.united(self.count)


def tick_box(tick: QLineF, pen: float = 0.0) -> QRectF:
    # Never empty: Qt leaves an empty box out when it unites two.
    pen = max(pen, 0.01)
    return QRectF(tick.p1(), tick.p2()).normalized().adjusted(
        -pen, -pen, pen, pen)


def _is_round(kind: str) -> bool:
    return kind == "PAR"


def symbol_of(sheet, stack: Stack, at: QPointF) -> Symbol:
    """The symbol of a stack with its middle at ``at``: that of the top
    lamp."""
    mm, lamp = sheet.mm, stack.top
    kind, seen = lamp.fixture.type, lamp.seen
    if kind in BAR_TYPES:
        half_w, half_d = (max(BAR_MM * mm, size * sheet.metre) / 2
                          for size in (seen.across, seen.deep))
    else:
        half_w = half_d = max(SYMBOL_MM * mm, min(
            seen.across, seen.deep) * sheet.metre) / 2
    body = QRectF(-half_w, -half_d, 2 * half_w, 2 * half_d)
    turn = QTransform().translate(at.x(), at.y()).rotate(seen.angle)
    out = (PEN_MM / 2 + (EDGE_MM if lamp.stands else 0)) * mm
    whole, outline = body.adjusted(-out, -out, out, out), QPainterPath()
    if _is_round(kind):
        outline.addEllipse(whole)
    else:
        outline.addRect(whole)
    lines = []
    if lamp.light is not None:
        way = radians(lamp.light - seen.angle)
        x, y = cos(way), sin(way)
        start = whole.width() / 2 if _is_round(kind) else min(
            half / abs(part) if abs(part) > 1e-6 else inf for half, part in
            ((whole.width() / 2, x), (whole.height() / 2, y)))
        end = start + TICK_MM * mm
        lines.append(turn.map(QLineF(start * x, start * y, end * x, end * y)))
    symbol = Symbol(stack, turn, body, whole, turn.map(outline), lines, None)
    return symbol._replace(count=number_places(sheet, symbol)[0]) \
        if len(stack.lamps) > 1 else symbol


def number_places(sheet, symbol: Symbol) -> list:
    """Where the number of a stack can stand, the best first: at the corners
    of its symbol, then at the middle of its sides."""
    box, lap = symbol.outline.boundingRect(), 0.3 * sheet.mm
    wide, high = badge_size(sheet, str(len(symbol.stack.lamps)))
    left, right = box.left() - wide + lap, box.right() - lap
    above, below = box.top() - high + lap, box.bottom() - lap
    x, y = box.center().x() - wide / 2, box.center().y() - high / 2
    return [QRectF(*at, wide, high) for at in (
        (right, above), (left, above), (right, below), (left, below),
        (right, y), (left, y), (x, above), (x, below))]


def covered(symbols: list) -> list:
    """For each symbol, drawn in this order, those later ones that lie on it
    when they leave less than ``SEEN`` of it, else []. It is looked at in a
    grid of points."""
    steps = (np.arange(16) + 0.5) / 16 - 0.5
    grid = np.array([(x, y) for x in steps for y in steps])
    boxes = [symbol.outline.boundingRect() for symbol in symbols]
    found = []
    for n, symbol in enumerate(symbols):
        above = [k for k in range(n + 1, len(symbols))
                 if boxes[k].intersects(boxes[n])]
        if not above:
            found.append([])
            continue
        points = grid * (symbol.whole.width(), symbol.whole.height())
        points = _mapped(symbol.turn, points[_within(symbol, points)])
        hidden, over = np.zeros(len(points), bool), []
        for k in above:
            other = symbols[k]
            hits = _within(other, _mapped(other.turn.inverted()[0], points))
            if hits.any():
                over.append(other)
                hidden |= hits
        found.append(over if 1 - hidden.mean() < SEEN else [])
    return found


def _mapped(turn: QTransform, points) -> np.ndarray:
    x, y = points.T
    return np.column_stack((
        turn.m11() * x + turn.m21() * y + turn.dx(),
        turn.m12() * x + turn.m22() * y + turn.dy()))


def _within(symbol: Symbol, points) -> np.ndarray:
    """Which points are in a symbol, in its own frame."""
    x, y = np.abs(points / (symbol.whole.width() / 2,
                            symbol.whole.height() / 2)).T
    return x ** 2 + y ** 2 < 1 if _is_round(
        symbol.stack.top.fixture.type) else np.maximum(x, y) < 1


def _ink_pen(sheet, wide: float) -> QPen:
    return QPen(QColor(STAGE_PLOT["ink"]), wide * sheet.mm,
                Qt.PenStyle.SolidLine, Qt.PenCapStyle.FlatCap,
                Qt.PenJoinStyle.MiterJoin)


def code_box(sheet, symbol: Symbol, code: str) -> QRectF:
    """Where the letter of its type stands in a symbol, upright."""
    at = symbol.turn.map(QPointF(0, 0))
    return _code_box(sheet, at, symbol.body, code, 1.0 * sheet.mm)[1]


def _code_box(sheet, at: QPointF, body: QRectF, code: str,
              mm: float) -> tuple:
    """(size of the letter in tm, its box). ``mm`` is the unit of the
    symbol."""
    size = min(max(CODE_MM, 0.5 * min(body.width(), body.height()) / mm),
               LARGEST_CODE_MM) * mm / sheet.tm
    wide = sheet.width_of(code, size, True) + 0.4 * mm
    high = min(0.85 * size * sheet.tm, min(body.width(), body.height()))
    return size, QRectF(at.x() - wide / 2, at.y() - high / 2, wide, high)


def draw_code(painter, sheet, at: QPointF, body: QRectF, kind: str,
              code: str, mm: float) -> None:
    """The letter of a type in the middle of its symbol: in the white lens, on
    a bar on white ground."""
    size, box = _code_box(sheet, at, body, code, mm)
    if kind in BAR_TYPES:
        painter.fillRect(box, QColor(STAGE_PLOT["paper"]))
    painter.setPen(QColor(STAGE_PLOT["ink"]))
    painter.setFont(sheet.font(size, bold=True))
    painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter
                              | Qt.TextFlag.TextDontClip), code)


def draw_symbol(painter, sheet, symbol: Symbol, coded: bool = False) -> None:
    """Without its arrow and its number: those are drawn when all symbols are
    there, so that none hides them. ``coded``: the letter of its type comes
    into its lens."""
    mm, lamp = sheet.mm, symbol.stack.top
    pen = _ink_pen(sheet, PEN_MM)
    kind, body = lamp.fixture.type, symbol.body
    painter.save()
    painter.setTransform(symbol.turn, True)
    painter.setPen(pen)
    shape = painter.drawEllipse if _is_round(kind) else painter.drawRect
    if lamp.stands:
        out = EDGE_MM * mm
        painter.setBrush(QColor(STAGE_PLOT["paper"]))
        shape(body.adjusted(-out, -out, out, out))
    painter.setBrush(_tint(lamp.group.color if lamp.group
                           else STAGE_PLOT["gray"]))
    shape(body)
    pen.setWidthF(0.6 * PEN_MM * mm)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    if kind in BAR_TYPES:
        _draw_cells(painter, mm, body, lamp)
    else:
        _draw_lens(painter, sheet, body, kind, coded)
    painter.restore()


def draw_type(painter, sheet, box: QRectF, lamp: Lamp, code: str = ""
              ) -> None:
    """A lamp type in the lamp key, in the size of the row: its symbol as it
    lies from above, a bar along the row, in no group's colour, with the
    letter ``code``."""
    tm, kind = sheet.tm, lamp.fixture.type
    if kind in BAR_TYPES:
        across, deep = lamp.seen.across, lamp.seen.deep
        cells = lamp.seen.cells
        if deep > across:
            across, deep, cells = deep, across, cells[::-1]
        # Upright it would only be its foot.
        wide = 5.4 * tm if across > 1.5 * deep else 3.4 * tm
        high = max(1.7 * tm, min(3.4 * tm, wide * deep / max(across, 1e-6)))
        lamp = lamp._replace(seen=lamp.seen._replace(cells=cells))
    else:
        wide = high = 3.4 * tm
    body = QRectF(box.center().x() - wide / 2, box.center().y() - high / 2,
                  wide, high)
    painter.setPen(_ink_pen(sheet, PEN_MM))
    painter.setBrush(_tint(STAGE_PLOT["gray"]))
    (painter.drawEllipse if _is_round(kind) else painter.drawRect)(body)
    painter.setPen(_ink_pen(sheet, 0.6 * PEN_MM))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    if kind in BAR_TYPES:
        _draw_cells(painter, sheet.mm, body, lamp)
    else:
        _draw_lens(painter, sheet, body, kind, bool(code))
    if code:
        draw_code(painter, sheet, body.center(), body, kind, code, tm)


def draw_hidden(painter, sheet, symbol: Symbol) -> None:
    """The dashed edge of a lamp under another one."""
    painter.save()
    painter.setTransform(symbol.turn, True)
    painter.setPen(dashed(sheet))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    shape = painter.drawEllipse if _is_round(
        symbol.stack.top.fixture.type) else painter.drawRect
    shape(symbol.body)
    if symbol.stack.top.stands:
        out = EDGE_MM * sheet.mm
        shape(symbol.body.adjusted(-out, -out, out, out))
    painter.restore()


def dashed(sheet) -> QPen:
    """The pen for the edge of a lamp under another one."""
    pen = _ink_pen(sheet, 0.3)
    pen.setDashPattern([2.0, 1.2])
    return pen


def draw_arrow(painter, sheet, line: QLineF, pen: float = 0.35,
               head: float = HEAD_MM) -> None:
    """Where the light goes: at a lamp, in a table and in the legend. The
    widths are in mm."""
    head = min(head * sheet.mm, 0.6 * line.length())
    way = QPointF(line.dx(), line.dy()) / line.length()
    foot = line.p2() - way * head
    aside = QPointF(-way.y(), way.x()) * 0.4 * head
    painter.setPen(_ink_pen(sheet, pen))
    painter.drawLine(QLineF(line.p1(), foot))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(STAGE_PLOT["ink"]))
    painter.drawPolygon(QPolygonF([line.p2(), foot + aside, foot - aside]))


def badge_size(sheet, text: str) -> tuple:
    """Width and height of the black box with the number of a stack."""
    high = sheet.line_of(BADGE, bold=True)
    return max(high, sheet.width_of(text, BADGE, bold=True)
               + 1.0 * sheet.tm), high


def draw_badge(painter, sheet, box: QRectF, text: str) -> None:
    """At a stack and in the legend."""
    painter.fillRect(box, QColor(STAGE_PLOT["ink"]))
    painter.setPen(QColor(STAGE_PLOT["paper"]))
    painter.setFont(sheet.font(BADGE, bold=True))
    painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter), text)


def _tint(color) -> QColor:
    """A light shade of a group colour: the lines on it stay clear."""
    color, share = QColor(color), 0.55
    return QColor.fromRgbF(*(share * part + 1 - share for part in (
        color.redF(), color.greenF(), color.blueF())))


def _draw_lens(painter, sheet, body: QRectF, kind: str,
               coded: bool = False) -> None:
    """What tells the types apart: a spot has a dot in its lens. With the
    letter of its type (``coded``) the lens is white and has only that."""
    middle, half = body.center(), body.width() / 2
    if coded:
        painter.setBrush(QColor(STAGE_PLOT["paper"]))
        painter.drawEllipse(middle, 0.7 * half, 0.7 * half)
        return
    if kind in ("PAR", "WASH", "MH"):
        size = half * (0.5 if kind == "PAR" else 0.66)
        painter.drawEllipse(middle, size, size)
    if kind == "MH":
        painter.setBrush(QColor(STAGE_PLOT["ink"]))
        painter.drawEllipse(middle, half * 0.16, half * 0.16)
    elif kind not in ("PAR", "WASH"):
        painter.setPen(QColor(STAGE_PLOT["ink"]))
        painter.setFont(sheet.font(0.7 * body.height() / sheet.tm))
        painter.drawText(body, int(Qt.AlignmentFlag.AlignCenter), "?")


def _draw_cells(painter, mm: float, body: QRectF, lamp: Lamp) -> None:
    """The pixels of a bar, as many as its file has and can be told apart."""
    kind, (across, down) = lamp.fixture.type, lamp.seen.cells
    if kind == "BAR":
        return
    usual = USUAL_CELLS.get(kind, 1)
    if across == down == 1:
        across, down = (usual, 1) if body.width() >= body.height() \
            else (1, usual)
    across = max(1, min(across, int(body.width() / (CELL_MM * mm))))
    down = max(1, min(down, int(body.height() / (CELL_MM * mm))))
    wide, high = body.width() / across, body.height() / down
    for n in range(across):
        for m in range(down):
            cell = QRectF(body.left() + n * wide, body.top() + m * high,
                          wide, high)
            if kind == "SUNSTRIP":
                size = 0.36 * min(wide, high)
                painter.drawEllipse(cell.center(), size, size)
            else:
                painter.drawRect(cell.adjusted(
                    0.2 * wide, 0.2 * high, -0.2 * wide, -0.2 * high))


# -- texts -------------------------------------------------------------------

#: The sizes of the texts at a lamp, in tm: its number, its name, its address
#: and what else is in the second line, the letter of a group. The number and
#: the address are what is looked for with the plot in hand: they are bold.
NUMBER, NAME, ADDRESS, SECOND, LETTER = 2.8, 2.5, 2.5, 2.2, 2.1
#: Between two texts of a line, and around all of them.
GAP_MM, PAD_MM = 1.0, 0.6
#: The longest name, and one that had to be shortened for want of room.
LONG_MM, SHORT_MM = 36.0, 13.0
#: So many lamps are one column of the table of a stack; a lower one is tried
#: too.
ROWS, FEWER_ROWS = 12, 6


class Cell(NamedTuple):
    """A piece of a text. ``what`` is "group", "name" (the number, if the lamp
    has one), "address", "layer", "height", "type" (the letter of its type, in
    a circle) or "sign" (a small lamp, its ``light`` is that of ``Lamp``)."""
    what: str
    text: str
    size: float
    bold: bool = False
    color: object = None
    light: Optional[float] = None


class Caption:
    """The text of a lamp, or the table of a stack: lines of cells, measured
    in the fonts of the page. A table has columns and an edge."""

    def __init__(self, sheet, lines: list, table: bool = False,
                 rows: int = ROWS):
        self.sheet, self.lines, self.table, self._rows = \
            sheet, lines, table, rows
        tm = sheet.tm
        # A small lamp has room for its arrow to every side.
        self._sign = 3.8 * tm if any(cell.light is not None for line in lines
                                     for cell in line) else 2.0 * tm
        self.widths = [[self._width(cell) for cell in line] for line in lines]
        self.columns = [max((line[n] for line in self.widths
                             if n < len(line)), default=0)
                        for n in range(max(map(len, lines)))]
        self._gap, self._pad = GAP_MM * tm, PAD_MM * tm
        self._row = max(self._high(cell) for line in lines for cell in line)
        self._block = self._line_width(self.columns) if table else max(
            map(self._line_width, self.widths))
        blocks = -(-len(lines) // rows) if table else 1
        self.width = blocks * self._block + 2 * self._pad \
            + (blocks - 1) * 2 * self._gap
        self._edge = 0.4 * tm if table else 0.0
        self.height = 2 * self._edge + self._row * (
            min(rows, len(lines)) if table else len(lines))

    def _line_width(self, widths) -> float:
        return sum(widths) + self._gap * (len(widths) - 1)

    def _width(self, cell: Cell) -> float:
        tm = self.sheet.tm
        if cell.what == "sign":
            return self._sign
        wide = self.sheet.width_of(cell.text, cell.size, cell.bold) \
            if cell.text else 0.0
        return max(wide + 0.8 * tm, self._high(cell)) \
            if cell.what in ("group", "type") and cell.text else wide

    def _high(self, cell: Cell) -> float:
        if cell.what == "sign":
            return self._sign
        return self.sheet.line_of(cell.size, cell.bold) if cell.text else 0.0

    def lines_in(self, box: QRectF) -> list:
        """Where its lines stand when it has its place: a leader ends at one
        of them. A table is one thing."""
        if self.table:
            return [box]
        return [QRectF(box.center().x() - wide / 2 - self._pad,
                       box.top() + n * self._row, wide + 2 * self._pad,
                       self._row)
                for n, wide in enumerate(map(self._line_width, self.widths))]

    def draw(self, painter, box: QRectF) -> None:
        if self.table:
            painter.setPen(QPen(QColor(STAGE_PLOT["gray"]),
                                0.15 * self.sheet.mm))
            painter.setBrush(QColor(STAGE_PLOT["paper"]))
            painter.drawRect(box)
        else:
            painter.fillRect(box, QColor(STAGE_PLOT["paper"]))
        for n, (line, widths) in enumerate(zip(self.lines, self.widths)):
            block, row = divmod(n, self._rows) if self.table else (0, n)
            if self.table:
                widths = self.columns
                x = box.left() + self._pad + block * (
                    self._block + 2 * self._gap)
            else:
                x = box.center().x() - self._line_width(widths) / 2
            top = box.top() + self._edge + row * self._row
            for cell, wide in zip(line, widths):
                self._draw_cell(painter, cell,
                                QRectF(x, top, wide, self._row))
                x += wide + self._gap

    def _draw_cell(self, painter, cell: Cell, box: QRectF) -> None:
        if cell.what == "sign":
            draw_sign(painter, self.sheet, box.center(),
                      cell.text == "stands", cell.light)
        elif not cell.text:
            return
        elif cell.what == "group":
            high = self._high(cell) - 0.3 * self.sheet.tm
            draw_letter(painter, self.sheet, QRectF(
                box.left(), box.center().y() - high / 2, self._width(cell),
                high), cell.text, cell.color, cell.size)
        elif cell.what == "type":
            draw_round_code(painter, self.sheet, box, cell.text, cell.size)
        else:
            painter.setPen(QColor(cell.color or STAGE_PLOT["ink"]))
            painter.setFont(self.sheet.font(cell.size, cell.bold))
            painter.drawText(box, int(
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
                | Qt.TextFlag.TextDontClip), cell.text)


def draw_round_code(painter, sheet, box: QRectF, code: str,
                    size: float) -> None:
    """The letter of a type in a text: in a circle, like a lens."""
    high = sheet.line_of(size, True) - 0.3 * sheet.tm
    lens = QRectF(box.left(), box.center().y() - high / 2, box.width(), high)
    painter.setPen(_ink_pen(sheet, 0.15))
    painter.setBrush(QColor(STAGE_PLOT["paper"]))
    painter.drawRoundedRect(lens, high / 2, high / 2)
    painter.setPen(QColor(STAGE_PLOT["ink"]))
    painter.setFont(sheet.font(size, bold=True))
    painter.drawText(lens, int(Qt.AlignmentFlag.AlignCenter), code)


def draw_sign(painter, sheet, at: QPointF, stands: bool,
              light: Optional[float]) -> None:
    """A small lamp for the table of a stack: with the second edge when it
    stands, and with its arrow."""
    tm = sheet.tm
    painter.setPen(_ink_pen(sheet, 0.18))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    sizes = (0.4, 0.9) if stands else (0.7,)
    for half in sizes:
        half *= tm
        painter.drawRect(QRectF(at.x() - half, at.y() - half,
                                2 * half, 2 * half))
    if light is not None:
        way = QPointF(cos(radians(light)), sin(radians(light)))
        start = sizes[-1] / max(abs(way.x()), abs(way.y()))
        draw_arrow(painter, sheet, QLineF(
            at + way * start * tm, at + way * max(1.9, start + 0.8) * tm),
            0.2, 0.9 * tm / sheet.mm)


class Offer(NamedTuple):
    """A text that may stand at a lamp. ``cost`` is how many tm away the next
    better one would stand instead. ``complete``: it says all there is to
    say, if need be with a shorter name."""
    caption: Caption
    cost: float
    complete: bool = True


#: From all of it to the address alone: width of the name, letters, heights,
#: names, and the cost. The least important goes first.
STEPS = ((LONG_MM, True, True, True, 0.0),
         (SHORT_MM, True, True, True, 5.0),
         (SHORT_MM, False, True, True, 60.0),
         (SHORT_MM, False, False, True, 75.0),
         (SHORT_MM, False, False, False, 90.0))


def offers_of(sheet, config, stack: Stack, letters: dict, layers: dict,
              height_text, code_of=lambda fixture: "") -> list:
    """What can stand at a lamp, the best first: the letters of its groups
    with its number or name, and below address, layer (L1) and height. In the
    table of a stack each lamp is a line that begins with its height. Where
    there is no room it is less, at last only the address, with the letter of
    the type (``code_of``) where the symbol does not show it."""
    offers, seen = [], []
    for wide, with_groups, with_height, with_name, cost in STEPS:
        lines = _lines_of(
            sheet, config, stack, letters if with_groups else {}, layers,
            height_text if with_height else None,
            wide * sheet.tm if with_name else 0.0, code_of)
        if lines in seen:
            continue        # there was nothing to leave out
        # A shorter name is as complete.
        complete = not offers or _whats(lines) == _whats(seen[0])
        seen.append(lines)
        if len(stack.lamps) == 1:
            offers.append(Offer(Caption(sheet, lines), cost, complete))
            continue
        offers.append(Offer(Caption(sheet, lines, True), cost, complete))
        if len(lines) > FEWER_ROWS:
            offers.append(Offer(Caption(sheet, lines, True, FEWER_ROWS),
                                cost + 2.0, complete))
    return offers


def _whats(lines) -> list:
    return [[cell.what for cell in line if cell.text] for line in lines]


def _lines_of(sheet, config, stack: Stack, letters: dict, layers: dict,
              height_text, name_width: float, code_of) -> list:
    def groups(lamp):
        return [Cell("group", letters[name], LETTER, True,
                     config.groups[name].color)
                for name in lamp.fixture.groups if name in letters]

    def name(lamp):
        number = lamp.fixture.number
        if not name_width:
            return []
        return [Cell("name", str(number), NUMBER, True) if number else Cell(
            "name", sheet.shortened(lamp.fixture.name, NAME, False,
                                    name_width), NAME)]

    def address(lamp):
        return Cell("address",
                    f"U{lamp.fixture.universe}.{lamp.fixture.address}",
                    ADDRESS, True)

    def layer(lamp):
        return Cell("layer", layers.get(lamp.fixture.layer or "", "")
                    if height_text else "", SECOND)

    def code(lamp):
        text = code_of(lamp.fixture)
        return [Cell("type", text, SECOND, True)] if text else []

    if len(stack.lamps) == 1:
        lamp, = stack.lamps
        below = [address(lamp), *code(lamp), layer(lamp), Cell(
            "height", height_text(lamp.fixture) if height_text else "",
            SECOND)]
        return [line for line in (
            groups(lamp) + name(lamp), [c for c in below if c.text]) if line]
    most = max(len(groups(lamp)) for lamp in stack.lamps)
    lines = []
    for lamp in stack.lamps:
        boxes = groups(lamp)
        boxes += [Cell("group", "", LETTER)] * (most - len(boxes))
        height = [Cell("height", height_text(lamp.fixture, always=True),
                       SECOND)] if height_text else []
        sign = [Cell("sign", "stands" if lamp.stands else "hangs", 0,
                     light=lamp.light)] if stack.mixed and name_width else []
        lines.append([*height, *sign, *boxes, *name(lamp), address(lamp),
                      *code(lamp), layer(lamp)])
    if not any(line[-1].text for line in lines):
        lines = [line[:-1] for line in lines]
    return lines
