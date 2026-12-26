"""New addresses for lamps that get another mode or another universe: free
ones for all of them, or none at all. Pure functions over the lamps, the
Fixtures tab writes the result."""

from typing import Dict, NamedTuple, Optional

from utils.dmx_conflicts import DMX_MAX_ADDRESS, fixture_address_range


class Repatch(NamedTuple):
    """``addresses``: {id of a lamp: its address}, None when there is no room
    for all of them in ``full``, a universe."""
    addresses: Optional[Dict[int, int]]
    full: Optional[int] = None


class _Unit(NamedTuple):
    """Lamps that have the same channels: some rigs do so on purpose, and
    they still have them in common afterwards."""
    lamps: list
    universe: int       # as it is now
    start: int
    end: int
    channels: int       # as they will be


def free_addresses(fixtures, wanted) -> Repatch:
    """Addresses for ``wanted``, [(lamp, its universe to be, its number of
    channels to be)], among all ``fixtures``.

    A lamp stays at its address when it fits there. Others go to the next
    free one behind it, or else to one before it. The lamps keep their order,
    and none overlaps another that it did not overlap before. When a lamp
    finds no room, those before it move together, as few as possible."""
    moving = {id(lamp) for lamp, _universe, _channels in wanted}
    addresses = {}
    for universe in sorted({universe for _lamp, universe, _n in wanted}):
        units = {}
        for lamp, _universe, channels in sorted(
                (entry for entry in wanted if entry[1] == universe),
                key=lambda entry: (entry[0].universe, entry[0].address)):
            start, end = fixture_address_range(lamp)
            units.setdefault(
                (lamp.universe, start, end, channels),
                _Unit([], lamp.universe, start, end, channels)
            ).lamps.append(lamp)
        starts = _in_order(list(units.values()), sorted(
            fixture_address_range(lamp) for lamp in fixtures
            if lamp.universe == universe and id(lamp) not in moving),
            universe)
        if starts is None:
            return Repatch(None, universe)
        for unit, start in zip(units.values(), starts):
            addresses.update((id(lamp), start) for lamp in unit.lamps)
    return Repatch(addresses)


def channels_needed(wanted, universe: int) -> int:
    """All channels the lamps want in a universe, for the message."""
    return sum(channels for _lamp, there, channels in wanted
               if there == universe)


def _in_order(units, others, universe) -> Optional[list]:
    """The start of each unit, None when they do not all fit. ``others``:
    the sorted ranges of the lamps that stay."""
    starts = []
    for n, unit in enumerate(units):
        start = unit.start if _fits(units, starts, unit, others, universe) \
            else _free(units, starts, unit, others)
        if start is not None:
            starts.append(start)
            continue
        if _packed(units, [], n + 1, others) is None:
            return None
        for kept in range(n - 1, -1, -1):
            closer = _packed(units, starts[:kept], n + 1, others)
            if closer is not None:
                starts = closer
                break
    return starts


def _fits(units, starts, unit, others, universe) -> bool:
    """Whether a unit can stay where it is."""
    start, end = unit.start, unit.start + unit.channels - 1
    if end > DMX_MAX_ADDRESS or starts and start < starts[-1]:
        return False
    ranges = [(s, e, s, e, universe) for s, e in others] + [
        (at, at + other.channels - 1, other.start, other.end, other.universe)
        for other, at in zip(units, starts)]
    for now_start, now_end, was_start, was_end, was_universe in ranges:
        if _overlap(start, end, now_start, now_end) and not (
                was_universe == unit.universe
                and _overlap(unit.start, unit.end, was_start, was_end)):
            return False
    return True


def _overlap(start, end, other_start, other_end) -> bool:
    return start <= other_end and other_start <= end


def _free(units, starts, unit, others) -> Optional[int]:
    first = _behind(units, starts)
    start = _first_free(max(first, unit.start), unit.channels, others)
    return start if start is not None \
        else _first_free(first, unit.channels, others)


def _behind(units, starts) -> int:
    """The first address behind all units that have a place."""
    return max((start + unit.channels
                for unit, start in zip(units, starts)), default=1)


def _packed(units, starts, count, others) -> Optional[list]:
    """``starts``, and the units after them as far in front as they go."""
    behind, starts = _behind(units, starts), list(starts)
    for unit in units[len(starts):count]:
        start = _first_free(behind, unit.channels, others)
        if start is None:
            return None
        starts.append(start)
        behind = start + unit.channels
    return starts


def _first_free(start: int, channels: int, others) -> Optional[int]:
    """The first free address from ``start`` on, None when there is none."""
    for other_start, other_end in others:
        if start + channels <= other_start:
            break
        start = max(start, other_end + 1)
    return start if start + channels - 1 <= DMX_MAX_ADDRESS else None
