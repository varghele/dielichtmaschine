"""Where the metal of a truss is: places along its centre line and the one
nearest to a place beside it (utils/truss_shape.py)."""

from math import hypot, pi

import pytest

from config.models import StageElement
from utils.truss_shape import TrussShape, bays, shape_of

TRUSSES = [("truss-straight", 8.0, 0.3), ("truss-corner", 3.0, 2.0),
           ("truss-circle", 3.0, 3.0), ("truss-circle", 3.0, 2.0)]


@pytest.mark.parametrize("kind, width, depth", TRUSSES)
def test_along_and_back(kind, width, depth):
    shape = TrussShape(kind, width, depth)
    for n in range(1, 40):
        along = shape.length * n / 40
        x, y = shape.at(along)
        assert shape.along(x, y) == pytest.approx(along, abs=1e-3)
        near_x, near_y = shape.nearest(x, y)
        assert near_x == pytest.approx(x, abs=1e-3)
        assert near_y == pytest.approx(y, abs=1e-3)


@pytest.mark.parametrize("kind, width, depth", TRUSSES)
def test_nothing_is_nearer(kind, width, depth):
    shape = TrussShape(kind, width, depth)
    places = [shape.at(shape.length * n / 2000) for n in range(2001)]
    for x, y in ((0.3, 0.2), (-2.0, 1.0), (1.2, -0.7), (0.9, 5.0)):
        near = shape.nearest(x, y)
        best = min(hypot(x - a, y - b) for a, b in places)
        assert hypot(x - near[0], y - near[1]) <= best + 1e-6


def test_even_steps_on_an_oval():
    shape = TrussShape("truss-circle", 6.0, 2.0)
    places = [shape.at(shape.length * n / 200) for n in range(201)]
    steps = [hypot(c - a, d - b)
             for (a, b), (c, d) in zip(places, places[1:])]
    assert min(steps) == pytest.approx(max(steps), rel=0.02)


def test_where_it_starts_and_ends():
    line = TrussShape("truss-straight", 8.0, 0.3)
    assert (line.at(0), line.at(99)) == ((-4.0, 0.0), (4.0, 0.0))
    arms = TrussShape("truss-corner", 3.0, 2.0)
    assert arms.at(0) == (1.5, -0.85)
    assert arms.at(99) == (-1.35, 1.0)
    assert arms.length == pytest.approx(2.85 + 1.85)
    ring = TrussShape("truss-circle", 3.0, 3.0)
    assert ring.length == pytest.approx(pi * 2.7)
    for along in (0, ring.length):
        x, y = ring.at(along)
        assert x == pytest.approx(1.35)
        assert y == pytest.approx(0.0, abs=1e-9)


def test_a_tower_is_a_square():
    tower = TrussShape("truss-tower", 0.5, 0.5)
    assert tower.nearest(0.1, -0.2) == (0.1, -0.2)
    assert tower.nearest(3.0, 0.1) == (0.25, 0.1)
    assert tower.length == 0


def test_a_small_truss_keeps_its_gap():
    for kind in ("truss-corner", "truss-circle"):
        shape = shape_of(StageElement(kind, width=0.4, depth=0.4))
        assert 0 < shape.profile <= 0.2
        assert shape.length > 0


@pytest.mark.parametrize("length, count", [
    (0.1, 1), (0.5, 1), (0.74, 1), (0.75, 2), (3.0, 6), (8.0, 16)])
def test_bays_leave_no_rest(length, count):
    assert bays(length) == count
