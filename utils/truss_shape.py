"""Where the metal of a truss is, for each kind, in metres.

The one place that knows it: the drawing asks for the bays
(gui/truss_drawing.py), docking and spreading can ask for the nearest place
on the metal and for places along it.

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
from math import atan2, cos, hypot, pi, sin

#: The drawing, not the lengths of real pieces.
BAY_M = 0.5
PROFILE_M = 0.3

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
