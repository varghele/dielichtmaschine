"""What the venue patches (utils/patch_list.py), compared with the project,
the fixture list and the check of the Fixtures tab. The printed pages are in
test_plot_venue.py."""

import xml.etree.ElementTree as ET

import pytest

import utils.fixture_library as fl
from config.models import (Configuration, FixtureMode, StageElement,
                           Universe)
from tests.unit.test_gdtf_loader import SPOT_DESCRIPTION, _write_gdtf
from tests.unit.test_plot_page import DEMOS, demo
from tests.unit.test_plot_truth import lamp
from utils.dmx_conflicts import lint_dmx_addresses
from utils.fixture_io import fixture_row
from utils.fixture_library import (definition_from_qxf_root, get_definition,
                                   power_and_weight)
from utils.patch_list import (hangs_on, lamp_types, natural, patch_list,
                              patched, tidy, total)

HERO = ("Varytec", "Hero Spot 60", "14 Channel", "MH")
WILD = ("Stairville", "Retro Flat Par 18x12W RGBW ", "8 Channel", "PAR")
NOBODY = ("Nobody", "Mystery Light", "Mode X", "PAR")


def one(name, model, universe, address, x=0.0, y=0.0, channels=6, **more):
    """A lamp of this (maker, model, mode, type)."""
    fixture = lamp(name, x, y, kind=model[3], **more)
    fixture.manufacturer, fixture.model, fixture.current_mode = model[:3]
    fixture.available_modes = [FixtureMode(model[2], channels)]
    fixture.universe, fixture.address = universe, address
    return fixture


@pytest.mark.parametrize("name", DEMOS)
def test_the_demos_against_the_project(name):
    config = demo(name)
    found = patch_list(config, config.fixtures)
    assert [universe.universe for universe in found] == sorted(
        {fixture.universe for fixture in config.fixtures})
    there = [found_lamp for universe in found for found_lamp in universe.lamps]
    assert len(there) == len(config.fixtures)
    for item in there:
        row = fixture_row(config, item.fixture)
        assert (item.first, item.channels) == (row["address"],
                                               row["channels"])
    clean = not lint_dmx_addresses(config.fixtures).conflicts
    assert clean == (not any(universe.twice for universe in found))
    if clean:
        assert sum(universe.used for universe in found) == total(
            there, "channels").value


def test_order_and_names():
    config = Configuration(
        fixtures=[one("Spot 10", NOBODY, 2, 7), one("Spot 2", NOBODY, 2, 7),
                  one("  Wild  par ", WILD, 1, 40), one("A", HERO, 1, 1)],
        universes={1: Universe(1, output={}, name=" Floor ")})
    found = patch_list(config, config.fixtures)
    assert [[item.name for item in universe.lamps] for universe in found] == [
        ["A", "Wild par"], ["Spot 2", "Spot 10"]]
    assert [universe.name for universe in found] == ["Floor", ""]
    assert found[0].lamps[1].called == "Stairville Retro Flat Par 18x12W RGBW"
    assert found[0].used == 14 + 8


def test_addresses_used_twice():
    config = Configuration(fixtures=[
        one("A", NOBODY, 1, 1), one("B", NOBODY, 1, 4),
        one("C", NOBODY, 1, 20), one("D", NOBODY, 2, 1)])
    first, second = patch_list(config, config.fixtures)
    assert [(twice.first, twice.last, [item.name for item in twice.lamps])
            for twice in first.twice] == [(4, 6, ["A", "B"])]
    assert first.used == 9 + 6 and second.twice == []
    # The same with B not shown, but B has no row and takes no channel.
    first, _second = patch_list(config, [
        fixture for fixture in config.fixtures if fixture.name != "B"])
    assert [item.name for item in first.lamps] == ["A", "C"]
    assert [item.name for item in first.twice[0].lamps] == ["A", "B"]
    assert first.used == 12
    # Two that are both not shown are nobody's business here.
    first, = patch_list(config, config.fixtures[2:3])
    assert first.twice == []


def test_past_the_last_channel():
    config = Configuration(fixtures=[one("A", NOBODY, 1, 510)])
    universe, = patch_list(config, config.fixtures)
    assert universe.used == 3
    assert [item.name for item in universe.beyond] == ["A"]


def test_the_channels_are_those_of_the_file():
    """What the project has stored may be older."""
    config = Configuration(fixtures=[one("A", HERO, 1, 1, channels=9)])
    found = patched(config, config.fixtures[0])
    assert (found.channels, found.in_file, found.mode_in_file) == (
        14, True, True)
    config.fixtures[0].current_mode = "Gone"
    config.fixtures[0].available_modes = [FixtureMode("Gone", 9)]
    found = patched(config, config.fixtures[0])
    assert (found.channels, found.in_file, found.mode_in_file) == (
        9, True, False)


def test_nothing_known():
    fixture = one("A", ("", "", "", "PAR"), 1, 5)
    fixture.available_modes = []
    found = patched(Configuration(fixtures=[fixture]), fixture)
    assert found.channels is None and found.first == found.last == 5
    assert found.called == "?" and (found.watts, found.kilos) == (None, None)


def test_lamp_types():
    config = Configuration(fixtures=[
        one("A", WILD, 1, 1), one("B", HERO, 1, 20), one("C", WILD, 1, 40),
        one("D", (*WILD[:2], "Other", "PAR"), 1, 60)])
    assert [(kind.sample.model, kind.sample.mode, len(kind.lamps))
            for kind in lamp_types(config, config.fixtures)] == [
        (WILD[1].strip(), "8 Channel", 2), (WILD[1].strip(), "Other", 1),
        (HERO[1], "14 Channel", 1)]


def test_what_it_hangs_on():
    fixture = one("A", HERO, 1, 1, layer="Layer 1")
    config = Configuration(fixtures=[fixture], stage_elements=[
        StageElement("truss-straight", 0, 0, label=" Front ",
                     element_id="t")])
    assert hangs_on(config, fixture) == "Layer 1"
    fixture.docked_to = "t"
    assert hangs_on(config, fixture) == "Front"
    config.stage_elements[0].label = ""
    assert hangs_on(config, fixture) == "Layer 1"


def test_a_sum_counts_what_is_missing():
    config = Configuration()
    lamps = [patched(config, one("A", kind, 1, 1))
             for kind in (HERO, WILD, NOBODY)]
    assert total(lamps, "watts") == (100.0 + 188.0, 1)


def test_small_things():
    assert tidy("  a   b ") == "a b" and tidy(None) == ""
    assert sorted(["S 10", "s 2", "S"], key=natural) == ["S", "s 2", "S 10"]


class TestPowerAndWeight:
    def test_of_a_file(self):
        assert power_and_weight(
            get_definition(*HERO[:2]), HERO[2]) == (100.0, 4.6)
        assert power_and_weight(None, "") == (None, None)

    @pytest.mark.parametrize("watts, kilos, found", [
        ("0", "0", (None, None)), ("12", "", (12.0, None)),
        ("much", "3.5", (None, 3.5))])
    def test_a_zero_is_not_a_number(self, watts, kilos, found):
        root = ET.fromstring(
            "<F><Manufacturer>M</Manufacturer><Model>N</Model><Physical>"
            f"<Dimensions Weight='{kilos}'/>"
            f"<Technical PowerConsumption='{watts}'/></Physical></F>")
        assert power_and_weight(
            definition_from_qxf_root(root, "f"), "") == found

    def test_a_mode_with_its_own_numbers(self):
        """The Stage Blinder Series of Showtec: 2600 W, and 650 W with one of
        its lamps. The first of both was printed for every mode."""
        def block(watts, kilos):
            return (f"<Physical><Dimensions Weight='{kilos}'/><Technical "
                    f"PowerConsumption='{watts}'/></Physical>")
        root = ET.fromstring(
            "<F xmlns='http://www.qlcplus.org/FixtureDefinition'>"
            "<Manufacturer>M</Manufacturer><Model>N</Model>"
            f"<Mode Name='One'>{block(650, 2)}</Mode><Mode Name='Four'/>"
            f"<Mode Name='Bare'><Physical/></Mode>{block(2600, 2)}</F>")
        definition = definition_from_qxf_root(root, "f")
        assert power_and_weight(definition, "One") == (650.0, 2.0)
        assert power_and_weight(definition, "Four") == (2600.0, 2.0)
        # Its own block is all it has.
        assert power_and_weight(definition, "Bare") == (None, None)
        # Of a mode that is not there it depends on which one it is.
        assert power_and_weight(definition, "Gone") == (None, None)
        root.remove(root[-2])
        assert power_and_weight(definition, "Gone") == (None, 2.0)

    @pytest.mark.parametrize("weight, found", [("7.5", 7.5), (None, None)])
    def test_of_a_gdtf_file(self, tmp_path, monkeypatch, weight, found):
        """It has no power of the lamp, only that of its light source."""
        text = SPOT_DESCRIPTION
        if weight:
            text = text.replace(
                "  <Models>", "  <PhysicalDescriptions><Properties><Weight "
                f'Value="{weight}"/></Properties></PhysicalDescriptions>\n'
                "  <Models>", 1)
        _write_gdtf(tmp_path, "Testlight@Test_Spot_60.gdtf", text)
        monkeypatch.setattr(fl, "fixture_search_dirs",
                            lambda: [(str(tmp_path), "gdtf")])
        fl.clear_library_cache()
        try:
            assert power_and_weight(get_definition(
                "Testlight", "Test Spot 60"), "") == (None, found)
        finally:
            fl.clear_library_cache()
