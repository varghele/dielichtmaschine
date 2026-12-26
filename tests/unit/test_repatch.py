"""utils/repatch.py: free addresses for lamps that get another mode or
universe."""

import random

import pytest

from config.models import Fixture, FixtureMode
from utils.dmx_conflicts import lint_dmx_addresses
from utils.repatch import free_addresses


def lamp(universe, address, channels=8):
    return Fixture(universe=universe, address=address, manufacturer="M",
                   model="X", name=f"{universe}.{address}", groups=[],
                   current_mode="Std", type="PAR",
                   available_modes=[FixtureMode("Std", channels)])


def row(*addresses, universe=1, channels=8):
    return [lamp(universe, address, channels) for address in addresses]


def ask(lamps, channels, others=(), universe=None):
    found = free_addresses([*lamps, *others], [
        (one, universe or one.universe, channels) for one in lamps])
    if found.addresses is None:
        return found.full
    return [found.addresses[id(one)] for one in lamps]


class TestAWiderMode:
    def test_one_behind_the_other(self):
        assert ask(row(1, 9, 17, 25), 51) == [1, 52, 103, 154]

    def test_those_that_fit_stay(self):
        assert ask(row(1, 9, 200, 300), 51) == [1, 52, 200, 300]
        assert ask(row(1, 9, 17), 8) == [1, 9, 17]
        assert ask(row(1, 9, 17), 4) == [1, 9, 17]

    def test_around_the_others(self):
        assert ask(row(1, 9), 51, row(60)) == [1, 68]
        assert ask(row(1), 51, row(9)) == [17]

    def test_at_the_end_the_ones_before_give_way(self):
        assert ask(row(490), 51) == [1]
        assert ask(row(100, 490), 51) == [100, 151]
        # The last does not fit behind the others: as few as possible move.
        assert ask(row(100, 300, 460, 470, 480), 51) == [
            100, 300, 351, 402, 453]

    def test_no_room(self):
        assert ask(row(1, 9, 17), 200) == 1
        assert ask(row(1), 300, row(250)) == 1

    def test_lamps_that_share_an_address_still_do(self):
        assert ask(row(1, 1, 9), 20) == [1, 1, 21]
        assert ask(row(3, 3), 20, row(11)) == [19, 19]

    def test_an_overlap_that_is_there_may_stay(self):
        assert ask(row(1, 5), 8) == [1, 5]
        assert ask(row(1), 8, row(5)) == [1]


class TestAnotherUniverse:
    def test_the_same_address_when_it_is_free(self):
        assert ask(row(1, 100), 8, universe=2) == [1, 100]

    def test_beside_those_that_are_there(self):
        assert ask(row(1, 9, 17), 8, row(1, 9, 30, universe=2),
                   universe=2) == [17, 38, 46]

    def test_an_overlap_in_the_old_universe_does_not_count(self):
        assert ask(row(1), 8, [*row(5), *row(5, universe=2)],
                   universe=2) == [13]

    def test_full(self):
        assert ask(row(1), 8, row(1, channels=510, universe=2),
                   universe=2) == 2


@pytest.mark.parametrize("seed", range(60))
def test_the_rules_hold_for_any_rig(seed):
    choose = random.Random(seed)
    lamps = [lamp(choose.randint(1, 2), choose.randint(1, 500),
                  choose.choice((1, 6, 12)))
             for _ in range(choose.randint(2, 30))]
    chosen = [one for one in lamps if choose.random() < 0.5] or lamps[:1]
    universe = choose.choice((None, 1, 2))
    channels = choose.choice((None, 3, 12, 40))
    before = {(c.universe, frozenset((c.index_a, c.index_b)))
              for c in lint_dmx_addresses(lamps).conflicts}
    old = {id(one): (one.universe, one.address) for one in chosen}
    wanted = [(one, universe or one.universe,
               channels or one.available_modes[0].channels) for one in chosen]
    found = free_addresses(lamps, wanted)
    if found.addresses is None:
        needed = sum(n for _one, there, n in wanted if there == found.full)
        assert needed > 100, "that would have fitted somewhere"
        return
    for one, there, n in wanted:
        one.universe, one.address = there, found.addresses[id(one)]
        one.available_modes = [FixtureMode("Std", n)]
    lint = lint_dmx_addresses(lamps)
    assert not {(c.universe, frozenset((c.index_a, c.index_b)))
                for c in lint.conflicts} - before
    moved = set(map(id, chosen))
    assert not any(id(lamps[o.index]) in moved for o in lint.overflows)
    for there in {there for _one, there, _n in wanted}:
        order = sorted((one for one, to, _n in wanted if to == there),
                       key=lambda one: old[id(one)])
        addresses = [one.address for one in order]
        assert addresses == sorted(addresses)
