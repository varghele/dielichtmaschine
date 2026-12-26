"""The texts at the lamps and trusses of the stage plan: which ones there is
room for, and where they stand (finding 36 of docs/stage-setup-plan.md).

A lamp with a number shows it, and its address below; one without shows the
end of its name, where the names of a rig differ, and its height. A truss
has its name once, beside it and turned like it, never upside down.

No text lies on another one, nor on a lamp. The lamps of a truss, or those
that stand close together, are one row and all show equally much (LEVELS):
as much as there is room for at each of them. The texts are as large at every
zoom, or grow slower than the plan, so more of them appear when the user zooms
in.

``draw`` belongs into every picture. The places are worked out anew only when
something they depend on has changed, and not while something is dragged: then
each text goes along with its lamp, and none comes, goes or jumps.
"""

from functools import lru_cache
from math import atan2, cos, degrees, floor, hypot, radians, sin

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QFontMetricsF, QTransform

from gui.stage_items import small_font
from utils.stage_element_catalog import is_tower, is_truss
from utils.truss_shape import shape_of

#: What the lamps of a row show, from much to little: whether there is a
#: second line, the address or the height, and how wide a name may be.
LEVELS = ((True, 130), (True, 80), (True, 54), (False, 54), (False, 36),
          (False, 20))
#: The sizes of the first line, of the second one, and of a truss. In a
#: smaller one a 6 in an address looks like a 0.
FIRST, SECOND, TRUSS = 7, 7, 7
LINE = 11       # px, from one line to the next
GAP = 2         # px, between a text and what is beside it
CELL = 96       # of the table of what is where, in pixels of the plan
#: Lamps this close to each other are one row, in pixels of their texts:
#: beside each other as wide as the longest text, above each other as high.
ROW = (60, 45)

BELOW, ABOVE, RIGHT, LEFT = (0, 1), (0, -1), (1, 0), (-1, 0)


@lru_cache(maxsize=None)
def _metrics(size: int) -> QFontMetricsF:
    return QFontMetricsF(small_font(size))


@lru_cache(maxsize=8192)
def _width(text: str, size: int) -> float:
    return _metrics(size).horizontalAdvance(text)


@lru_cache(maxsize=4096)
def end_of(name: str, width: float, size: int = FIRST) -> str:
    """As much of the end of a name as fits, from the start of a word if
    there is one: the end tells the lamps of a rig apart."""
    if _width(name, size) <= width:
        return name
    for starts_word in (True, False):
        for n in range(1, len(name)):
            text = "…" + name[n:].lstrip()
            if (name[n - 1] == " " or not starts_word) \
                    and _width(text, size) <= width:
                return text
    return "…" + name[-1:]


def _lines(item, level: int) -> tuple:
    """What a lamp shows: one text or two."""
    second, width = LEVELS[level]
    number, lamp = item.shown("number"), item.fixture
    if number is not None:
        return (str(number), f"{lamp.universe}.{lamp.address:03d}") \
            if second else (str(number),)
    name = end_of(item.fixture_name, width)
    if not second:
        return (name,)
    height = f"Z {item.shown('z_height'):.1f}m"
    # The layer of a truss has its name, which stands at the truss.
    if item.shown("layer") and not item.shown("docked_to"):
        height += f" · {end_of(item.shown('layer'), 70, SECOND)}"
    return name, height


def _size(lines) -> tuple:
    return (max(_width(text, size) for text, size in zip(
        lines, (FIRST, SECOND))), LINE * len(lines))


class _Taken:
    """The boxes (left, top, right, bottom) that something stands in."""

    def __init__(self):
        self._cells = {}
        self.edge = None    # nothing is free beyond this one

    @staticmethod
    def _of(box) -> list:
        left, top, right, bottom = (int(edge // CELL) for edge in box)
        if left == right:
            if top == bottom:
                return [(left, top)]
            return [(left, y) for y in range(top, bottom + 1)]
        return [(x, y) for x in range(left, right + 1)
                for y in range(top, bottom + 1)]

    def add(self, box) -> None:
        for cell in self._of(box):
            self._cells.setdefault(cell, []).append(box)

    def free(self, box) -> bool:
        left, top, right, bottom = box
        edge = self.edge
        if edge and (left < edge[0] or top < edge[1] or right > edge[2]
                     or bottom > edge[3]):
            return False
        for cell in self._of(box):
            for other in self._cells.get(cell, ()):
                if other[0] < right and other[2] > left \
                        and other[1] < bottom and other[3] > top:
                    return False
        return True


def _beside(place, box, side, size, gap) -> tuple:
    """The box of a text of this size at one side of a lamp."""
    (x, y), (left, top, right, bottom), (wide, high) = place, box, size
    if side[0]:
        at = right + gap if side is RIGHT else left - gap - wide
        return at, y - high / 2, at + wide, y + high / 2
    at = bottom if side is BELOW else top - high
    return x - wide / 2, at, x + wide / 2, at + high


class _Label:
    """The text of one lamp. ``dx, dy``: from the lamp to the middle of the
    text, or of its edge at the lamp when it stands beside it."""

    def __init__(self, item, level, side, box, place):
        self.item, self.level, self.side = item, level, side
        self.dx = (box[0] + box[2] - side[0] * (box[2] - box[0])) / 2 \
            - place[0]
        self.dy = (box[1] + box[3]) / 2 - place[1]


class _TrussName:
    """The name of a truss. ``dx, dy``: from the truss to its middle."""

    def __init__(self, item, angle, dx, dy):
        self.item, self.angle, self.dx, self.dy = item, angle, dx, dy


class PlanLabels:
    def __init__(self, view):
        self.view = view
        self.labels, self.names = [], []
        self._key = None
        self._t = 1.0       # how large a pixel of a text is on the plan

    # -- when --------------------------------------------------------------

    def follow(self) -> None:
        """Work the places out again if they may have changed."""
        view = self.view
        if view._drag is not None and self._key is not None:
            return
        zoom = view.transform().m11() or 1.0
        lamps = [item for item in view.fixtures.values()
                 if item.isVisible() and not item.covered
                 and not item.left_out]
        elements = [item for item in view.stage_element_items
                    if item.isVisible() and item.element.label]
        marks = [item for item in view.spots.values() if item.isVisible()]
        key = (zoom, [
            (item, item.x(), item.y(), item.here, item.ghosted, item.number,
             item.fixture_name, item.z_height, item.layer, item.docked_to,
             item.rotation_angle, item.pitch, item.roll, item.fixture_type,
             item.fixture.universe, item.fixture.address) for item in lamps
        ], [(item, item.x(), item.y(), item.ghosted, e.label, e.rotation,
             e.width, e.depth) for item in elements for e in (item.element,)
            ], [(item, item.x(), item.y(), item.name) for item in marks])
        if key == self._key:
            return
        self._key = key
        self._t = 1 / zoom if zoom < 1 else zoom ** -0.5
        self._work_out(lamps, elements, marks)

    # -- where -------------------------------------------------------------

    def _work_out(self, lamps, elements, marks) -> None:
        taken, places, boxes = _Taken(), {}, {}
        for item in lamps:
            x, y = places[item] = item.x(), item.y()
            box = item.marks_box()
            boxes[item] = (x + box.left(), y + box.top(),
                           x + box.right(), y + box.bottom())
            taken.add(boxes[item])
        for item in (*marks, *(e for e in elements
                               if not is_truss(e.element.kind))):
            box = item.boundingRect().translated(item.pos())
            if item in marks or item.element.label:
                # Of an element only its text: lamps stand on a riser.
                top = box.top() if item in marks else box.bottom() - 13
                taken.add((box.left(), top, box.right(), box.bottom()))
        trusses = {item.element.element_id: item for item in elements
                   if is_truss(item.element.kind)}
        self.names = [self._place_name(item, taken, [
            boxes[lamp] for lamp in lamps
            if lamp.docked_to == item.element.element_id])
            for item in trusses.values()]
        self.labels = []
        for row, truss in self._rows(lamps, places):
            self.labels += self._place_row(row, truss, places, boxes, taken)

    def _rows(self, lamps, places) -> list:
        """[(lamps, their truss or None)], those that are not locked first:
        a locked one never takes the room of another."""
        of_view = {item.element.element_id: item
                   for item in self.view.stage_element_items}
        rows, loose = {}, []
        for item in lamps:
            truss = of_view.get(item.docked_to)
            if truss is not None and is_truss(truss.element.kind):
                rows.setdefault((item.ghosted, item.docked_to), (
                    [], truss))[0].append(item)
            else:
                loose.append(item)
        found = list(rows.values())
        found += [(row, None) for row in self._close(loose, places)]
        return sorted(found, key=lambda row: row[0][0].ghosted)

    def _close(self, lamps, places) -> list:
        """The rows among lamps that hang on nothing."""
        wide, high = ROW[0] * self._t, ROW[1] * self._t
        wide, high = max(wide, 40), max(high, 40)
        cells = {}
        for item in lamps:
            x, y = places[item]
            cells.setdefault((floor(x / wide), floor(y / high)),
                             []).append(item)
        rows, seen = [], set()
        for first in lamps:
            if first in seen:
                continue
            seen.add(first)
            row, todo = [], [first]
            while todo:
                item = todo.pop()
                row.append(item)
                x, y = places[item]
                a, b = floor(x / wide), floor(y / high)
                for cell in ((i, j) for i in (a - 1, a, a + 1)
                             for j in (b - 1, b, b + 1)):
                    for other in cells.get(cell, ()):
                        if other not in seen \
                                and other.ghosted == item.ghosted \
                                and abs(places[other][0] - x) < wide \
                                and abs(places[other][1] - y) < high:
                            seen.add(other)
                            todo.append(other)
            rows.append(row)
        return rows

    def _sides(self, row, truss, places) -> dict:
        """The sides a text may stand at, by lamp, the better one first: of
        a row across below it, of a column beside it, of a ring outside."""
        ring = truss is not None and shape_of(truss.element).closed
        sides = {}
        if ring:
            middle = truss.x(), truss.y()
            for item in row:
                x, y = (a - b for a, b in zip(places[item], middle))
                if abs(x) >= abs(y) * 0.6:
                    sides[item] = (RIGHT, LEFT) if x > 0 else (LEFT, RIGHT)
                else:
                    sides[item] = (BELOW, ABOVE) if y > 0 else (ABOVE, BELOW)
            return sides
        # Neighbours in the order across the plan and down it.
        nearest = dict.fromkeys(row, (1e9, True))
        for axis in (0, 1):
            order = sorted(row, key=lambda item: (
                places[item][axis], places[item][1 - axis]))
            for one, other in zip(order, order[1:]):
                x, y = (abs(a - b) for a, b in zip(places[one],
                                                   places[other]))
                near = (hypot(x, y), x >= y)
                nearest[one] = min(nearest[one], near)
                nearest[other] = min(nearest[other], near)
        for item in row:
            sides[item] = (BELOW, ABOVE, RIGHT, LEFT) if nearest[item][1] \
                else (RIGHT, LEFT, BELOW, ABOVE)
        return sides

    def _place_row(self, row, truss, places, boxes, taken) -> list:
        """The texts of one row, at the first level at which all of them
        have room. When there is none it is the last one, and those that
        have no room at any side are left out."""
        edge = self.view.scene.sceneRect()
        # A text beyond the plan would be cut, unless its lamp is there too.
        taken.edge = edge.getCoords() if all(
            edge.contains(*places[item]) for item in row) else None
        spots = [(item, places[item], boxes[item], sides) for item, sides
                 in self._sides(row, truss, places).items()]
        # A level that is too much says that those before it are, too.
        first, last, best = 0, len(LEVELS), None
        while first < last:
            level = (first + last) // 2
            found = self._at_level(spots, level, taken)
            if found is None:
                first = level + 1
            else:
                last, best = level, found
        if best is None:
            best = self._at_level(spots, len(LEVELS) - 1, taken, True)
        taken.edge = None
        for _label, box in best:
            taken.add(box)
        return [label for label, _box in best]

    def _at_level(self, spots, level, taken, leave_out=False):
        """[(label, box)] of a row, None when one of them has no room. A
        text may stand on the other side of its lamp because of something
        else, but not because of its neighbour in the row: such a row shows
        less, and stays calm."""
        t, own, found = self._t, _Taken(), []
        for item, place, around, sides in spots:
            wide, high = _size(_lines(item, level))
            for side in sides:
                box = _beside(place, around, side, (wide * t, high * t),
                              GAP * t)
                if not taken.free(box):
                    continue
                # A little room to the next text in the line.
                aside = 0 if side[0] else GAP * t
                if own.free((box[0] - aside, box[1], box[2] + aside,
                             box[3])):
                    own.add(box)
                    found.append((_Label(item, level, side, box, place),
                                  box))
                    break
                if not leave_out:
                    return None
            else:
                if not leave_out:
                    return None
        return found

    def _place_name(self, item, taken, lamps) -> _TrussName:
        """Beside the metal of a truss or beside the lamps on it, in the
        middle or at an end, above it before below it. That of a ring in its
        middle, if there is room."""
        element, t, ppm = item.element, self._t, self.view.pixels_per_meter
        wide, high = _width(element.label, TRUSS) * t, LINE * t
        shape = shape_of(element)
        half = shape.profile * ppm / 2 + 3      # the frame of a selected one
        turn = QTransform().rotate(element.rotation)
        if shape.closed or is_tower(element.kind):
            box = item.shape().boundingRect()
            line, length, angle = (0.0, 0.0), 0.0, 0.0
            half = box.height() / 2
        else:
            # The longer arm of a corner.
            ends = [turn.map(x * ppm, y * ppm)
                    for x, y in shape.longest]
            (x0, y0), (x1, y1) = ends
            line = (x0 + x1) / 2, (y0 + y1) / 2
            length = hypot(x1 - x0, y1 - y0)
            angle = (degrees(atan2(y1 - y0, x1 - x0)) + 90) % 180 - 90
        along = cos(radians(angle)), sin(radians(angle))
        up = along[1], -along[0]
        reach = half + GAP * t + high / 2
        ways = [0.0, -(length - wide) / 2, (length - wide) / 2] \
            if length > wide else [0.0]
        fars = [reach] if not lamps else [
            reach, max(half, 17) + GAP * t + high / 2,
            max(half, 24) + GAP * t + high / 2,
            max(half, 24) + 2 * GAP * t + high * 1.5]
        places = [(far, way, side) for far in fars for side in (1, -1)
                  for way in ways]
        if shape.closed:
            places.insert(0, (0.0, 0.0, 1))
        for far, way, side in (*places, (fars[-1], 0.0, 1)):
            x = line[0] + along[0] * way + up[0] * far * side
            y = line[1] + along[1] * way + up[1] * far * side
            pieces = _pieces(item.x() + x, item.y() + y, along, wide, high)
            if all(map(taken.free, pieces)):
                break
        for piece in pieces:
            taken.add(piece)
        return _TrussName(item, angle, x, y)

    # -- drawing -----------------------------------------------------------

    def draw(self, painter) -> None:
        view, t = self.view, self._t
        ink, quiet, ground = view.label_colors()
        for name in self.names:
            item = name.item
            painter.save()
            painter.setOpacity(item.opacity())
            painter.translate(item.x() + name.dx, item.y() + name.dy)
            painter.rotate(name.angle)
            painter.scale(t, t)
            text = item.element.label
            wide = _width(text, TRUSS)
            painter.fillRect(QRectF(-wide / 2 - 1, 1 - LINE / 2, wide + 2,
                                    LINE - 2), ground)
            _write(painter, [(-wide / 2, -LINE / 2, text)], TRUSS, quiet)
            painter.restore()
        # In one go: a save and a restore for each of 480 lamps take longer
        # than their texts. What is in the hand is over the others.
        moving = view._drag.starts if view._drag is not None else ()
        layers = {}
        for label in self.labels:
            item = label.item
            layers.setdefault((item in moving, item.opacity()),
                              []).append(label)
        for (_over, opacity), labels in sorted(
                layers.items(), key=lambda layer: layer[0]):
            painter.save()
            painter.setOpacity(opacity)
            painter.scale(t, t)
            self._draw_lamps(painter, labels, ink, quiet, ground)
            painter.restore()

    def _draw_lamps(self, painter, labels, ink, quiet, ground) -> None:
        t, grounds = self._t, []
        texts = ([], [])        # the first lines and the second ones
        for label in labels:
            item, side = label.item, label.side[0]
            lines = _lines(item, label.level)
            widths = [_width(text, size) for text, size in zip(
                lines, (FIRST, SECOND))]
            x = (item.x() + label.dx) / t + side * max(widths) / 2
            y = (item.y() + label.dy - LINE * t * len(lines) / 2) / t
            for text, wide, line in zip(lines, widths, texts):
                left = x - wide / 2
                grounds.append(QRectF(left - 1, y + 1, wide + 2, LINE - 2))
                line.append((left, y, text))
                y += LINE
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(ground)
        painter.drawRects(grounds)
        for line, size, color in zip(texts, (FIRST, SECOND), (ink, quiet)):
            _write(painter, line, size, color)


def _write(painter, line, size, color) -> None:
    """Texts of one size: (left edge, top of the line, text)."""
    painter.setPen(color)
    painter.setFont(small_font(size))
    down = _baseline(size)
    for left, top, text in line:
        painter.drawText(QPointF(left, top + down), text)


@lru_cache(maxsize=None)
def _baseline(size: int) -> float:
    """From the top of a line to where its letters stand."""
    font = _metrics(size)
    return (LINE + font.ascent() - font.descent()) / 2


def _pieces(x, y, along, wide, high) -> list:
    """Upright boxes that a turned text lies in: small ones, one behind the
    other, because one around all of it would take far too much room."""
    count = 1 if min(map(abs, along)) < 0.02 else max(1, int(wide / high) + 1)
    step = wide / count
    half_w = (abs(along[0]) * step + abs(along[1]) * high) / 2
    half_h = (abs(along[1]) * step + abs(along[0]) * high) / 2
    middles = [(n + 0.5) * step - wide / 2 for n in range(count)]
    return [(x + along[0] * at - half_w, y + along[1] * at - half_h,
             x + along[0] * at + half_w, y + along[1] * at + half_h)
            for at in middles]
