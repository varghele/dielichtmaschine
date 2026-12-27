"""What the venue patches: the lamps by universe and address, and the lamp
types, for the printed plot (gui/plot_patch.py and its lamp key).

Names, places and heights are those of the fixture list
(``fixture_io.fixture_row``), addresses used twice those of the Fixtures tab
(``dmx_conflicts.lint_dmx_addresses``). Only the number of channels is asked
from the fixture file itself, because that is what the lamp in the truck has;
without a file, or without this mode in it, it is that of the project, and the
lamp says so.
"""

import re
from types import SimpleNamespace
from typing import NamedTuple, Optional

from config.models import FixtureMode
from utils.dmx_conflicts import DMX_MAX_ADDRESS, lint_dmx_addresses
from utils.fixture_io import fixture_row
from utils.fixture_library import get_definition, power_and_weight


def tidy(text: str) -> str:
    """A name without its stray spaces, as the fixture browser shows it."""
    return " ".join((text or "").split())


def natural(text: str) -> list:
    """Spot 2 before Spot 10."""
    return [(0, int(part), "") if part.isdecimal() else (1, 0, part)
            for part in re.split(r"(\d+)", text.casefold()) if part]


class Patched(NamedTuple):
    """A lamp with its addresses. ``row`` is that of the fixture list.
    ``channels`` is None when neither a file nor the project says how many
    there are; it then counts as one address. ``in_file``: the lamp has a
    fixture file, ``mode_in_file``: with this mode. ``watts`` and ``kilos``
    are None where the file does not say."""
    fixture: object
    row: dict
    maker: str
    model: str
    mode: str
    channels: Optional[int]
    in_file: bool
    mode_in_file: bool
    watts: Optional[float]
    kilos: Optional[float]

    @property
    def name(self) -> str:
        return tidy(self.row["name"])

    @property
    def called(self) -> str:
        """Maker and model."""
        return f"{self.maker} {self.model}".strip() or "?"

    @property
    def first(self) -> int:
        return self.row["address"]

    @property
    def last(self) -> int:
        return self.first + max(1, self.channels or 1) - 1


def patched(config, fixture) -> Patched:
    row = fixture_row(config, fixture)
    definition = get_definition(fixture.manufacturer, fixture.model)
    mode = next((mode for mode in definition.modes
                 if mode.name == fixture.current_mode), None) \
        if definition is not None else None
    channels = len(mode.channels) if mode is not None \
        else row["channels"] if fixture.available_modes else None
    return Patched(fixture, row, tidy(fixture.manufacturer),
                   tidy(fixture.model), tidy(fixture.current_mode), channels,
                   definition is not None, mode is not None,
                   *power_and_weight(definition, fixture.current_mode))


class Twice(NamedTuple):
    """Addresses that several lamps have."""
    first: int
    last: int
    lamps: list


class UniversePatch(NamedTuple):
    """A universe with its lamps by address. ``used`` is the number of its
    channels that they take, ``beyond`` those that go past the last one."""
    universe: int
    name: str
    lamps: list
    used: int
    twice: list
    beyond: list


def patch_list(config, shown) -> list:
    """[UniversePatch] of the lamps ``shown``, the lowest universe first. An
    address that one of them shares with a lamp that is not shown is used
    twice as well."""
    lamps = [patched(config, fixture) for fixture in config.fixtures]
    there = set(map(id, shown))
    # The check of the Fixtures tab, with the channels of the files.
    conflicts = lint_dmx_addresses([SimpleNamespace(
        universe=lamp.row["universe"], address=lamp.first, current_mode="",
        available_modes=[FixtureMode("", lamp.last - lamp.first + 1)])
        for lamp in lamps]).conflicts
    shared = {}
    for conflict in conflicts:
        pair = conflict.index_a, conflict.index_b
        if any(id(lamps[n].fixture) in there for n in pair):
            shared.setdefault((conflict.universe, conflict.overlap_start,
                               conflict.overlap_end), set()).update(pair)
    universes = {}
    for lamp in lamps:
        if id(lamp.fixture) in there:
            universes.setdefault(lamp.row["universe"], []).append(lamp)
    found = []
    for number in sorted(universes):
        there_are = sorted(universes[number], key=lambda lamp: (
            lamp.first, natural(lamp.name)))
        used = {address for lamp in there_are for address in range(
            lamp.first, min(lamp.last, DMX_MAX_ADDRESS) + 1)}
        universe = config.universes.get(number)
        found.append(UniversePatch(
            number, tidy(universe.name) if universe is not None else "",
            there_are, len(used),
            [Twice(first, last, sorted(
                (lamps[n] for n in who),
                key=lambda lamp: (lamp.first, natural(lamp.name))))
             for (where, first, last), who in sorted(
                 shared.items(), key=lambda item: item[0])
             if where == number],
            [lamp for lamp in there_are if lamp.last > DMX_MAX_ADDRESS]))
    return found


class LampType(NamedTuple):
    """The lamps of one model in one mode. ``sample`` says all about it but
    their number."""
    sample: Patched
    lamps: list


def lamp_types(config, shown) -> list:
    """[LampType] of these lamps, by maker, model and mode."""
    found = {}
    for fixture in shown:
        lamp = patched(config, fixture)
        # The model with every space: two files may differ in one.
        found.setdefault((fixture.manufacturer, fixture.model, lamp.mode,
                          lamp.channels, fixture.type), []).append(lamp)
    return sorted((LampType(lamps[0], lamps) for lamps in found.values()),
                  key=lambda kind: [natural(text) for text in (
                      kind.sample.maker, kind.sample.model,
                      kind.sample.mode)])


class Total(NamedTuple):
    """A sum over lamps, and how many of them say nothing."""
    value: float
    unknown: int


def total(lamps, what: str) -> Total:
    """``what`` is "watts", "kilos" or "channels"."""
    values = [getattr(lamp, what) for lamp in lamps]
    return Total(sum(value for value in values if value is not None),
                 sum(value is None for value in values))


def truss_of(config, fixture):
    """The truss a lamp hangs on, or None."""
    return next((e for e in config.stage_elements if fixture.docked_to
                 and e.element_id == fixture.docked_to), None)


def by_truss(config, lamps) -> list:
    """[(truss, its lamps)] by the names of the trusses, at the end (None,
    lamps) for those on none."""
    found = {}
    for lamp in lamps:
        truss = truss_of(config, lamp.fixture)
        found.setdefault(id(truss), (truss, []))[1].append(lamp)
    return sorted(found.values(), key=lambda item: (
        item[0] is None, natural(item[0].label if item[0] else "")))


def hangs_on(config, fixture) -> str:
    """The truss a lamp hangs on by its label, else its layer."""
    truss = truss_of(config, fixture)
    return tidy(truss.label) if truss is not None and truss.label.strip() \
        else tidy(fixture.layer)
