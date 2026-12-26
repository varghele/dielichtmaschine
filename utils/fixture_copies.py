"""Copies of fixtures, the same on the Fixtures tab and on the Stage tab:
name, address, groups and universes. Where a copy stands is up to the tab."""

import copy

from config.models import Fixture, FixtureGroup
from utils.dmx_conflicts import fixture_channel_count


def add_copy(config, original: Fixture) -> Fixture:
    """Append a copy of a fixture to the project, at the next free address
    of its universe or of a later one. Without a number: it depends on where
    the copy will be (``number_copies`` of utils/fixture_numbers.py).
    ``settle`` after the last one."""
    universe, address = _free_address(
        config, original.universe, fixture_channel_count(original))
    # A full copy, so no property can be forgotten.
    new = copy.deepcopy(original)
    new.name = _copy_name(config, original.name)
    new.universe, new.address, new.number = universe, address, None
    config.fixtures.append(new)
    return new


def settle(config) -> None:
    """The new fixtures join their groups and get their universes."""
    refresh_groups(config)
    config.ensure_universes_for_fixtures()


def _free_address(config, universe: int, channels: int) -> tuple:
    dark = config.dark_universes()      # they would have no output
    while channels <= 512:
        if universe not in dark:
            address = 1
            for start, count in sorted(
                    (f.address, fixture_channel_count(f))
                    for f in config.fixtures if f.universe == universe):
                if address + channels <= start:
                    break
                address = max(address, start + count)
            if address + channels - 1 <= 512:
                return universe, address
        universe += 1
    return universe, 1


def _copy_name(config, name: str) -> str:
    """"M1 (Copy)", then "M1 (Copy 2)", "M1 (Copy 3)"."""
    taken = {f.name for f in config.fixtures}
    candidate, n = f"{name} (Copy)", 2
    while candidate in taken:
        candidate, n = f"{name} (Copy {n})", n + 1
    return candidate


def refresh_groups(config) -> None:
    """Rebuild the groups' members from the fixtures. The group objects
    stay, so none of their settings can be forgotten. A group whose last
    fixture left is dropped; one that was empty before (just created, or
    loaded that way) stays until it is deleted."""
    members = {}
    for fixture in config.fixtures:
        # Full membership: a fixture appears in EVERY group it lists
        # (multi-group plan stage 1), not just its primary one.
        for group_name in fixture.groups:
            members.setdefault(group_name, []).append(fixture)

    groups = {}
    for name, fixtures in members.items():
        group = config.groups.get(name) or FixtureGroup(name, [])
        # The LIVE order (list as-is) is the truth, not the
        # possibly-stale snapshot; newcomers go to the end.
        order = {id(f): i for i, f in enumerate(group.fixtures)}
        fixtures.sort(key=lambda f: order.get(id(f), len(order)))
        if set(order) != {id(f) for f in fixtures}:
            group.capabilities = None   # detected for other members
        group.fixtures = fixtures
        group.fixture_order = [f.name for f in fixtures]
        group.apply_fixture_order()     # spatial groups re-sort
        groups[name] = group
    for name, group in config.groups.items():
        if not group.fixtures:
            groups.setdefault(name, group)
    config.groups = groups
