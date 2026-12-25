"""Places for new lamps and stage elements (utils/free_places.py, finding 15
of docs/stage-setup-plan.md): a free row at the front edge, not one pile."""

from itertools import combinations
from math import hypot
from random import Random

import pytest

from config.models import Configuration, StageElement
from tests.unit.test_stage_mouse import _lamp
from utils.free_places import beside_last, is_new_place, place_new_lamps


def stage(*lamps, width=10.0, depth=6.0, elements=()):
    return Configuration(fixtures=list(lamps), stage_width=width,
                         stage_height=depth, stage_elements=list(elements))


def add(config, count, kind="PAR"):
    lamps = [_lamp(f"{kind} {n}", 0.0, 0.0, kind) for n in range(count)]
    config.fixtures += lamps
    place_new_lamps(config, lamps)
    return [(lamp.x, lamp.y) for lamp in lamps]


@pytest.mark.parametrize("count, xs", [
    (1, [0.0]), (2, [-0.5, 0.5]), (3, [-1.0, 0.0, 1.0]),
    (10, [n - 4.5 for n in range(10)])])
def test_a_centred_row_at_the_front_edge(count, xs):
    assert add(stage(), count) == [(x, -2.5) for x in xs]


def test_a_further_row_when_one_is_full():
    places = add(stage(), 13)
    assert [y for _, y in places] == [-2.5] * 10 + [-1.5] * 3
    assert [x for x, _ in places[10:]] == [-1.0, 0.0, 1.0]


def test_bars_have_more_room():
    assert add(stage(), 3, "BAR") == [(-1.5, -2.5), (0.0, -2.5), (1.5, -2.5)]


def test_one_after_the_other_makes_a_row_too():
    config = stage()
    assert [add(config, 1)[0] for _ in range(5)] == [
        (0.0, -2.5), (1.0, -2.5), (-1.0, -2.5), (2.0, -2.5), (-2.0, -2.5)]


def test_a_set_beside_another_and_behind_it_when_there_is_no_room():
    config = stage()
    add(config, 4)
    assert add(config, 3) == [(x, -2.5) for x in (2.5, 3.5, 4.5)]
    assert add(config, 4) == [(x, -1.5) for x in (-1.5, -0.5, 0.5, 1.5)]


def test_not_on_lamps_that_are_there_and_these_stay():
    there = [_lamp("A", 0.2, -2.3), _lamp("B", 3.0, -2.5, "BAR", yaw=90.0,
                                          pitch=90.0,
                                          orientation_uses_group_default=False)]
    config = stage(*there)
    places = add(config, 5)
    assert [(f.x, f.y) for f in there] == [(0.2, -2.3), (3.0, -2.5)]
    assert places == [(x, -2.5) for x in (-4.5, -3.5, -2.5, -1.5, -0.5)]
    assert add(config, 6) == [
        (x, -1.5) for x in (-2.5, -1.5, -0.5, 0.5, 1.5, 2.5)]


@pytest.mark.parametrize("count", [5, 6, 8, 10, 12, 20, 40])
def test_lamps_in_the_middle_do_not_squeeze_the_new_ones(count):
    """One old lamp in each row; there is room for 54 a metre apart."""
    config = stage(*(_lamp(f"Old {n}", 0.0, n - 2.5) for n in range(6)))
    places = add(config, count)
    everyone = [(f.x, f.y) for f in config.fixtures]
    assert min(hypot(a - c, b - d) for (a, b), (c, d) in combinations(
        everyone, 2)) >= 0.99
    assert places == sorted(places, key=lambda place: (place[1], place[0]))


@pytest.mark.parametrize("seed", range(60))
def test_any_stage_with_any_lamps(seed):
    rng = Random(seed)
    width, depth = rng.uniform(6, 20), rng.uniform(4, 9)
    old = [_lamp(f"Old {n}", rng.uniform(-width / 2, width / 2),
                 rng.uniform(-depth / 2, depth / 2))
           for n in range(rng.choice([3, 10, 20]))]
    places = add(stage(*old, width=width, depth=depth),
                 rng.choice([1, 8, 40, 100]))
    assert all(abs(x) <= width / 2 and abs(y) <= depth / 2
               for x, y in places)
    assert min(hypot(x - f.x, y - f.y) for x, y in places
               for f in old) > 0.199
    assert min((hypot(a - c, b - d) for (a, b), (c, d) in combinations(
        places, 2)), default=1.0) > 0.199


def test_more_lamps_than_places_take_the_free_ones_first():
    config = stage(_lamp("Old", 0.0, 0.0), width=1.5, depth=1.0)
    places = add(config, 6)
    assert len(set(places)) == 3 and (0.0, 0.0) not in places[:2]


@pytest.mark.parametrize("width, depth", [
    (10.0, 6.0), (4.0, 3.0), (12.5, 8.3), (0.6, 0.6), (30.0, 2.0)])
@pytest.mark.parametrize("count", [1, 7, 64])
@pytest.mark.parametrize("kind", ["PAR", "BAR"])
def test_always_on_the_stage_and_never_on_each_other(
        width, depth, count, kind):
    config = stage(_lamp("A", 0.0, -depth / 2 + 0.5), width=width,
                   depth=depth)
    places = add(config, count, kind)
    assert all(abs(x) <= width / 2 and abs(y) <= depth / 2
               for x, y in places)
    if width * depth > 10:
        assert len(set(places)) == count
        assert (0.0, -depth / 2 + 0.5) not in places


def test_a_large_rig_on_a_small_stage_is_quick_and_apart():
    config = stage()
    add(config, 200)
    places = add(config, 280)
    assert len({(f.x, f.y) for f in config.fixtures}) == 480
    assert all(abs(x) <= 4.5 and abs(y) <= 2.5 for x, y in places)


def test_what_counts_as_placed_by_the_user():
    config = stage()
    add(config, 13)
    add(config, 1, "BAR")
    assert all(is_new_place(config, f) for f in config.fixtures)
    lamp = config.fixtures[0]
    for change in ({"y": -2.0}, {"x": 0.4}, {"docked_to": "t"},
                   {"z": 1.0, "z_uses_group_default": False}):
        before = {name: getattr(lamp, name) for name in change}
        vars(lamp).update(change)
        assert not is_new_place(config, lamp), change
        vars(lamp).update(before)
    lamp.x = lamp.y = 0.0       # the pile of an older project
    assert is_new_place(config, lamp)


class TestElements:
    def test_the_first_is_in_the_middle(self):
        assert beside_last(stage(), 3.0, 0.3) == (0.0, 0.0)

    def test_right_left_behind_in_front(self):
        config = stage()
        places = []
        for _ in range(8):
            x, y = beside_last(config, 3.0, 0.3)
            config.stage_elements.append(StageElement(
                "truss-straight", x=x, y=y, width=3.0, depth=0.3))
            places.append((x, y))
        assert places[:3] == [(0.0, 0.0), (3.5, 0.0), (3.5, 1.0)]
        assert len(set(places)) == 8
        assert all(abs(x) <= 3.5 and abs(y) <= 2.85 for x, y in places)

    def test_beside_a_turned_one(self):
        config = stage(elements=[StageElement(
            "truss-straight", x=0.0, y=0.0, width=5.0, depth=0.3,
            rotation=90.0)])
        assert beside_last(config, 3.0, 0.3) == (2.5, 0.0)

    def test_a_full_stage(self):
        config = stage(elements=[StageElement(
            "riser", x=0.0, y=0.0, width=10.0, depth=6.0)] * 1)
        first = beside_last(config, 1.0, 1.0)
        assert first == (6.0, 0.0)
