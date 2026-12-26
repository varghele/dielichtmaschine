"""The numbers of the lamps, for the labels on the real ones: from 1 on each
truss, from left to right as seen on the plan (decided by the user on
2026-12-26, number 8 in docs/stage-setup-plan.md).

A number is stored in ``Fixture.number``, None for none, and stays when the
lamp is moved. Two trusses may both have a 1. Two equal ones on one truss are
allowed too, and pointed out (``doubles``). Lamps that hang on nothing are one
series of their own.

``order_on`` is the order they are counted in. It takes a place in metres of
the stage, so that the plan can ask for lamps that are still in the hand
(gui/stage_move.py).
"""

from collections import Counter
from itertools import count
from math import cos, hypot, radians, sin

from config.models import primary_group
from utils.stage_element_catalog import is_tower, is_truss
from utils.truss_shape import shape_of

HIGHEST = 999

#: A truss that runs this much more to the back than to the side is upright.
UPRIGHT = 0.17


def _turned(x: float, y: float, degrees: float) -> tuple:
    """Clockwise on the plan, with y down the plan."""
    angle = radians(degrees)
    return x * cos(angle) - y * sin(angle), x * sin(angle) + y * cos(angle)


def order_on(truss, x: float, y: float, z: float) -> tuple:
    """Where a lamp comes among those on its truss, to sort by.

    From left to right on the plan, on a truss that runs from the front to
    the back from the back to the front, on a corner along both arms, on a
    ring clockwise from its back, on a tower from the top down."""
    if is_tower(truss.kind):
        return -round(z, 2), round(x, 2), -round(y, 2)
    shape = shape_of(truss)
    way = shape.along(*_turned(x - truss.x, truss.y - y, -truss.rotation))
    if shape.closed:
        back = shape.along(*_turned(0.0, -1e6, -truss.rotation))
        # A hair before the back is still at the back.
        way = (way - back + 0.005) % shape.length
    else:
        (x0, y0), (x1, y1) = shape.at(0.0), shape.at(shape.length)
        right, down = _turned(x1 - x0, y1 - y0, truss.rotation)
        upright = abs(right) <= UPRIGHT * hypot(right, down)
        if (down if upright else right) < 0:
            way = shape.length - way
    return round(way, 2), -round(z, 2)


#: Lamps on nothing are one column when it is no further from each to the
#: next, across the stage (metres).
COLUMN = 0.1


def in_columns(places) -> list:
    """The places (x, y, z) of lamps that hang on nothing, as they are
    counted: from left to right, and in one column from the back to the
    front."""
    columns, before = [], None
    for place in sorted(places):
        if before is None or place[0] - before > COLUMN + 1e-6:
            columns.append([])
        columns[-1].append(place)
        before = place[0]
    return [place for column in columns for place in sorted(
        column, key=lambda p: (-round(p[1], 2), -round(p[2], 2), p[0]))]


def free_numbers(taken):
    """The lowest numbers that are not taken, one after the other."""
    taken = set(taken)
    return (n for n in count(1) if n not in taken)


def all_numbered(numbers) -> bool:
    """Whether a lamp that is hung to lamps with these numbers gets one too:
    every one of them has a number, or there are none."""
    return all(number is not None for number in numbers)


# -- the lamps of a project --------------------------------------------------

def _trusses(config) -> dict:
    return {element.element_id: element
            for element in config.stage_elements or []
            if element.element_id and is_truss(element.kind)}


def _series(config, lamps) -> dict:
    """{id of the truss, "" for none: its lamps in their order}."""
    trusses, series = _trusses(config), {}
    for lamp in lamps:
        series.setdefault(
            lamp.docked_to if lamp.docked_to in trusses else "",
            []).append(lamp)
    for key, row in series.items():
        places = [(lamp.x, lamp.y, lamp.get_effective_z(
            primary_group(config, lamp))) for lamp in row]
        if key:
            order = [order_on(trusses[key], *place) for place in places]
        else:
            nth = {place: n for n, place in enumerate(in_columns(places))}
            order = [nth[place] for place in places]
        series[key] = [row[n] for n in sorted(range(len(row)),
                                              key=order.__getitem__)]
    return series


def lamps_in_order(config, truss) -> list:
    """The lamps on a truss as they are counted."""
    return _series(config, [
        lamp for lamp in config.fixtures if truss.element_id
        and lamp.docked_to == truss.element_id]).get(truss.element_id, [])


def _others(config, lamps) -> dict:
    """The numbers of all other lamps, by series."""
    own = set(map(id, lamps))
    return {key: [lamp.number for lamp in row] for key, row in _series(
        config, [lamp for lamp in config.fixtures
                 if id(lamp) not in own]).items()}


def new_numbers(config, lamps) -> list:
    """What "Number fixtures" gives these lamps: [(lamp, number)], from 1 in
    each series. A number that another lamp of the series has, which is not
    among them, is left out."""
    others = _others(config, lamps)
    return [pair for key, row in _series(config, lamps).items()
            for pair in zip(row, free_numbers(others.get(key, ())))]


def number_copies(config, copies) -> None:
    """The numbers of new copies, given as [(copy, original)]. The copy of
    a lamp with a number gets the next free one where it is now, any other
    only as every lamp that is hung does."""
    copies = list(copies)
    lamps = [copy for copy, _original in copies]
    others = _others(config, lamps)
    had = {id(copy) for copy, original in copies
           if original.number is not None}
    came = {id(copy) for copy, original in copies
            if copy.docked_to and copy.docked_to != original.docked_to}
    for key, row in _series(config, lamps).items():
        there = others.get(key, [])
        chosen = [lamp for lamp in row if id(lamp) in had or (
            id(lamp) in came and all_numbered(there))]
        for lamp, number in zip(chosen, free_numbers(there)):
            lamp.number = number


def doubles(config) -> dict:
    """{id of a truss: the numbers that more than one of its lamps has}."""
    trusses, seen = _trusses(config), {}
    for lamp in config.fixtures:
        if lamp.number is not None and lamp.docked_to in trusses:
            seen.setdefault(lamp.docked_to, Counter())[lamp.number] += 1
    return {key: twice for key, numbers in seen.items() if (
        twice := {n for n, times in numbers.items() if times > 1})}


def number_from(text):
    """A number from a file, None when there is none or it is no number
    from 1 to HIGHEST."""
    try:
        number = float(text)
    except (TypeError, ValueError):
        return None
    return int(number) if 1 <= number <= HIGHEST and number % 1 == 0 else None
