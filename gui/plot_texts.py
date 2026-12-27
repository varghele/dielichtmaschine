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

from gui.plot_sheet import SOFT, SOLID, Shapes, path_of

#: The gap between a thing and its text, and from one try to the next one
#: further away.
GAP_MM, STEP_MM = 0.5, 1.4
#: How far away a text may stand, and the table of a stack.
REACH_MM, TABLE_REACH_MM = 26.0, 70.0
#: What a text with a line to its lamp costs, besides its length.
LINE_COST = 4.0
#: What it costs to stand as near to another lamp as to its own.
UNCLEAR, UNCLEAR_MM = 3.0, 1.2
#: Room for a line, and what must not be in it.
CLEAR = 0.9
IN_THE_WAY = frozenset(("text", "lamp", "leader", "mark", "tick"))
#: What is smaller is taken for its box.
SMALL_MM = 6.0
#: So often the texts are placed anew in a crowd.
ROUNDS = 7
#: And so many places are tried at the end for which others would move.
TRIES = 800


class Label:
    """Something that needs a text. ``anchor`` is its box on the page,
    ``wide`` a larger one it can stand beside instead (the truss it hangs
    on). ``inside``: it may stand in it. A line starts at the nearest place of
    ``body``, the outline of the thing without its signs. ``passes`` are the
    owners of what a line may run over: the lamp that a mark lies on.
    ``weight`` is how many lamps it speaks for."""

    def __init__(self, owner, anchor: QRectF, offers: list, reach: float,
                 wide: Optional[QRectF] = None, at: Optional[QPointF] = None,
                 weight: int = 1, inside: bool = False,
                 body: Optional[QPolygonF] = None, passes=()):
        self.owner, self.anchor, self.offers = owner, anchor, offers
        self.reach, self.wide, self.weight = reach, wide, weight
        self.at = at or anchor.center()
        self.inside, self.passes = inside, tuple(passes)
        self.body = np.array([(point.x(), point.y()) for point in (
            body or QPolygonF(anchor))])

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
        anchor, step = self.anchor, STEP_MM * tm
        at, size = np.array((self.at.x(), self.at.y())), (width, height)
        away = step * np.arange(1, int(self.reach / STEP_MM) + 1)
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


class Places:
    """Finds places on a page. ``shapes`` has what is drawn already; it does
    not change while the texts of one kind look for their places. Those are
    added to it at the end, with their lines."""

    def __init__(self, shapes, area: QRectF, tm: float):
        self.shapes, self.area, self.tm = shapes, area, tm
        self._new = Shapes(6 * tm)      # texts and lines of these labels
        self._there = {}                # {label: (its Placed, its shapes)}
        self._free = {}

    def place(self, labels: list) -> list:
        """A place for as many of them as possible, in this order. Returns
        [Placed]; those that got none are missing."""
        least, first, best = dict.fromkeys(labels, 0), [], None
        for _round in range(ROUNDS):
            for label in labels:
                self._take_away(label)
            later = set(labels).difference(first)
            for label in first + [one for one in labels if one in later]:
                self._put(label, self._find(label, least[label]))
            lost = [label for label in labels if label not in self._there]
            less = [label for label in labels if label in self._there
                    and not self._there[label][0].offer.complete]
            now = {label: self._there.get(label, (None,))[0]
                   for label in labels}
            if best is None or _score(now) < _score(best):
                best = now
            if not lost and not less:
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
        tries = TRIES
        for label in labels:
            tries = self._make_room(label, tries)
        for label in labels:
            self._improve(label)
        found = [self._there[label][0] for label in labels
                 if label in self._there]
        for placed in found:
            self.keep(placed)
        return found

    def find(self, label) -> Optional[Placed]:
        """The best place for one, without taking it."""
        return self._find(label, 0)

    def keep(self, placed: Placed) -> None:
        for kind, shape in self._shapes_of(placed):
            self.shapes.add(kind, shape, placed.label.owner)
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

    def _make_room(self, label, tries: int) -> int:
        """Move one or two others aside for one that has no place or could
        not say all of it, when all of them are better off then."""
        there = self._there.get(label)
        if there is not None and there[0].offer.complete:
            return tries
        for offer in label.offers:
            if there is not None and not offer.complete:
                break
            for with_line in (False, True):
                for cost, box, line in self._free_places(
                        label, offer.caption, with_line):
                    if tries <= 0:
                        break
                    blocked = self._new.under(box)
                    if line is not None:
                        blocked += self._new.under(
                            ribbon(line, CLEAR * self.tm))
                    others = list(dict.fromkeys(
                        shape.owner for shape in blocked
                        if shape.owner is not label))
                    if len(others) > 2:
                        continue
                    tries -= 1
                    moved = [label, *others]
                    before = {one: self._there.get(one, (None,))[0]
                              for one in moved}
                    for one in moved:
                        self._take_away(one)
                    self._put(label, Placed(label, offer, box, line,
                                            offer.cost + cost))
                    for one in others:
                        self._put(one, self._find(one, 0))
                    after = {one: self._there.get(one, (None,))[0]
                             for one in moved}
                    if _score(after) < _score(before):
                        return tries
                    for one in moved:
                        self._take_away(one)
                    for one in moved:
                        self._put(one, before[one])
        return tries

    def _improve(self, label) -> None:
        """Say more, or stand nearer, where there is room now."""
        there = self._there.get(label)
        if there is None:
            self._put(label, self._find(label, 0))
        elif there[0].cost:
            self._take_away(label)
            found = self._find(label, 0)
            self._put(label, found if found and found.cost < there[0].cost
                      else there[0])

    def _shapes_of(self, placed: Placed) -> list:
        shapes = [("text", placed.box)]
        if placed.line is not None:
            # With the room it needs: so it does not matter who comes first.
            shapes.append(("leader", ribbon(placed.line, CLEAR * self.tm)))
        return shapes

    def _put(self, label, placed: Optional[Placed]) -> None:
        if placed is not None:
            self._there[label] = placed, [
                self._new.add(kind, shape, label)
                for kind, shape in self._shapes_of(placed)]

    def _take_away(self, label) -> None:
        for shape in self._there.pop(label, (None, ()))[1]:
            self._new.remove(shape)

    def _find(self, label, least: int) -> Optional[Placed]:
        best, cheapest = None, inf
        for offer in label.offers[least:]:
            if offer.cost >= cheapest:
                break
            for with_line in (False, True):
                if with_line and offer.cost + LINE_COST >= cheapest:
                    break
                for cost, box, line in self._free_places(
                        label, offer.caption, with_line):
                    cost += offer.cost
                    if cost >= cheapest:
                        break
                    if self._new.is_taken(box) or with_line \
                            and self._new.is_taken(
                                ribbon(line, CLEAR * self.tm)):
                        continue
                    best = Placed(label, offer, box, line, cost)
                    cheapest = cost
                    break
        return best

    def _free_places(self, label, caption, with_line: bool) -> list:
        """[(cost, box, line)] of all places where nothing that is there
        already is in the way, the cheapest first: those beside it, or those
        that need a line."""
        key = label, caption, with_line
        found = self._free.get(key)
        if found is None:
            found = self._free[key] = self._look(*key)
        return found

    def _look(self, label, caption, with_line: bool) -> list:
        width, height, area = caption.width, caption.height, self.area
        places, costs = (label.further if with_line else label.beside)(
            width, height, self.tm)
        x, y = places.T
        free = (x >= area.left()) & (x + width <= area.right()) \
            & (y >= area.top()) & (y + height <= area.bottom())
        places, costs = places[free], costs[free]
        if not len(places):
            return []
        x, y = places.T
        there = [shape for shape in self.shapes.near(QRectF(
            x.min(), y.min(), x.max() - x.min() + width,
            y.max() - y.min() + height)) if not (
                label.inside and shape.owner is label.owner)]
        if there:
            boxes = np.array([shape.box.getCoords() for shape in there]).T

            def on(more=0.0):
                """[place, shape]: whether their boxes overlap."""
                return (x[:, None] - more < boxes[2]) \
                    & (x[:, None] + width + more > boxes[0]) \
                    & (y[:, None] - more < boxes[3]) \
                    & (y[:, None] + height + more > boxes[1])
            hits = on()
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
            others = np.array([shape.kind == "lamp"
                               and shape.owner is not label.owner
                               for shape in there])
            if not with_line:
                costs = costs + UNCLEAR * on((GAP_MM + UNCLEAR_MM) * self.tm)[
                    :, others].any(axis=1)
            free = ~hits[:, np.isin(kinds, list(SOLID))].any(axis=1)
        else:
            free = np.ones(len(places), bool)
        order = np.argsort(costs, kind="stable")
        order = order[free[order]]
        places, costs = places[order], costs[order]
        boxes = [QRectF(*place, width, height) for place in places.tolist()]
        costs = costs.tolist()
        if not with_line:
            return [(*one, None) for one in zip(costs, boxes)]
        there = [shape for shape in there if shape.kind in IN_THE_WAY
                 and not any(shape.owner is one
                             for one in (label.owner, *label.passes))]
        starts, others, ends = self._lines(label, caption, places)
        clear = ~self._crossed(starts, ends, there)
        if others is not None and not clear.all():
            blocked = np.flatnonzero(~clear)
            helps = blocked[~self._crossed(
                others[blocked], ends[blocked], there)]
            starts[helps], clear[helps] = others[helps], True
        return [(costs[k], boxes[k], QLineF(*starts[k], *ends[k]))
                for k in np.flatnonzero(clear)]

    def _is_box(self, shape) -> bool:
        return shape.plain or max(shape.box.width(), shape.box.height()) \
            < SMALL_MM * self.tm

    @staticmethod
    def _lines(label, caption, places) -> tuple:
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
        boxes = np.array([shape.box.getCoords() for shape in there])
        more = CLEAR / 2 * self.tm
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
        hits = enters < leaves
        for n, shape in enumerate(there):
            if not self._is_box(shape):
                for k in np.flatnonzero(hits[:, n]):
                    hits[k, n] = shape.path.intersects(path_of(ribbon(
                        QLineF(*starts[k], *ends[k]), CLEAR * self.tm)))
        return hits.any(axis=1)
