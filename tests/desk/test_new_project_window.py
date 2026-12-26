"""The start of a project in the real window: an empty stage, four lamps from
the search, their mode, copies, two deleted, saved and opened again.

Set ``DESK_PICTURES=<folder>`` to keep its pictures."""

import json
import os
import shutil
import sys

import pytest

from tests.desk import sandbox
from utils.fixture_library import get_definition

_reason = sandbox.missing("xvfb-run")
pytestmark = [pytest.mark.desk,
              pytest.mark.skipif(_reason is not None, reason=str(_reason))]

PAR = ["Stairville", "Retro Flat Par 18x12W RGBW "]     # with its space


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    folder = tmp_path_factory.mktemp("new_project")
    done = sandbox.run(
        ["xvfb-run", "-a", "-s", "-screen 0 1280x800x24 +extension GLX",
         sys.executable, os.path.join(os.path.dirname(__file__),
                                      "new_project_driver.py"), folder],
        folder / "home", timeout=110, QT_QPA_PLATFORM="xcb",
        LIBGL_ALWAYS_SOFTWARE="1", LD_LIBRARY_PATH=sandbox.TOOL_LIBRARIES)
    if os.environ.get("DESK_PICTURES"):
        for picture in folder.glob("*.png"):
            shutil.copy(picture, os.environ["DESK_PICTURES"])
    path = folder / "new_project.json"
    assert path.exists(), "the app died:\n" + done.stdout[-4000:]
    with open(path) as f:
        return json.load(f)


def _patch(lamps):
    return [lamp[3:5] for lamp in lamps]


def test_nothing_went_wrong(result):
    assert result["errors"] == []


def test_the_stage_has_the_typed_size(result):
    assert result["stage"] == [12.5, 8.0]


def test_the_first_universe_is_artnet_without_an_address(result):
    assert result["universe"]["plugin"] == "ArtNet"
    assert result["universe"]["parameters"]["ip"] == ""


def test_four_lamps_from_the_search_in_the_chosen_mode(result):
    modes = [(mode.name, len(mode.channels))
             for mode in get_definition(*PAR).modes]
    assert len(result["found"]) == 1
    assert "Retro Flat Par" in result["found"][0]
    for step, (name, channels) in (("added", modes[1]), ("mode", modes[2])):
        lamps = result[step]
        assert [lamp[:3] for lamp in lamps] == [PAR + [name]] * 4
        assert _patch(lamps) == [[1, 1 + n * channels] for n in range(4)]


def test_copies_stand_and_are_patched_beside_the_others(result):
    lamps = result["copied"]
    assert lamps[:4] == result["mode"]
    assert len({tuple(lamp[5:]) for lamp in lamps}) == 8
    assert _patch(lamps) == [[1, 1 + n * 8] for n in range(8)]


def test_two_are_deleted_with_the_key(result):
    assert "2" in result["question"]
    copied = result["copied"]
    assert result["left"] == copied[:1] + copied[3:]


def test_saved_and_opened_again(result):
    assert result["saved"] == [True, False]
    assert result["loaded"] == result["left"]
