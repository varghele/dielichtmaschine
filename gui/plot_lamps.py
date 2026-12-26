"""The lamps on the printed plot: symbols, signs, stacks and group letters.

A bar has the length and depth of its fixture file at the scale of the page
(utils/fixture_size.py), any other lamp its symbol, as wide as the narrower
side of its body and never too small to be read. All signs work in black and
white:

- a line out of the symbol shows where the light goes. A lamp that shines
  straight down or up has none.
- a lamp that stands has a second edge around it.
- lamps in one place are one symbol with their number beside it, and a small
  table from the top down.
- the letter of a group stands in a box in the colour of the group, at the
  lamp and in the legend. The box keeps it apart from number and address.
"""

import re
from math import atan2, cos, degrees, hypot, inf, radians, sin
from typing import NamedTuple, Optional

from PyQt6.QtCore import QLineF, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QPainterPath, QPen, QTransform

from config.models import primary_group
from gui.theme_tokens import STAGE_PLOT
from utils.fixture_size import Footprint, footprint
from utils.free_places import stacks_of
from utils.orientation import (
    BAR_TYPES, PLAN_VERTICAL, mounting_sign, plan_axes, preset_angles)

#: The smallest symbol of a lamp, and the smallest side of a bar.
SYMBOL_MM, BAR_MM = 4.0, 2.0
#: The line where the light goes, and how far out the second edge is.
TICK_MM, EDGE_MM = 2.2, 0.7
PEN_MM = 0.25
#: Pixels of a bar are drawn down to this size, else fewer of them.
CELL_MM = 1.1
#: The pixels of a bar whose file does not say how many it has.
USUAL_CELLS = {"PIXELBAR": 6, "SUNSTRIP": 5}

#: Without I and O, which look like numbers.
LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"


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
    letters, size = {}, len(LETTERS)
    for n, name in enumerate(names):
        letters[name] = (LETTERS[n // size - 1] if n >= size else "") \
            + LETTERS[n % size]
    return letters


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
        """Some of them stand and others do not."""
        return len({lamp.stands for lamp in self.lamps}) > 1


def stacks(config, fixtures) -> list:
    """All printed lamps, the lowest first, so that a higher one is drawn
    over it."""
    lamps = [lamp_of(config, fixture) for fixture in fixtures]
    return [Stack([lamps[n] for n in stack]) for stack in reversed(stacks_of(
        [(lamp.fixture.x, lamp.fixture.y, lamp.z) for lamp in lamps]))]


# -- symbols -----------------------------------------------------------------

class Symbol(NamedTuple):
    """A stack on the page. ``body`` is not turned and has its middle at 0/0,
    ``turn`` brings it to its place. ``outline`` is the whole symbol with its
    edges, ``count`` the box of the number or None."""
    stack: Stack
    turn: QTransform
    body: QRectF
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
    ticks = {}
    for each in stack.lamps:
        if each.light is not None:
            ticks.setdefault(round(each.light) % 360, each.light)
    lines = []
    for light in ticks.values():
        way = radians(light - seen.angle)
        x, y = cos(way), sin(way)
        start = whole.width() / 2 if _is_round(kind) else min(
            half / abs(part) if abs(part) > 1e-6 else inf for half, part in
            ((whole.width() / 2, x), (whole.height() / 2, y)))
        end = start + TICK_MM * mm
        lines.append(turn.map(QLineF(start * x, start * y, end * x, end * y)))
    outline = turn.map(outline)
    count = None
    if len(stack.lamps) > 1:
        corner = outline.boundingRect().topRight()
        text = str(len(stack.lamps))
        wide = sheet.width_of(text, 2.0, bold=True) + 1.0 * mm
        high = 2.5 * mm
        count = QRectF(corner.x() - 0.3 * mm, corner.y() - high + 0.3 * mm,
                       max(wide, high), high)
    return Symbol(stack, turn, body, outline, lines, count)


def draw_symbol(painter, sheet, symbol: Symbol) -> None:
    mm, lamp = sheet.mm, symbol.stack.top
    ink = QColor(STAGE_PLOT["ink"])
    pen = QPen(ink, PEN_MM * mm, Qt.PenStyle.SolidLine,
               Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.MiterJoin)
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
        _draw_lens(painter, sheet, body, kind)
    painter.restore()
    pen.setWidthF(0.35 * mm)
    painter.setPen(pen)
    for tick in symbol.ticks:
        painter.drawLine(tick)
    if symbol.count is not None:
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ink)
        painter.drawRect(symbol.count)
        painter.setPen(QColor(STAGE_PLOT["paper"]))
        painter.setFont(sheet.font(2.0, bold=True))
        painter.drawText(symbol.count, int(Qt.AlignmentFlag.AlignCenter),
                         str(len(symbol.stack.lamps)))


def _tint(color) -> QColor:
    """A light shade of a group colour: the lines on it stay clear."""
    color, share = QColor(color), 0.55
    return QColor.fromRgbF(*(share * part + 1 - share for part in (
        color.redF(), color.greenF(), color.blueF())))


def _draw_lens(painter, sheet, body: QRectF, kind: str) -> None:
    """What tells the types apart: a spot has a dot in its lens."""
    middle, half = body.center(), body.width() / 2
    if kind in ("PAR", "WASH", "MH"):
        size = half * (0.5 if kind == "PAR" else 0.66)
        painter.drawEllipse(middle, size, size)
    if kind == "MH":
        painter.setBrush(QColor(STAGE_PLOT["ink"]))
        painter.drawEllipse(middle, half * 0.16, half * 0.16)
    elif kind not in ("PAR", "WASH"):
        painter.setPen(QColor(STAGE_PLOT["ink"]))
        painter.setFont(sheet.font(0.7 * body.height() / sheet.mm))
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

#: The sizes of the first line, of the second one and of a letter, in mm.
FIRST, SECOND, LETTER = 2.2, 2.0, 1.9
#: From one line to the next, and between two texts of a line.
LINE_MM, GAP_MM = 2.75, 1.0
#: So many lamps are one column of the table of a stack.
ROWS = 12


class Cell(NamedTuple):
    """A piece of the text at a lamp. ``what`` is "group", "name" (the
    number, if the lamp has one), "address", "layer", "height" or "sign"."""
    what: str
    text: str
    size: float
    bold: bool = False
    color: object = None


class Caption:
    """The text of a lamp, or the table of a stack: lines of cells, measured
    in the fonts of the page. A table has columns and an edge."""

    def __init__(self, sheet, stack: Stack, lines: list):
        self.sheet, self.stack, self.lines = sheet, stack, lines
        self.table = len(stack.lamps) > 1
        mm = sheet.mm
        widths = [[self._width(cell) for cell in line] for line in lines]
        self.columns = [max((line[n] for line in widths if n < len(line)),
                            default=0) for n in range(max(map(len, widths)))]
        self.widths = widths
        self.blocks = -(-len(lines) // ROWS) if self.table else 1
        gap = GAP_MM * mm
        self._wide = sum(self.columns) + gap * (len(self.columns) - 1) \
            if self.table else max(
                sum(line) + gap * (len(line) - 1) for line in widths)
        rows = min(ROWS, len(lines)) if self.table else len(lines)
        self.width = self.blocks * self._wide \
            + (self.blocks - 1) * 2 * gap + 1.0 * mm
        self.height = rows * LINE_MM * mm + (0.6 * mm if self.table else 0)

    def _width(self, cell: Cell) -> float:
        if cell.what == "sign":
            return 2.0 * self.sheet.mm
        wide = self.sheet.width_of(cell.text, cell.size, cell.bold) \
            if cell.text else 0.0
        if cell.what == "group" and cell.text:
            wide = max(wide + 0.8 * self.sheet.mm, 2.3 * self.sheet.mm)
        return wide

    def draw(self, painter, box: QRectF) -> None:
        mm = self.sheet.mm
        if self.table:
            painter.setPen(QPen(QColor(STAGE_PLOT["gray"]), 0.15 * mm))
            painter.setBrush(QColor(STAGE_PLOT["paper"]))
            painter.drawRect(box)
        for n, (line, widths) in enumerate(zip(self.lines, self.widths)):
            block, row = divmod(n, ROWS) if self.table else (0, n)
            x = box.left() + 0.5 * mm + block * (
                self._wide + 2 * GAP_MM * mm)
            if self.table:
                widths = self.columns
            else:
                x = box.center().x() - (
                    sum(widths) + GAP_MM * mm * (len(widths) - 1)) / 2
            top = box.top() + row * LINE_MM * mm + (
                0.3 * mm if self.table else 0)
            for cell, wide in zip(line, widths):
                self._draw_cell(painter, cell, QRectF(
                    x, top, wide, LINE_MM * mm))
                x += wide + GAP_MM * mm

    def _draw_cell(self, painter, cell: Cell, box: QRectF) -> None:
        mm = self.sheet.mm
        if cell.what == "sign":
            draw_sign(painter, self.sheet, box.center(), cell.text == "stands")
        elif not cell.text:
            return
        elif cell.what == "group":
            wide = self._width(cell)
            draw_letter(painter, self.sheet, QRectF(
                box.left(), box.center().y() - 1.15 * mm, wide, 2.3 * mm),
                cell.text, cell.color, cell.size)
        else:
            painter.setPen(QColor(STAGE_PLOT["ink"]))
            painter.setFont(self.sheet.font(cell.size, cell.bold))
            painter.drawText(box, int(
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                cell.text)


def draw_sign(painter, sheet, at: QPointF, stands: bool) -> None:
    """A small lamp for the table of a stack: with the second edge when it
    stands."""
    mm = sheet.mm
    painter.setPen(QPen(QColor(STAGE_PLOT["ink"]), 0.18 * mm))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    for half in ((0.4, 0.9) if stands else (0.7,)):
        painter.drawRect(QRectF(at.x() - half * mm, at.y() - half * mm,
                                2 * half * mm, 2 * half * mm))


def caption_of(sheet, config, stack: Stack, letters: dict, layers: dict,
               height_text) -> Caption:
    """What stands at a lamp: the letters of its groups with its number or
    name, and below address, layer (L1) and height. In the table of a stack
    each lamp is a line that begins with its height."""
    def groups(lamp):
        return [Cell("group", letters[name], LETTER, True,
                     config.groups[name].color)
                for name in lamp.fixture.groups if name in letters]

    def name(lamp):
        return Cell("name", str(lamp.fixture.number or lamp.fixture.name),
                    FIRST, True)

    def address(lamp):
        return Cell("address",
                    f"U{lamp.fixture.universe}.{lamp.fixture.address}", SECOND)

    def layer(lamp):
        return Cell("layer", layers.get(lamp.fixture.layer or "", ""), SECOND)

    if len(stack.lamps) == 1:
        lamp, = stack.lamps
        below = [address(lamp), layer(lamp), Cell(
            "height", height_text(lamp.fixture), SECOND)]
        return Caption(sheet, stack, [
            groups(lamp) + [name(lamp)], [c for c in below if c.text]])
    most = max(len(groups(lamp)) for lamp in stack.lamps)
    lines = []
    for lamp in stack.lamps:
        boxes = groups(lamp)
        boxes += [Cell("group", "", LETTER)] * (most - len(boxes))
        sign = [Cell("sign", "stands" if lamp.stands else "hangs", 0)] \
            if stack.mixed else []
        lines.append([
            Cell("height", height_text(lamp.fixture, always=True), SECOND),
            *sign, *boxes, name(lamp), address(lamp), layer(lamp)])
    if not any(line[-1].text for line in lines):
        lines = [line[:-1] for line in lines]
    return Caption(sheet, stack, lines)
