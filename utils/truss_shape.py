"""Where the metal of a truss is, for each kind, in metres.

The one place that knows it: the drawing asks for the bays
(gui/truss_drawing.py), docking, spreading, the arrow keys and typed numbers
for the nearest place on the metal and for places along it.

Everything is in the frame of the truss itself: its middle is 0/0, x to the
right and y down the plan, towards the audience, before the truss is turned.
(The stage counts y the other way round, and ``StageElement.rotation`` turns
clockwise on the plan.) ``along`` is the way on the centre line from its
start:

- straight: from the left end to the right one
- corner: from the end of the right arm around the joint to the end of the
  front arm
- circle: from the right clockwise around the ring
- tower: seen from above it is only a point, there is no way along it

``width`` and ``depth`` are the outer sizes, over the metal. A circle whose
two differ is an oval.
"""

from bisect import bisect_right
from functools import lru_cache
from math import acos, atan2, cos, hypot, pi, sin

#: The drawing, not the lengths of real pieces.
BAY_M = 0.5
PROFILE_M = 0.3

#: A push or a typed number moves a thing along a piece of truss only when that
#: runs at least this much that way (the cosine of the angle between them).
ALONG = 0.3

#: Pieces an oval is measured in; a round ring is calculated.
_PIECES = 720


def bays(length: float) -> int:
    """How many equal bays a length has: no odd rest, at least one."""
    return max(1, int(length / BAY_M + 0.5))


class TrussShape:
    """The metal of one truss, see ``shape_of``."""

    def __init__(self, kind: str, width: float, depth: float):
        self.kind, self.width, self.depth = kind, width, depth
        self.closed = kind == "truss-circle"
        #: How wide the metal is. A small corner or circle keeps its gap.
        self.profile = {
            "truss-corner": min(PROFILE_M, width / 2, depth / 2),
            "truss-circle": min(PROFILE_M, width / 3, depth / 3),
            "truss-tower": min(width, depth)}.get(kind, depth)
        half = self.profile / 2
        self._points = {        # of the centre line, for lines and arms
            "truss-corner": [(width / 2, half - depth / 2),
                             (half - width / 2, half - depth / 2),
                             (half - width / 2, depth / 2)],
            "truss-circle": [], "truss-tower": [],
        }.get(kind, [(-width / 2, 0.0), (width / 2, 0.0)])
        # Of the centre line, for a ring.
        self._radii = (width / 2 - half, depth / 2 - half)
        self._table = None
        if self.closed and abs(width - depth) < 1e-9:
            self.length = 2 * pi * self._radii[0]
        elif self.closed:
            points = [self._on_ring(2 * pi * n / _PIECES)
                      for n in range(_PIECES + 1)]
            self._table = [0.0]
            for (x0, y0), (x1, y1) in zip(points, points[1:]):
                self._table.append(self._table[-1] + hypot(x1 - x0, y1 - y0))
            self.length = self._table[-1]
        else:
            self.length = sum(hypot(x1 - x0, y1 - y0) for (x0, y0), (x1, y1)
                              in zip(self._points, self._points[1:]))

    @property
    def longest(self) -> tuple:
        """The two ends of its longest straight piece, the longer arm of a
        corner. A ring and a tower have none."""
        return max(zip(self._points, self._points[1:]), key=lambda piece: (
            hypot(piece[1][0] - piece[0][0], piece[1][1] - piece[0][1])))

    # ── Along the centre line ─────────────────────────────────────────

    def at(self, along: float) -> tuple:
        """The place (x, y) at ``along``. Beyond an end it is the end, a
        ring goes round."""
        if self.closed:
            return self._on_ring(self.angle_at(along))
        if not self._points:
            return 0.0, 0.0
        along = max(0.0, min(self.length, along))
        for (x0, y0), (x1, y1) in zip(self._points, self._points[1:]):
            piece = hypot(x1 - x0, y1 - y0)
            if along <= piece:
                share = along / piece if piece else 0.0
                return x0 + share * (x1 - x0), y0 + share * (y1 - y0)
            along -= piece
        return self._points[-1]

    def along(self, x: float, y: float) -> float:
        """The way to the place of the centre line nearest to (x, y)."""
        if self.closed:
            return self._way_to(self._nearest_angle(x, y))
        best, passed = (float("inf"), 0.0), 0.0
        for (x0, y0), (x1, y1) in zip(self._points, self._points[1:]):
            piece = hypot(x1 - x0, y1 - y0)
            way = 0.0 if not piece else max(0.0, min(piece, (
                (x - x0) * (x1 - x0) + (y - y0) * (y1 - y0)) / piece))
            share = way / piece if piece else 0.0
            off = hypot(x - x0 - share * (x1 - x0), y - y0 - share * (y1 - y0))
            best = min(best, (off, passed + way))
            passed += piece
        return best[1]

    def nearest(self, x: float, y: float) -> tuple:
        """The place (x, y) of the metal nearest to (x, y): on the centre
        line, on a tower anywhere within its square."""
        if self.kind == "truss-tower":
            return (max(-self.width / 2, min(self.width / 2, x)),
                    max(-self.depth / 2, min(self.depth / 2, y)))
        return self.at(self.along(x, y))

    def off(self, x: float, y: float) -> float:
        """How far (x, y) is from the centre line, or from the square of a
        tower."""
        near_x, near_y = self.nearest(x, y)
        return hypot(x - near_x, y - near_y)

    def beside(self, x: float, y: float) -> float:
        """How far (x, y) is from the drawn metal, 0 anywhere on it."""
        if self.closed:
            return max(0.0, self.off(x, y) - self.profile / 2)
        # From the corner at the back left; an arm of a corner is a box.
        left, back = x + self.width / 2, y + self.depth / 2
        boxes = [(self.width, self.depth)]
        if self.kind == "truss-corner":
            boxes = [(self.width, self.profile), (self.profile, self.depth)]
        return min(hypot(max(0.0, -left, left - width),
                         max(0.0, -back, back - depth))
                   for width, depth in boxes)

    def reaches(self, x: float, y: float, beside: float, end: float) -> bool:
        """Whether (x, y) is on the metal, no more than ``beside`` next to
        it, or ``end`` beyond an end of it. The middle of a ring and the
        open side of a corner are neither. A tower is all ends, and so is
        the outside of the joint of a corner: all of it leads to one
        point."""
        half_w, half_d = self.width / 2, self.depth / 2
        if self.kind == "truss-tower":
            return abs(x) <= half_w + end and abs(y) <= half_d + end
        if self.kind == "truss-corner":
            left, back = x + half_w, y + half_d     # from the outer corner
            across, down = self.profile + beside, -beside
            if min(left, back) < -end \
                    and max(left, back) < self.profile / 2 - end:
                return False
            return (down <= back <= across and down <= left
                    and x <= half_w + end) or (
                        down <= left <= across and down <= back
                        and y <= half_d + end)
        if self.closed:
            return (abs(x) <= half_w + beside and abs(y) <= half_d + beside
                    and self.off(x, y) <= self.profile / 2 + beside)
        return abs(x) <= half_w + end and abs(y) <= half_d + beside

    def direction(self, along: float) -> tuple:
        """The way the centre line runs at ``along``, one metre long."""
        if self.closed:
            angle = self.angle_at(along)
            x, y = (-self._radii[0] * sin(angle), self._radii[1] * cos(angle))
            return x / hypot(x, y), y / hypot(x, y)
        for start, end, way in self._pieces():
            if along <= end:
                break
        return way

    def _pieces(self) -> list:
        """The straight pieces of the centre line: where along it they
        start and end, and which way they run."""
        pieces, passed = [], 0.0
        for (x0, y0), (x1, y1) in zip(self._points, self._points[1:]):
            piece = hypot(x1 - x0, y1 - y0)
            pieces.append((passed, passed + piece,
                           ((x1 - x0) / piece, (y1 - y0) / piece)))
            passed += piece
        return pieces

    def crossings(self, x: float, y: float, value: float,
                  beyond: float = 0.0) -> list:
        """The places (a, b) of the centre line where a·x + b·y is
        ``value``: those with a certain X or Y of the stage. Not on a piece
        that hardly runs that way: there a centimetre would send a thing
        metres along it. A ring turns back without an end: up to ``beyond``
        past its farthest place that way it is this place."""
        if self.closed:
            a, b = self._radii[0] * x, self._radii[1] * y
            reach = hypot(a, b)
            if abs(value) > reach + max(1e-6, beyond):
                return []
            aside = acos(max(-1.0, min(1.0, value / reach)))
            return [self._on_ring(atan2(b, a) + turn)
                    for turn in (-aside, aside)]
        found = []
        for (start, end, way), (x0, y0) in zip(self._pieces(), self._points):
            runs = way[0] * x + way[1] * y
            if abs(runs) >= ALONG:
                along = (value - x0 * x - y0 * y) / runs
                if -1e-6 <= along <= end - start + 1e-6:
                    found.append((x0 + along * way[0], y0 + along * way[1]))
        return found

    # ── Pushed along ──────────────────────────────────────────────────

    def pushed(self, places, x: float, y: float) -> list:
        """How far things at ``places`` go, each (x, y), when all of them
        are pushed by (x, y).

        They go that far along the metal, to the side that is nearer to the
        push, and stop at its end, or where a ring turns back. All by the
        same way, so they keep their distances; none when they would have
        to go to different sides. A thing beside the metal goes as the
        place nearest to it. On a tower they go as pushed, up to the edge
        of the square."""
        if self.kind == "truss-tower":
            share = 1.0
            for place in places:
                for at, way, half in zip(self.nearest(*place), (x, y),
                                         (self.width / 2, self.depth / 2)):
                    if way:
                        room = half - at if way > 0 else half + at
                        share = min(share, max(0.0, room) / abs(way))
            return [(x * share, y * share)] * len(places)
        alongs = [self.along(*place) for place in places]
        if self.closed:
            way = self._way_round(alongs, x, y)
        else:
            ways = [self._way_from(along, x, y) for along in alongs]
            way = min(ways, key=abs)
            if min(ways) < 0 < max(ways):
                way = 0.0
        if not way:
            return [(0.0, 0.0)] * len(places)
        moves = []
        for along in alongs:
            (x0, y0), (x1, y1) = self.at(along), self.at(along + way)
            moves.append((x1 - x0, y1 - y0))
        return moves

    def _way_from(self, along: float, x: float, y: float) -> float:
        """How far a push moves a thing on a line or on arms, negative
        towards the start. It goes around the joint when the next arm runs
        that way too."""
        length, best = hypot(x, y), 0.0
        for side in (1, -1):
            at = along
            for start, end, way in self._pieces()[::side]:
                stop = end if side > 0 else start
                if (stop - at) * side <= 1e-9:
                    continue        # behind it
                if side * (way[0] * x + way[1] * y) < ALONG * length:
                    break
                at += side * min((stop - at) * side,
                                 length - abs(at - along))
            if abs(at - along) > abs(best) + 1e-9:
                best = at - along
        return best

    def _way_round(self, alongs, x: float, y: float) -> float:
        """How far a push turns things on a ring, clockwise positive: until
        their middle is where the ring reaches farthest that way. Not at
        all when they are all around it, or just opposite."""
        angles = [2 * pi * along / self.length for along in alongs]
        middle = (sum(map(cos, angles)) / len(angles),
                  sum(map(sin, angles)) / len(angles))
        if hypot(*middle) < 0.05:
            return 0.0
        goal = 2 * pi * self._way_to(atan2(
            self._radii[1] * y, self._radii[0] * x)) / self.length
        turn = (goal - atan2(middle[1], middle[0]) + pi) % (2 * pi) - pi
        if abs(turn) > pi - 1e-3:
            return 0.0
        way = turn * self.length / (2 * pi)
        return max(-hypot(x, y), min(hypot(x, y), way))

    # ── Another size ──────────────────────────────────────────────────

    def place_after(self, x: float, y: float, after: "TrussShape") -> tuple:
        """Where a thing that hangs at (x, y) is when the truss gets the
        size of ``after``, in the frame of that one, and whether it had to
        give way: it did not fit any more.

        On a straight truss it stays where it is, on a corner as far from
        the joint, on a ring at the same part of the way around it and as
        far beside the line as before. What does not fit goes to the end or
        to the edge. A thing beside the metal (projects from before v1.6)
        stays while the box of the truss still covers it."""
        box = [(now / 2 + 2e-4 if now < old else float("inf")) for old, now in
               ((self.width, after.width), (self.depth, after.depth))]
        on_metal = self.off(x, y) <= self.profile / 2 + 0.01
        if self.closed and on_metal:
            near, there = self.nearest(x, y), after.at(
                self.along(x, y) / self.length * after.length)
            share = min(1.0, after.profile / self.profile)
            return (there[0] + share * (x - near[0]),
                    there[1] + share * (y - near[1])), False
        if self.kind == "truss-corner":
            # From the outer corner of the joint, which stays in its place.
            corner = (after.width - self.width) / 2, \
                (after.depth - self.depth) / 2
            moved = x - corner[0], y - corner[1]
            fits = moved[0] <= after.width / 2 + 2e-4 \
                and moved[1] <= after.depth / 2 + 2e-4
            if not on_metal or fits and after.profile == self.profile:
                return (moved, False) if fits \
                    else (after.nearest(*moved), True)
            joint, way = after._pieces()[0][1], \
                self.along(x, y) - self._pieces()[0][1]
            return after.at(joint + way), not fits
        if self.kind == "truss-straight":
            box[1] = float("inf")   # the profile is the line
        if abs(x) <= box[0] and abs(y) <= box[1]:
            return (x, y), False
        return after.nearest(x, y), True

    # ── The ring ──────────────────────────────────────────────────────

    def _on_ring(self, angle: float) -> tuple:
        return self._radii[0] * cos(angle), self._radii[1] * sin(angle)

    def angle_at(self, along: float) -> float:
        """The angle of a ring at ``along``, in radians. The outer and the
        inner ring have the ends of their bays at the same one."""
        share = (along / self.length) % 1.0
        if self._table is None:
            return 2 * pi * share
        way = share * self.length
        n = min(bisect_right(self._table, way), _PIECES) - 1
        piece = self._table[n + 1] - self._table[n]
        return 2 * pi * (n + (way - self._table[n]) / piece) / _PIECES

    def _way_to(self, angle: float) -> float:
        share = (angle / (2 * pi)) % 1.0
        if self._table is None:
            return share * self.length
        n = min(int(share * _PIECES), _PIECES - 1)
        rest = share * _PIECES - n
        return self._table[n] + rest * (self._table[n + 1] - self._table[n])

    def _nearest_angle(self, x: float, y: float) -> float:
        if self._table is None:
            return atan2(y, x)

        def off(angle):
            ring_x, ring_y = self._on_ring(angle)
            return hypot(x - ring_x, y - ring_y)

        step = 2 * pi / 72
        best = min((n * step for n in range(72)), key=off)
        while step > 1e-9:
            step /= 2
            best = min((best, best - step, best + step), key=off)
        return best


#: Kept, because the plan asks for the same ones with every picture.
truss_shape = lru_cache(maxsize=256)(TrussShape)


def shape_of(element) -> TrussShape:
    """The metal of a stage element that is a truss, as it is now."""
    return truss_shape(element.kind, element.width, element.depth)
