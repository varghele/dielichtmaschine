"""The texts at the lamps and trusses of the stage plan: which ones there is
room for, and where they stand (finding 36 of docs/stage-setup-plan.md).

A lamp with a number shows it, and its address below; one without shows the
end of its name, where the names of a rig differ, and its height. A truss
has its name once, beside it and turned like it, never upside down.

No text lies on another one, nor on a lamp. Each lamp shows as much as it has
room for (LEVELS), and its number, or the end of its name, has the first right
to its place: no longer text and no name of a truss takes it. Neighbours that
are in the way of each other show less together. So an evenly filled truss
looks even, and two lamps close together change nothing at the others. The
texts are as large at every zoom, or grow slower than the plan, so more of
them appear when the user zooms in. The name of a truss without room is left
out until then.

``draw`` belongs into every picture. The places are worked out anew only when
something they depend on has changed, and not while something is dragged: then
each text goes along with its lamp, and none comes, goes or jumps.
"""

from functools import lru_cache
from itertools import product
from math import atan2, cos, degrees, floor, hypot, radians, sin

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QFontMetricsF, QTransform

from gui.stage_items import small_font
from utils.stage_element_catalog import is_tower, is_truss
from utils.truss_shape import shape_of

#: What a lamp shows, from much to little: whether there is a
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

    def __init__(self, boxes=()):
        self._cells = {}
        for box in boxes:
            self.add(box)

    @staticmethod
    def _of(box) -> list:
        left, top = int(box[0] // CELL), int(box[1] // CELL)
        right, bottom = int(box[2] // CELL), int(box[3] // CELL)
        if left == right:
            if top == bottom:
                return [(left, top)]
            return [(left, y) for y in range(top, bottom + 1)]
        return [(x, y) for x in range(left, right + 1)
                for y in range(top, bottom + 1)]

    def add(self, box, whose=None) -> None:
        for cell in self._of(box):
            self._cells.setdefault(cell, []).append((*box, whose))

    def hits(self, box):
        """Whose boxes lie on this one; one may come more than once."""
        left, top, right, bottom = box
        for cell in self._of(box):
            for other in self._cells.get(cell, ()):
                if other[0] < right and other[2] > left \
                        and other[1] < bottom and other[3] > top:
                    yield other[4]

    def free(self, box) -> bool:
        for _whose in self.hits(box):
            return False
        return True


def _inside(box, edge) -> bool:
    return edge is None or (box[0] >= edge[0] and box[1] >= edge[1]
                            and box[2] <= edge[2] and box[3] <= edge[3])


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
        self._shown = None      # only when it is asked for: it takes long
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
        rows = [(row[0].ghosted, self._spots(row, truss, places, boxes))
                for row, truss in self._rows(lamps, places)]
        trusses = [item for item in elements if is_truss(item.element.kind)]
        hung = {}
        for item in lamps:
            hung.setdefault(item.docked_to, []).append(item)
        self.labels, self.names = [], []
        # A locked one never takes the room of another.
        for locked in (False, True):
            self._place([spots for ghosted, spots in rows
                         if ghosted == locked],
                        [item for item in trusses if item.ghosted == locked],
                        hung, taken)

    def _place(self, rows, trusses, hung, taken) -> None:
        """The texts of these lamps and the names of these trusses."""
        texts, numbers = self._place_rows(rows, taken)
        # A name goes where no lamp has a text. When there is no such place,
        # where none has its number: then the lamps there show less.
        again = False
        for beside in (texts, numbers):
            around, crowded = _Taken(box for _label, box in beside), []
            for item in trusses:
                name = self._place_name(item, (taken, around), item.element
                                        .element_id in hung)
                if name is None:
                    crowded.append(item)
                else:
                    self.names.append(name)
                    again = beside is numbers
            trusses = crowded
        if again:
            texts, _numbers = self._place_rows(rows, taken)
        for label, box in texts:
            taken.add(box)
            self.labels.append(label)

    def _rows(self, lamps, places) -> list:
        """[(lamps, their truss or None)], all of a row locked or none."""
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
        return [*rows.values(), *(
            (row, None) for row in self._close(loose, places))]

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

    def _spots(self, row, truss, places, boxes) -> tuple:
        """A row as it is placed: [(lamp, its place, its box, the sides)],
        and the edge that no text may cross."""
        edge = self.view.scene.sceneRect()
        # A text beyond the plan would be cut, unless its lamp is there too.
        return ([(item, places[item], boxes[item], sides) for item, sides
                 in self._sides(row, truss, places).items()],
                edge.getCoords() if all(edge.contains(*places[item])
                                        for item in row) else None)

    def _place_rows(self, rows, taken) -> tuple:
        """The texts of the lamps, and the least that each shows: two lists
        of (label, box). A lamp without room even for that has no text."""
        least, numbers = {}, _Taken()
        for spots, edge in rows:
            for spot in spots:
                size = self._size_at(spot, -1)
                # Rather a number that is cut than none.
                for limit, side in product((edge, None), spot[3]):
                    box = _beside(spot[1], spot[2], side, size, GAP * self._t)
                    if _inside(box, limit) and taken.free(box) \
                            and numbers.free(self._with_room(box, side)):
                        numbers.add(box, spot[0])
                        least[spot[0]] = side, box
                        break
        texts, done = [], set()
        for spots, edge in rows:
            found = self._place_row(
                [spot for spot in spots if spot[0] in least], edge, taken,
                numbers, done)
            done.update(spot[0] for spot in spots)
            for spot, level, side, box in found:
                if box is None:
                    side, box = least[spot[0]]
                numbers.add(box)
                texts.append((_Label(spot[0], level, side, box, spot[1]),
                              box))
        return texts, list(least.values())

    def _place_row(self, left, edge, taken, numbers, done) -> list:
        """[(spot, level, side, box)] of one row, without a box where only
        the least has room. All begin with the most, and those that have no
        room for it go on to the next level, both of two that are in the way
        of each other. A text may stand on the other side of its lamp because
        of something else, but not because of its neighbour in the row: such
        lamps show less, and stay calm.

        ``numbers`` has the texts of the rows before, whose lamps are
        ``done``, and the least of every lamp."""
        row, gap = {spot[0] for spot in left}, GAP * self._t
        own, found, last = _Taken(), [], len(LEVELS) - 1
        before = None
        for level in range(len(LEVELS)):
            sizes = [self._size_at(spot, level) for spot in left]
            if sizes == before:
                continue        # short names: they had no room before
            here, tried, less = _Taken(), [], set()
            for spot, size in zip(left, sizes):
                item, place, around, sides = spot
                for side in sides:
                    box = _beside(place, around, side, size, gap)
                    if _inside(box, edge) and taken.free(box) and all(
                            whose in row or whose in done
                            for whose in numbers.hits(box)):
                        tried.append((spot, level, side, box))
                        here.add(box, item)
                        break
                else:
                    less.add(item)
            for text in tried:
                item, wide = text[0][0], self._with_room(text[3], text[2])
                others = [whose for whose in here.hits(wide)
                          if whose is not item]
                if others or not own.free(wide) or any(
                        whose is not item and whose in row
                        for whose in numbers.hits(wide)):
                    less.update(others, (item,))
            for text in tried:
                if text[0][0] not in less:
                    own.add(text[3])
                    found.append(text)
            before = sizes if len(less) == len(left) else None
            left = [spot for spot in left if spot[0] in less]
            if not left:
                break
        return found + [(spot, last, None, None) for spot in left]

    def _size_at(self, spot, level) -> tuple:
        wide, high = _size(_lines(spot[0], level))
        return wide * self._t, high * self._t

    def _with_room(self, box, side) -> tuple:
        """With a little room to the next text in the line."""
        aside = 0 if side[0] else GAP * self._t
        return box[0] - aside, box[1], box[2] + aside, box[3]

    def _place_name(self, item, taken, lamps):
        """Beside the metal of a truss or beside the lamps on it, in the
        middle or at an end, above it before below it, or beyond an end.
        That of a ring in its middle, if there is room. None without room
        anywhere, else its place is in the first of ``taken`` from now
        on."""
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
        beyond = (length + wide) / 2 + 3 + GAP * t if length else 0.0
        if beyond:
            places += [(0.0, beyond, 1), (0.0, -beyond, 1)]
        for far, way, side in places:
            x = line[0] + along[0] * way + up[0] * far * side
            y = line[1] + along[1] * way + up[1] * far * side
            pieces = _pieces(item.x() + x, item.y() + y, along, wide, high)
            if all(room.free(piece) for room in taken for piece in pieces) \
                    and (abs(way) < beyond or not beyond
                         or self._is_shown(pieces)):
                for piece in pieces:
                    taken[0].add(piece)
                return _TrussName(item, angle, x, y)
        return None

    def _is_shown(self, pieces) -> bool:
        """Whether Fit View shows this place, too."""
        if self._shown is None:
            self._shown = self.view.everything().getCoords()
        return all(_inside(piece, self._shown) for piece in pieces)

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
