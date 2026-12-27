"""Finds what lies on each other on a printed plot.

``Pencil`` is a painter that notes the ink of every text that is drawn, as an
area on the page. ``overlaps(sheet)`` compares it with all other texts, the
symbols, the outline of the stage, the marks, the lines from texts to their
things and the edge of the page. A text without a line has to be nearer to its
own lamp than to any other. It does not ask ``Shapes`` of gui/plot_sheet.py,
which is what the places of the texts were chosen by, and it has its own way
to compare two areas.
"""

from itertools import combinations
from typing import NamedTuple

from PyQt6.QtCore import QLineF, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QFontMetricsF, QImage, QPainter, QPolygonF

from gui.plot_patch import PatchPages
from gui.stage_plot import DPI, StagePlotRenderer

MM = DPI / 25.4     # pixels, as in every file
#: Two areas may touch: this much of a pixel does not count.
HAIR = 0.3


class Text(NamedTuple):
    text: str
    ink: list       # its corners on the page
    room: QRectF    # the box it was drawn into, not turned


class Pencil(QPainter):

    def __init__(self, image):
        super().__init__(image)
        self.drawn = []

    def drawText(self, rect, flags, text):
        super().drawText(rect, flags, text)
        rect = QRectF(rect)
        fits = QFontMetricsF(self.font())
        ink = fits.tightBoundingRect(text)
        if ink.isEmpty():
            return
        left = rect.left()
        if flags & int(Qt.AlignmentFlag.AlignRight):
            left = rect.right() - fits.horizontalAdvance(text)
        elif flags & int(Qt.AlignmentFlag.AlignHCenter):
            left = rect.center().x() - fits.horizontalAdvance(text) / 2
        base = rect.center().y() - fits.height() / 2 + fits.ascent()
        self.drawn.append(Text(text, corners(self.transform().map(
            QPolygonF(ink.translated(left, base)))), rect))


def corners(shape) -> list:
    """The corners of a convex shape."""
    if isinstance(shape, QRectF):
        shape = QPolygonF(shape)
    points = [(point.x(), point.y()) for point in shape]
    return points[:-1] if len(points) > 1 and points[0] == points[-1] \
        else points


def on_each_other(one: list, other: list) -> bool:
    """Whether two convex areas overlap: there is no line between them."""
    for area in (one, other):
        for (x, y), (x2, y2) in zip(area, area[1:] + area[:1]):
            length = ((x2 - x) ** 2 + (y2 - y) ** 2) ** 0.5
            if length < 1e-9:
                continue
            across = (y - y2) / length, (x2 - x) / length
            spans = [[a * across[0] + b * across[1] for a, b in points]
                     for points in (one, other)]
            if max(spans[0]) <= min(spans[1]) + HAIR \
                    or max(spans[1]) <= min(spans[0]) + HAIR:
                return False
    return True


def apart(one: list, other: list) -> float:
    """How far two convex areas are from each other."""
    if on_each_other(one, other):
        return 0.0

    def far(point, start, end):
        way = QPointF(*end) - QPointF(*start)
        off = QPointF(*point) - QPointF(*start)
        share = QPointF.dotProduct(off, way) / max(
            QPointF.dotProduct(way, way), 1e-9)
        off -= way * min(1.0, max(0.0, share))
        return (off.x() ** 2 + off.y() ** 2) ** 0.5
    return min(far(point, *side) for area, points in ((one, other),
                                                      (other, one))
               for side in zip(area, area[1:] + area[:1]) for point in points)


def _line(line) -> list:
    """A line as a very thin area."""
    aside = line.normalVector().unitVector()
    off = QPointF(aside.dx(), aside.dy())
    return [(p.x(), p.y()) for p in (
        line.p1() + off, line.p2() + off, line.p2() - off, line.p1() - off)]


class Sheet(NamedTuple):
    plot: StagePlotRenderer
    texts: list
    page: QRectF


def draw(config, paper="A4", show_marks=True, **options) -> Sheet:
    """The plot as a picture has it, with the marks: they need room, too."""
    return pages(config, paper, picture=True, show_marks=show_marks,
                 **options)[0]


def pages(config, paper="A4", picture=False, title="rig", **options) -> list:
    """All pages of the PDF, each on a painter of its own, or the one of a
    ``picture``."""
    plot = StagePlotRenderer(config, title, **options)
    patch = None if picture else PatchPages(plot, MM)
    wide, high = (mm * MM for mm in plot.size_mm(paper))
    texts = [_drawn(lambda painter: plot._paint(
        painter, wide, high, MM, patch))]
    found = [Sheet(plot, texts[0], QRectF(0, 0, wide, high))]
    for n in range(patch.count if patch else 0):
        found.append(Sheet(plot, _drawn(
            lambda painter: patch.draw(painter, n)), patch.sheet.page))
    return found


def _drawn(draw_on) -> list:
    # Nobody looks at the picture: what is drawn outside of it costs nothing.
    image = QImage(8, 8, QImage.Format.Format_ARGB32)
    image.fill(QColor("white"))
    painter = Pencil(image)
    try:
        draw_on(painter)
    finally:
        painter.end()       # an open one takes the process down
    return painter.drawn


def on_texts(sheet: Sheet) -> list:
    """Which texts lie on each other or run off the page: all there is to
    ask of a page of nothing but texts."""
    _plot, texts, page = sheet
    paper = page.adjusted(7 * MM, 7 * MM, -7 * MM, -7 * MM)
    wrong = [f"{text.text!r} runs off the page" for text in texts
             if not all(paper.contains(QPointF(*corner))
                        for corner in text.ink)]
    return wrong + [f"{one.text!r} lies on {other.text!r}"
                    for one, other in combinations(texts, 2)
                    if on_each_other(one.ink, other.ink)]


def overlaps(sheet: Sheet) -> list:
    """What is wrong on a page, in words. [] for a good one."""
    plot, texts, _page = sheet
    wrong = on_texts(sheet)

    things = []
    for symbol in plot.symbols:
        name = symbol.stack.top.fixture.name
        things.append((f"the lamp {name!r}", corners(
            symbol.outline.toFillPolygon())))
        things += [(f"the light of {name!r}", _line(tick))
                   for tick in symbol.ticks]
        if symbol.count is not None:
            things.append((f"the number of {name!r}", corners(symbol.count)))
    config, at = plot.config, plot.sheet.at
    wide, deep = config.stage_width / 2, config.stage_height / 2
    ends = [at(-wide, -deep), at(wide, -deep), at(wide, deep),
            at(-wide, deep)]
    half = 0.2 * MM
    for one, two in zip(ends, ends[1:] + ends[:1]):
        things.append(("the edge of the stage", corners(QRectF(
            one, two).normalized().adjusted(-half, -half, half, half))))
    for name, spot in config.spots.items():
        middle, size = at(spot.x, spot.y), 1.2 * MM
        if plot.show_marks and plot.area.contains(middle):
            things.append((f"the mark {name!r}", corners(QRectF(
                middle.x() - size, middle.y() - size, 2 * size, 2 * size))))
    # What stands at the lower edge instead of at its place, and the line
    # above it, which may only have its own text on it.
    far = []
    for element in plot.far:
        box, = (shape.box for shape in plot.shapes.of("element")
                if shape.owner is element)
        far.append(box)
        things.append((f"the box of {element.label!r}", corners(box)))

    def name_of(owner):
        return owner.top.fixture.name if hasattr(owner, "top") \
            else getattr(owner, "label", owner)

    lines = [(name_of(placed.label.owner), placed)
             for placed in plot.leaders]
    assert {id(placed) for placed in plot.leaders} >= {
        id(placed) for placed in plot.captions if placed.line is not None}
    # What stands in a symbol on purpose: how many lamps it is, and the
    # question mark of a type nobody knows. Then the numbers of what stands at
    # the lower edge.
    counts = [symbol.count for symbol in plot.symbols
              if symbol.count is not None] + far
    for text in texts:
        if text.text == "?":
            continue
        own = letter_in(sheet, text)
        if own is not None:
            # In its own lamp, over what that covers, and under nothing.
            above = plot.symbols[own + 1:]
            wrong += [f"{text.text!r} lies on {what}" for what, area in [
                *((f"the lamp {symbol.stack.top.fixture.name!r}", corners(
                    symbol.outline.toFillPolygon())) for symbol in above),
                *(("an arrow", _line(tick)) for symbol in plot.symbols
                  for tick in symbol.ticks)]
                if on_each_other(text.ink, area)]
            continue
        for what, area in things:
            if on_each_other(text.ink, area) and not (
                    text.room in counts and area == corners(text.room)):
                wrong.append(f"{text.text!r} lies on {what}")
        for name, placed in lines:
            if on_each_other(text.ink, _line(placed.line)):
                wrong.append(f"the line of {name!r} crosses {text.text!r}")
    for (name, placed), (other, second) in combinations(lines, 2):
        if on_each_other(_line(placed.line), _line(second.line)):
            wrong.append(f"the lines of {name!r} and {other!r} cross")
    symbols = [(symbol, corners(symbol.outline.toFillPolygon()))
               for symbol in plot.symbols]
    hidden = {id(symbol.stack): [other.stack for other in above]
              for symbol, above in zip(plot.symbols, plot.hidden)}
    for name, placed in lines:
        line, owner = _line(placed.line), placed.label.owner
        # From under another lamp, or from a mark on one, it has to go over
        # that.
        over = hidden.get(id(owner), [])
        if isinstance(owner, str):
            middle = at(config.spots[owner].x, config.spots[owner].y)
            size = 1.6 * MM
            mark = corners(QRectF(middle.x() - size, middle.y() - size,
                                  2 * size, 2 * size))
            over = [symbol.stack for symbol, area in symbols
                    if on_each_other(mark, area)]
        for symbol, area in symbols:
            if symbol.stack is not owner \
                    and not any(symbol.stack is one for one in over) \
                    and on_each_other(line, area):
                wrong.append(f"the line of {name!r} crosses "
                             f"{symbol.stack.top.fixture.name!r}")
            if symbol.count is not None and on_each_other(
                    line, corners(symbol.count)):
                wrong.append(f"the line of {name!r} crosses the number of "
                             f"{symbol.stack.top.fixture.name!r}")
    for placed in plot.captions:
        if placed.line is not None:
            continue
        box, own, others = corners(placed.box), [], []
        for symbol, area in symbols:
            gap = apart(box, area)
            if symbol.count is not None:
                gap = min(gap, apart(box, corners(symbol.count)))
            (own if symbol.stack is placed.label.owner else others).append(
                (gap, symbol.stack.top.fixture.name))
        nearest = min(others, default=(1e9, ""))
        if nearest[0] < own[0][0] - 0.3 * MM:
            wrong.append(f"the text of {own[0][1]!r} is nearer to "
                         f"{nearest[1]!r}")
    return wrong


def letter_in(sheet: Sheet, text: Text):
    """The place in ``plot.symbols`` of the lamp whose type this letter in its
    lens is, None for any other text."""
    if len(text.text) > 2 or not text.text.islower():
        return None
    middle = text.room.center()
    return next((n for n, symbol in reversed(list(enumerate(
        sheet.plot.symbols))) if QLineF(symbol.turn.map(
            QPointF(0, 0)), middle).length() < HAIR), None)


def without_type(sheet: Sheet) -> list:
    """The lamps of which the page does not say which type of the lamp key
    they are: neither in their lens nor in their text."""
    plot = sheet.plot
    # A lens speaks for all lamps in that place when they are alike.
    seen = {id(lamp.fixture): text.text for text in sheet.texts
            for n in [letter_in(sheet, text)] if n is not None
            for lamp in plot.symbols[n].stack.lamps}
    said = {}
    for placed in plot.captions:
        for lamp, line in zip(placed.label.owner.lamps,
                              placed.offer.caption.lines
                              if placed.offer.caption.table else
                              [sum(placed.offer.caption.lines, [])]):
            said[id(lamp.fixture)] = next(
                (cell.text for cell in line if cell.what == "type"), None)
    return [lamp.name for lamp in plot.fixtures() if plot.codes.of(lamp)
            not in (seen.get(id(lamp)), said.get(id(lamp)))]


def unnamed_lamps(sheet: Sheet) -> int:
    """How many lamps have no address on the page."""
    there = {text.text for text in sheet.texts}
    return sum(f"U{lamp.universe}.{lamp.address}" not in there
               for lamp in sheet.plot.fixtures())
