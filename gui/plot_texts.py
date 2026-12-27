"""Where the texts stand on the printed plot.

A text that belongs to a thing (a lamp, a riser, a mark) stands beside it,
else further away with a thin line to it. It never lies on another text, a
lamp, the outline of the stage or over the edge of the drawing, and hardly
ever on a truss. Where nothing is free any more it says less: each lamp has
a list of offers, from all there is to say down to the address
(gui/plot_lamps.py). What still finds no place is counted, for a note on the
page.

In a crowd whoever comes first would take all the room. So whoever gets
nothing, or not all of it, goes first in a new round, and those around it say
less from the start. At the end each text grows again where there is room.

All of it goes by the measured sizes of the texts, in ``tm`` of the sheet,
and by nothing else, so the same rig gives the same page.
"""

from math import inf
from typing import NamedTuple, Optional

import numpy as np
from PyQt6.QtCore import QLineF, QPointF, QRectF
from PyQt6.QtGui import QPolygonF

from gui.plot_sheet import SOFT, SOLID, path_of

#: The gap between a thing and its text, and from one try to the next one
#: further away.
GAP_MM, STEP_MM = 0.5, 1.4
#: How far away a text may stand, and the table of a stack.
REACH_MM, TABLE_REACH_MM = 26.0, 70.0
#: Twice the steps for a table: it is large and may go far.
TABLE_STEP_MM = 2.8
#: What a text with a line to its lamp costs, besides its length.
LINE_COST = 4.0
#: What it costs the name of an element or a mark to stand as near to a lamp
#: as to its own thing. The text of a lamp never does, see ``_unclear``.
UNCLEAR, UNCLEAR_MM = 3.0, 1.2
#: Another lamp is as near as its own one within this, and nearer beyond the
#: second; then the middles decide, by this factor.
AS_NEAR_MM, NEARER_MM, NEARER = 1.0, 0.15, 1.15
#: Room for a line, and what must not be in it.
CLEAR = 0.9
IN_THE_WAY = frozenset(("text", "lamp", "code", "count", "leader", "mark",
                        "tick"))
#: What is smaller is taken for its box.
SMALL_MM = 6.0
#: So often the texts are placed anew in a crowd.
ROUNDS = 7
#: How much is looked at for all of it before the rest stays as it is, in
#: pairs of a place and a text that is near: a number and not a time, so that
#: the same rig gives the same page on every computer.
WORK = 25_000_000
#: So many places at a time, the cheapest first.
AT_ONCE = 256
#: A text that costs more than this is far away: others may move for it, too.
FAR = 14.0
#: So often a place is tried for which the same others would have to move.
SAME = 12


class Label:
    """Something that needs a text. ``anchor`` is its box on the page,
    ``wide`` a larger one it can stand beside instead (the truss it hangs
    on). ``inside``: it may stand in it. A line starts at the nearest place of
    ``body``, the outline of the thing without its signs. ``passes`` are the
    owners of the symbols a line may run over: the lamp that a mark lies on,
    or that hangs over this one. ``number`` is the box with the number of a
    stack. ``strict``: beside another lamp it needs a line, it would be read
    as the text of that. ``weight`` is how many lamps it speaks for."""

    def __init__(self, owner, anchor: QRectF, offers: list, reach: float,
                 wide: Optional[QRectF] = None, at: Optional[QPointF] = None,
                 weight: int = 1, inside: bool = False,
                 body: Optional[QPolygonF] = None, passes=(),
                 number: Optional[QRectF] = None, strict: bool = False):
        self.owner, self.anchor, self.offers = owner, anchor, offers
        self.reach, self.wide, self.weight = reach, wide, weight
        self.at = at or anchor.center()
        self.inside, self.passes = inside, tuple(passes)
        self.strict = strict
        # Under another lamp nothing is plainly beside it.
        self.ways = (True,) if strict and passes else (False, True)
        self.body = _corners(body or QPolygonF(anchor))
        self.parts = [self.body] if number is None else [
            self.body, _corners(QPolygonF(number))]

    def beside(self, width: float, height: float, tm: float) -> tuple:
        """The places in it and beside it: the left tops of the boxes, [(x,
        y)], and what each costs."""
        near = []
        if self.inside:
            across = (self.anchor.width() - width) / 2
            down = (self.anchor.height() - height) / 2
            if across > 0 and down > 0:
                left, top = self.anchor.left(), self.anchor.top()
                near += [(0.2 * (abs(x) + abs(y)), left + across * (1 + x),
                          top + down * (1 + y))
                         for y in (0, -0.4, 0.4, -0.8, 0.8)
                         for x in (0, -0.4, 0.4, -0.8, 0.8)]
        near += _beside(self.anchor, self.at, width, height, tm, 0.0)
        if self.wide is not None:
            near += _beside(self.wide, self.at, width, height, tm, 0.3)
        near = np.array(near)
        return near[:, 1:], near[:, 0]

    def further(self, width: float, height: float, tm: float) -> tuple:
        """The places all around, in steps, up to ``reach`` tm away. The cost
        is the length of the line, and a little for one that is not
        straight."""
        step_mm = TABLE_STEP_MM if self.reach > REACH_MM else STEP_MM
        anchor, step = self.anchor, step_mm * tm
        at, size = np.array((self.at.x(), self.at.y())), (width, height)
        away = step * np.arange(1, int(self.reach / step_mm) + 1)
        found = []
        for along, near, far in (
                (0, anchor.top() - height, anchor.bottom()),
                (1, anchor.left() - width, anchor.right())):
            half = size[along] / 2
            apart = max(step, (0.24, 0.5)[along] * size[along])
            most = int((half + away[-1]) / apart)
            shifts = apart * np.arange(-most, most + 1)
            outs, shifts = (part.ravel() for part in np.meshgrid(
                away, shifts, indexing="ij"))
            fits = np.abs(shifts) <= half + outs
            outs, shifts = outs[fits], at[along] - half + shifts[fits]
            for across in (far + outs, near - outs):
                found.append(np.column_stack(
                    (across, shifts) if along else (shifts, across)))
        places = np.concatenate(found)
        aside = np.abs(places + (width / 2, height / 2) - at) / size
        out = np.maximum(0, np.maximum(
            places - self.body.max(axis=0),
            self.body.min(axis=0) - places - size))
        return places, LINE_COST + np.hypot(*out.T) / tm \
            + 1.5 * np.minimum(aside.min(axis=1), 1.0)


def _beside(anchor, at, width, height, tm, cost) -> list:
    """[(cost, x, y)] below, above, right, left, and below and above shifted,
    so far that the lamp is still over the text."""
    gap = GAP_MM * tm
    below, above = anchor.bottom() + gap, anchor.top() - gap - height
    middle, down = at.x() - width / 2, at.y() - height / 2
    places = [(0.0, middle, below), (0.5, middle, above),
              (1.0, anchor.right() + gap, down),
              (1.2, anchor.left() - gap - width, down)]
    for share, more in ((0.2, 0.8), (0.4, 1.6)):
        for side in (1, -1):
            places += [(more, middle + side * share * width, below),
                       (more + 0.5, middle + side * share * width, above)]
    return [(cost + more, x, y) for more, x, y in places]


class Placed(NamedTuple):
    """A text in its place. ``line`` goes to its lamp, None beside it."""
    label: Label
    offer: object
    box: QRectF
    line: Optional[QLineF]
    cost: float


def ribbon(line: QLineF, width: float) -> QPolygonF:
    """A line as an area, whatever its direction."""
    if not line.length():
        return QPolygonF(QRectF(line.p1(), line.p1()).adjusted(
            -width / 2, -width / 2, width / 2, width / 2))
    aside = line.normalVector().unitVector()
    off = QPointF(aside.dx(), aside.dy()) * width / 2
    return QPolygonF([line.p1() + off, line.p2() + off, line.p2() - off,
                      line.p1() - off])


def _score(places: dict) -> tuple:
    """How bad it is, for {label: Placed or None}: lamps without a text, then
    those with less than all of it, then the cost."""
    return (sum(label.weight for label, placed in places.items()
                if placed is None),
            sum(label.weight for label, placed in places.items()
                if placed is not None and not placed.offer.complete),
            sum(placed.cost for placed in places.values()
                if placed is not None))


class _Free(NamedTuple):
    """Free places for a text of this size, the cheapest first: their costs,
    left tops, and the ends of their lines (None beside the lamp)."""
    size: tuple
    costs: np.ndarray
    places: np.ndarray
    starts: Optional[np.ndarray] = None
    ends: Optional[np.ndarray] = None

    def placed(self, label, offer, n: int) -> Placed:
        line = None if self.starts is None else QLineF(
            *self.starts[n].tolist(), *self.ends[n].tolist())
        return Placed(label, offer, QRectF(
            *self.places[n].tolist(), *self.size), line,
            float(self.costs[n]) + offer.cost)


class Places:
    """Finds places on a page. ``shapes`` has what is drawn already; it does
    not change while the texts of one kind look for their places. Those are
    added to it at the end, with their lines."""

    def __init__(self, shapes, area: QRectF, tm: float):
        self.shapes, self.area, self.tm = shapes, area, tm
        self._there = {}                # {label: its Placed}
        self._free, self._outlines = {}, {}
        self._begin([])

    def _begin(self, labels) -> None:
        """The texts of these labels, as numbers: box and line of each."""
        self._row = {label: n for n, label in enumerate(labels)}
        self._labels = list(labels)
        self._boxes = np.full((len(labels), 4), np.nan)
        self._lines = np.full((len(labels), 4), np.nan)
        self._around = np.full((len(labels), 4), np.nan)
        self.work = WORK

    def place(self, labels: list) -> list:
        """A place for as many of them as possible, in this order. Returns
        [Placed]; those that got none are missing."""
        self._begin(labels)
        least, first, best = dict.fromkeys(labels, 0), [], None
        for _round in range(ROUNDS):
            for label in labels:
                self._take_away(label)
            later = set(labels).difference(first)
            for label in first + [one for one in labels if one in later]:
                self._put(label, self._find(label, least[label]))
            lost = [label for label in labels if label not in self._there]
            less = [label for label in labels if label in self._there
                    and not self._there[label].offer.complete]
            now = {label: self._there.get(label) for label in labels}
            if best is None or _score(now) < _score(best):
                best = now
            if not lost and not less or self.work <= 0:
                break
            changed = self._speak_less(labels, lost, less, least)
            troubled = lost + less
            if not changed and not set(troubled).difference(first):
                break
            first = troubled + [one for one in first
                                if one not in set(troubled)]
        for label in labels:
            self._take_away(label)
        for label in labels:
            self._put(label, best[label])
        for label in labels:
            self._make_room(label)
        for label in labels:
            if self.work > 0:
                self._improve(label)
        # Again for those still far away: others have moved since.
        for label in labels + labels:
            self._make_room(label)
        found = [self._there[label] for label in labels
                 if label in self._there]
        for placed in found:
            self.keep(placed)
        return found

    def find(self, label) -> Optional[Placed]:
        """The best place for one, without taking it."""
        return self._find(label, 0)

    def keep(self, placed: Placed) -> None:
        self.shapes.add("text", placed.box, placed.label.owner)
        if placed.line is not None:
            # With the room it needs: so it does not matter who comes first.
            self.shapes.add("leader", ribbon(
                placed.line, CLEAR * self.tm), placed.label.owner)
        self._free.clear()

    def _speak_less(self, labels, lost, less, least) -> bool:
        """Around those that got nothing everybody starts one offer lower,
        around those that could not say all of it only as long as nobody has
        to leave anything out for it."""
        changed = False
        for troubled, all_of_it in ((lost, False), (less, True)):
            around = {}
            for label in troubled:
                reach = 0.6 * label.reach * self.tm
                box = label.anchor.adjusted(-reach, -reach, reach, reach)
                around.update((other, None) for other in labels
                              if box.contains(other.at))
            for label in around:
                offer = least[label] + 1
                if offer < len(label.offers) and (
                        not all_of_it or label.offers[offer].complete):
                    least[label] = offer
                    changed = True
        return changed

    def _make_room(self, label) -> None:
        """Move one or two others aside for one that has no place, could not
        say all of it or stands far away, when all of them are better off
        then."""
        there = self._there.get(label)
        if there is not None and there.offer.complete and there.cost <= FAR:
            return
        # Where all is said already, only a nearer place is of use.
        most = there.cost if there is not None and there.offer.complete \
            else inf
        tried = {}
        for offer in label.offers:
            if there is not None and not offer.complete:
                break
            for with_line in label.ways:
                free = self._free_places(label, offer.caption, with_line)
                count = int(np.searchsorted(free.costs, most - offer.cost))
                for start in range(0, count, AT_ONCE):
                    if self.work <= 0:
                        return
                    rows, near = slice(
                        start, min(count, start + AT_ONCE)), []
                    hits = self._taken(label, free, rows, near, 2)
                    for n in np.flatnonzero(hits.sum(axis=1) <= 2):
                        others = [near[k] for k in np.flatnonzero(hits[n])]
                        key = tuple(others)
                        tried[key] = tried.get(key, 0) + 1
                        if tried[key] <= SAME and self._try(
                                free.placed(label, offer, start + n),
                                [self._labels[k] for k in others]):
                            return

    def _try(self, placed: Placed, others: list) -> bool:
        """Whether all of them are better off with this one here. Else
        everything is as before."""
        moved = [placed.label, *others]
        before = {one: self._there.get(one) for one in moved}
        for one in moved:
            self._take_away(one)
        self._put(placed.label, placed)
        for one in others:
            self._put(one, self._find(one, 0))
        if _score({one: self._there.get(one) for one in moved}) \
                < _score(before):
            return True
        for one in moved:
            self._take_away(one)
        for one in moved:
            self._put(one, before[one])
        return False

    def _improve(self, label) -> None:
        """Say more, or stand nearer, where there is room now."""
        there = self._there.get(label)
        if there is None:
            self._put(label, self._find(label, 0))
        elif there.cost:
            self._take_away(label)
            found = self._find(label, 0)
            self._put(label, found if found and found.cost < there.cost
                      else there)

    def _put(self, label, placed: Optional[Placed]) -> None:
        if placed is None:
            return
        self._there[label] = placed
        n, box = self._row[label], placed.box.getCoords()
        self._boxes[n] = self._around[n] = box
        if placed.line is not None:
            line = placed.line
            self._lines[n] = ends = line.x1(), line.y1(), line.x2(), line.y2()
            self._around[n] = (
                min(box[0], *ends[::2]), min(box[1], *ends[1::2]),
                max(box[2], *ends[::2]), max(box[3], *ends[1::2]))

    def _take_away(self, label) -> None:
        if self._there.pop(label, None) is not None:
            n = self._row[label]
            self._boxes[n] = self._lines[n] = self._around[n] = np.nan

    def _find(self, label, least: int) -> Optional[Placed]:
        best, cheapest = None, inf
        for offer in label.offers[least:]:
            if offer.cost >= cheapest:
                break
            for with_line in label.ways:
                if with_line and offer.cost + LINE_COST >= cheapest:
                    break
                free = self._free_places(label, offer.caption, with_line)
                count = int(np.searchsorted(free.costs, cheapest - offer.cost))
                for start in range(0, count, AT_ONCE):
                    rows = slice(start, min(count, start + AT_ONCE))
                    clear = ~self._taken(label, free, rows).any(axis=1)
                    if clear.any():
                        best = free.placed(label, offer,
                                           start + int(clear.argmax()))
                        cheapest = best.cost
                        break
        return best

    def _taken(self, label, free: _Free, rows, near=None,
               most: int = 0) -> np.ndarray:
        """[place, text]: which of the texts of the others, or their lines,
        are in the way of these places. It may stop at a place with more than
        ``most`` of them. ``near`` gets the numbers of those texts: only the
        ones that are close enough at all."""
        places = free.places[rows]
        low, high = places.min(axis=0), places.max(axis=0) + free.size
        if free.starts is not None:
            starts, ends = free.starts[rows], free.ends[rows]
            low = np.minimum(low, starts.min(axis=0))
            high = np.maximum(high, starts.max(axis=0))
        more = CLEAR * self.tm
        around = self._around
        which = (around[:, 0] < high[0] + more) \
            & (around[:, 2] > low[0] - more) \
            & (around[:, 1] < high[1] + more) & (around[:, 3] > low[1] - more)
        if label in self._row:
            which[self._row[label]] = False
        which = np.flatnonzero(which)
        self.work -= len(places) * (len(which) + 1)
        if near is not None:
            near.extend(which.tolist())
        if not len(which):
            return np.zeros((len(places), 0), bool)
        boxes, lines = self._boxes[which], self._lines[which]
        mine = np.concatenate((places, places + free.size), axis=1)
        hits = _overlap(mine, boxes)
        if free.starts is not None:
            hits |= _through(starts, ends, boxes, more / 2)
        # Lines take longer: only where it still matters.
        with_line = np.flatnonzero(~np.isnan(lines[:, 0]))
        left = np.flatnonzero(hits.sum(axis=1) <= most)
        if len(with_line) and len(left):
            one, two = lines[with_line, :2], lines[with_line, 2:]
            found = _through(one, two, mine[left], more / 2).T
            if free.starts is not None:
                found |= _too_near(starts[left], ends[left], one, two, more)
            hits[np.ix_(left, with_line)] |= found
        return hits

    def _free_places(self, label, caption, with_line: bool) -> _Free:
        """All places where nothing that is there already is in the way:
        those beside it, or those that need a line."""
        key = label, caption, with_line
        found = self._free.get(key)
        if found is None:
            found = self._free[key] = self._look(*key)
        return found

    def _look(self, label, caption, with_line: bool) -> _Free:
        size, area = (caption.width, caption.height), self.area
        (width, height), tm = size, self.tm
        places, costs = (label.further if with_line else label.beside)(
            width, height, tm)
        x, y = places.T
        free = (x >= area.left()) & (x + width <= area.right()) \
            & (y >= area.top()) & (y + height <= area.bottom())
        places, costs = places[free], costs[free]
        if not len(places):
            return _Free(size, costs, places, *(
                (places, places) if with_line else ()))
        x, y = places.T
        there = [shape for shape in self.shapes.near(QRectF(
            x.min(), y.min(), x.max() - x.min() + width,
            y.max() - y.min() + height)) if not (
                label.inside and shape.owner is label.owner)]
        free = np.ones(len(places), bool)
        # Ten times as quick as in ``_taken``.
        self.work -= len(places) * (len(there) + 1) // 10
        if there:
            mine = np.concatenate((places, places + size), axis=1)
            boxes = np.array([shape.box.getCoords() for shape in there])
            hits = _overlap(mine, boxes)
            # Of what is turned or round the box says too much, unless it is
            # small.
            for n, shape in enumerate(there):
                if not self._is_box(shape):
                    for k in np.flatnonzero(hits[:, n]):
                        hits[k, n] = shape.path.intersects(
                            QRectF(x[k], y[k], width, height))
            kinds = np.array([shape.kind for shape in there])
            for kind, cost in SOFT.items():
                costs = costs + cost * hits[:, kinds == kind].any(axis=1)
            free = ~hits[:, np.isin(kinds, list(SOLID))].any(axis=1)
        if not with_line:
            more = SMALL_MM * tm
            others = [shape for shape in self.shapes.near(QRectF(
                x.min(), y.min(), x.max() - x.min() + width,
                y.max() - y.min() + height).adjusted(
                    -more, -more, more, more))
                if shape.kind in ("lamp", "count")
                and shape.owner is not label.owner]
            if others and label.strict:
                left = np.flatnonzero(free)
                free[left] = ~self._unclear(label, places[left], size, others)
            elif others:
                costs = costs + UNCLEAR * _overlap(
                    np.concatenate((places, places + size), axis=1),
                    np.array([shape.box.getCoords() for shape in others]),
                    (GAP_MM + UNCLEAR_MM) * tm).any(axis=1)
        order = np.argsort(costs, kind="stable")
        order = order[free[order]]
        places, costs = places[order], costs[order]
        if not with_line:
            return _Free(size, costs, places)
        # A line may leave its own lamp, but not through its number.
        there = [shape for shape in there if shape.kind in IN_THE_WAY
                 and (shape.kind == "count" or shape.owner is not label.owner)
                 and not (shape.kind in ("lamp", "tick") and any(
                     shape.owner is one for one in label.passes))]
        starts, others, ends = self._lines_to(label, caption, places)
        clear = ~self._crossed(starts, ends, there)
        if others is not None and not clear.all():
            blocked = np.flatnonzero(~clear)
            helps = blocked[~self._crossed(
                others[blocked], ends[blocked], there)]
            starts[helps], clear[helps] = others[helps], True
        return _Free(size, costs[clear], places[clear], starts[clear],
                     ends[clear])

    def _unclear(self, label, places, size, others) -> np.ndarray:
        """Which places are not plainly beside the own lamp: another one is
        nearer, or as near and the text does not stand in the middle of its
        own."""
        tm, middles = self.tm, places + np.array(size) / 2
        own = _gaps(places, size, label.parts).min(axis=1)
        far = np.hypot(*(middles - (label.at.x(), label.at.y())).T)
        outlines = []
        for shape in others:
            if id(shape) not in self._outlines:
                self._outlines[id(shape)] = _corners(
                    shape.path.toFillPolygon())
            outlines.append(self._outlines[id(shape)])
        gaps = _gaps(places, size, outlines) - own[:, None]
        centres = np.array([(middle.x(), middle.y()) for middle in (
            shape.box.center() for shape in others)])
        away = middles[:, None] - centres
        return ((gaps < -NEARER_MM * tm) | (gaps < AS_NEAR_MM * tm) & (
            np.hypot(away[..., 0], away[..., 1]) < NEARER * far[:, None])
                ).any(axis=1)

    def _is_box(self, shape) -> bool:
        return shape.plain or max(shape.box.width(), shape.box.height()) \
            < SMALL_MM * self.tm

    @staticmethod
    def _lines_to(label, caption, places) -> tuple:
        """The line of each place: from the nearest place of the lamp to the
        nearest line of the text. The second one starts in the middle of the
        side instead, for when another lamp is at the corner."""
        at, best = np.array((label.at.x(), label.at.y())), None
        for part in caption.lines_in(QRectF(
                0, 0, caption.width, caption.height)):
            left, top, right, bottom = part.getCoords()
            end = np.clip(at, places + (left, top), places + (right, bottom))
            far = np.hypot(*(end - at).T)
            if best is None:
                best, ends = far, end
            else:
                nearer = far < best
                best = np.where(nearer, far, best)
                ends = np.where(nearer[:, None], end, ends)
        # The nearest place on each side of the outline, then of all sides.
        corners = label.body
        sides = np.roll(corners, -1, axis=0) - corners
        kept = np.hypot(*sides.T) > 1e-9
        corners, sides = corners[kept], sides[kept]
        from_corner = ends[:, None] - corners
        shares = np.clip((from_corner * sides).sum(axis=2)
                         / (sides ** 2).sum(axis=1), 0.0, 1.0)
        nearest = corners + shares[..., None] * sides
        which = np.hypot(*(nearest - ends[:, None]).T).T.argmin(axis=1)
        starts = nearest[np.arange(len(ends)), which]
        if len(corners) != 4 or np.abs(sides).min(axis=1).max() > 1e-6:
            return starts, None, ends       # round or turned
        across, down = np.abs(ends - starts).T
        middles = np.where((across > down)[:, None],
                           np.column_stack((starts[:, 0],
                                            np.full(len(ends), at[1]))),
                           np.column_stack((np.full(len(ends), at[0]),
                                            starts[:, 1])))
        return starts, middles, ends

    def _crossed(self, starts, ends, there) -> np.ndarray:
        """Which of the lines come too near to one of these."""
        if not there or not len(starts):
            return np.zeros(len(starts), bool)
        hits = _through(starts, ends, np.array([
            shape.box.getCoords() for shape in there]), CLEAR / 2 * self.tm)
        exact = np.array([self._is_box(shape) for shape in there])
        done = hits[:, exact].any(axis=1)
        for n, shape in enumerate(there):
            if not exact[n]:
                for k in np.flatnonzero(hits[:, n] & ~done):
                    hits[k, n] = shape.path.intersects(path_of(ribbon(
                        QLineF(*starts[k], *ends[k]), CLEAR * self.tm)))
        return hits.any(axis=1)


# -- boxes and lines as numbers ----------------------------------------------

def _corners(polygon) -> np.ndarray:
    return np.array([(point.x(), point.y()) for point in polygon])


def _overlap(one, other, more: float = 0.0) -> np.ndarray:
    """[one, other]: which boxes (left, top, right, bottom) overlap, or come
    closer than ``more``. To touch is not to overlap."""
    one = one[:, None]
    return (one[..., 0] - more < other[:, 2]) \
        & (one[..., 2] + more > other[:, 0]) \
        & (one[..., 1] - more < other[:, 3]) \
        & (one[..., 3] + more > other[:, 1])


def _through(starts, ends, boxes, more: float) -> np.ndarray:
    """[line, box]: which lines run through a box, or closer than ``more``
    along it."""
    way = ends - starts
    way = np.where(np.abs(way) < 1e-9, 1e-9, way)
    # The shares of the line where it enters and leaves each box.
    enters, leaves = 0.0, 1.0
    for axis in (0, 1):
        start = starts[:, axis, None]
        one = (boxes[:, axis] - more - start) / way[:, axis, None]
        two = (boxes[:, axis + 2] + more - start) / way[:, axis, None]
        enters = np.maximum(enters, np.minimum(one, two))
        leaves = np.minimum(leaves, np.maximum(one, two))
    return enters < leaves


def _from_line(points, starts, ends) -> np.ndarray:
    """How far each point is from its line, all of them [..., 2]."""
    way = ends - starts
    share = ((points - starts) * way).sum(axis=-1) / np.maximum(
        (way ** 2).sum(axis=-1), 1e-12)
    off = starts + np.clip(share, 0.0, 1.0)[..., None] * way - points
    return np.hypot(off[..., 0], off[..., 1])


def _too_near(starts, ends, starts2, ends2, least: float) -> np.ndarray:
    """[line, other line]: which cross, or come closer than ``least``."""
    a, b = starts[:, None], ends[:, None]
    c, d = starts2[None], ends2[None]

    def side(one, two, point):
        return (two[..., 0] - one[..., 0]) * (point[..., 1] - one[..., 1]) \
            - (two[..., 1] - one[..., 1]) * (point[..., 0] - one[..., 0])
    crossed = (side(a, b, c) * side(a, b, d) < 0) \
        & (side(c, d, a) * side(c, d, b) < 0)
    return crossed | (np.minimum.reduce([
        _from_line(a, c, d), _from_line(b, c, d),
        _from_line(c, a, b), _from_line(d, a, b)]) < least)


def _gaps(places, size, outlines) -> np.ndarray:
    """[place, outline]: how far a box of this size is from each of them."""
    corners = np.concatenate(outlines)
    ends = np.concatenate([np.roll(one, -1, axis=0) for one in outlines])
    first = np.cumsum([0] + [len(one) for one in outlines[:-1]])
    low = places[:, None]
    off = np.maximum(0.0, np.maximum(low - corners, corners - low - size))
    gaps = np.hypot(off[..., 0], off[..., 1])
    for corner in ((0, 0), (1, 0), (0, 1), (1, 1)):
        gaps = np.minimum(gaps, _from_line(
            low + np.array(corner) * size, corners, ends))
    return np.minimum.reduceat(gaps, first, axis=1)
