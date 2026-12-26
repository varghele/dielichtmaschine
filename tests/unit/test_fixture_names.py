"""The real names in the fixture files, and the search in them
(utils/fixture_names.py).

Contract: maker, model and type are read from the files, tidy for the
screen; the definition keeps its strings with every space. Words are found in
any order, whatever the case and the hyphens."""

import os
import zipfile

import pytest

from utils import fixture_library as library
from utils.fixture_names import (
    FixtureNames, known_names, matches, read_names, search_text,
    search_words)

BUNDLED = library.project_custom_fixtures_dir()
PAR = os.path.join(BUNDLED, "Stairville-Retro-Flat-Par-18x12W-RGBW-.qxf")

HEAD = ('<?xml version="1.0" encoding="UTF-8"?>\n'
        '<FixtureDefinition xmlns="http://www.qlcplus.org/FixtureDefinition">'
        '\n')


def names_in(tmp_path, text, name="a.qxf"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    assert read_names([str(path)])
    return known_names(str(path))


@pytest.fixture(autouse=True)
def fresh():
    library.clear_library_cache()
    yield
    library.clear_library_cache()


def test_every_bundled_file_as_its_definition_says():
    paths = [os.path.join(BUNDLED, name) for name in os.listdir(BUNDLED)
             if name.endswith(".qxf")]
    assert read_names(paths)
    for path in paths:
        definition = library.parse_fixture_file(path)
        assert known_names(path) == (
            " ".join(definition.manufacturer.split()),
            " ".join(definition.model.split()), definition.qlc_type,
            definition.key)


def test_the_stored_model_keeps_its_space():
    read_names([PAR])
    assert known_names(PAR).model == "Retro Flat Par 18x12W RGBW"
    assert library.parse_fixture_file(PAR).model \
        == "Retro Flat Par 18x12W RGBW "
    assert library.find_fixture_file(
        "Stairville", "Retro Flat Par 18x12W RGBW ") == PAR
    assert library.find_fixture_file(
        "Stairville", "Retro Flat Par 18x12W RGBW") is None


def test_marks_and_umlauts(tmp_path):
    assert names_in(tmp_path, HEAD + "<Manufacturer>H&amp;K Bühne</Manufacturer>"
                    "<Model>A &lt;1&gt; </Model><Type>Dimmer</Type>") \
        == FixtureNames("H&K Bühne", "A <1>", "Dimmer",
                        ("H&K Bühne", "A <1> "))


def test_a_file_written_in_an_unusual_way(tmp_path):
    """Attributes in the tags, or a long text before them."""
    assert names_in(
        tmp_path, HEAD + "<!--" + "x" * 5000 + "--><Manufacturer a='1'>M"
        "</Manufacturer><Model>N</Model></FixtureDefinition>")[:2] \
        == ("M", "N")


def test_a_broken_file_has_none(tmp_path):
    assert names_in(tmp_path, "not xml <") is None
    assert names_in(tmp_path, "no zip", "b.gdtf") is None
    assert read_names([str(tmp_path / "gone.qxf")])


@pytest.mark.parametrize("attribute, kind",
                         [("Pan", "Moving Head"), ("Dimmer", "")])
def test_gdtf(tmp_path, attribute, kind):
    """It has no word for the type: what pans or tilts is a moving head,
    as for the loader. The list of attributes alone says nothing."""
    path = tmp_path / "x.gdtf"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("description.xml", (
            '<GDTF><FixtureType Manufacturer="Robe" Name="Pointe ">'
            '<Attribute Name="Pan"/>'
            f'<LogicalChannel Attribute="{attribute}"/>'
            '</FixtureType></GDTF>'))
    assert read_names([str(path)])
    assert known_names(str(path)) == (
        "Robe", "Pointe", kind, ("Robe", "Pointe "))


def test_no_time_left_reads_nothing():
    assert not read_names([PAR], seconds=0)
    assert known_names(PAR) is None
    assert read_names([PAR]) and read_names([PAR], seconds=0)


def test_read_again_after_the_files_changed(tmp_path):
    text = HEAD + "<Manufacturer>M</Manufacturer><Model>{}</Model>"
    assert names_in(tmp_path, text.format("Old")).model == "Old"
    library.invalidate_fixture_caches()
    assert names_in(tmp_path, text.format("New")).model == "New"


@pytest.mark.parametrize("typed, found", [
    ("retro flat", True), ("FLAT retro", True), ("retro-flat", True),
    ("par stairville", True), ("retro_flat rgbw", True), ("", True),
    ("color changer", True), ("retro spot", False),
    ("retroflat", True), ("flatpar", True), ("colorchanger", True),
    ("par18x12w stairville", True),
    # Over the end of a word, or from the maker into the model.
    ("tpar", False), ("stairvilleretro", False), ("rgbwcolor", False)])
def test_words(typed, found):
    text = search_text("Stairville", "Retro Flat Par 18x12W RGBW",
                       "Color Changer")
    assert matches(search_words(typed), text) is found


@pytest.mark.parametrize("typed, names", [
    ("movinghead", ("Robe", "Robin 600", "Moving Head")),
    ("movinghead", ("Eurolite", "TMH-7 Moving-Head", "")),
    ("macaura", ("Martin", "MAC Aura", "Moving Head")),
    ("claypaky", ("Clay Paky", "Mythos", "")),
    ("par64", ("Generic", "PAR 64", "Dimmer")),
    ("7x10w", ("Varytec", "LED Pad 7 7x10W", ""))])
def test_written_as_one_word(typed, names):
    assert matches(search_words(typed), search_text(*names))


@pytest.mark.parametrize("typed", ["led-bar", "led bar", "ledbar", "LED_BAR"])
@pytest.mark.parametrize("name", ["LED-BAR", "LED Bar", "Pixel LED_Bar 4"])
def test_hyphens_in_the_name(typed, name):
    assert matches(search_words(typed), search_text("Varghele", name))
