"""The Stage tab of the real window, worked with the mouse of a virtual
screen: what the offscreen tests cannot see, such as a crash inside Qt.

Set ``DESK_PICTURES=<folder>`` to keep its pictures."""

import json
import os
import shutil
import sys

import pytest

from config.models import Configuration, Fixture, FixtureMode
from tests.desk import sandbox

_reason = sandbox.missing("xvfb-run")
pytestmark = [pytest.mark.desk,
              pytest.mark.skipif(_reason is not None, reason=str(_reason))]


def _lamp(name, x, y):
    return Fixture(universe=1, address=1, manufacturer="M", model="X",
                   name=name, groups=["PARs"], current_mode="Std",
                   available_modes=[FixtureMode(name="Std", channels=4)],
                   type="PAR", x=x, y=y, z=0.5, z_uses_group_default=False)


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    folder = tmp_path_factory.mktemp("stage")
    project = folder / "project.lms"
    Configuration(fixtures=[
        _lamp(f"PAR {n + 1}", n - 3.5, -2.0) for n in range(8)
    ]).save(str(project))
    done = sandbox.run(
        ["xvfb-run", "-a", "-s", "-screen 0 1600x1000x24 +extension GLX",
         sys.executable, os.path.join(os.path.dirname(__file__),
                                      "stage_driver.py"), project, folder],
        folder / "home", timeout=110, QT_QPA_PLATFORM="xcb",
        LIBGL_ALWAYS_SOFTWARE="1", LD_LIBRARY_PATH=sandbox.TOOL_LIBRARIES)
    if os.environ.get("DESK_PICTURES"):
        for picture in folder.glob("*.png"):
            shutil.copy(picture, os.environ["DESK_PICTURES"])
    path = folder / "stage.json"
    assert path.exists(), "the app died:\n" + done.stdout[-4000:]
    with open(path) as f:
        return json.load(f)


def test_nothing_went_wrong(result):
    assert result["errors"] == []


def test_a_changed_truss_can_be_deleted(result):
    """Rotated or shortened first, deleting it crashed the app."""
    assert result["deleted rotated"] and result["deleted shortened"]


def test_a_click_selects_and_changes_nothing(result):
    """Not even below a truss; it hung the lamp there, and mostly the
    neighbour of the one that was clicked."""
    assert result["clicked"] == "PAR 1"
    assert result["click"] == [-3.5, -2.0, 0.5, "", False]


def test_a_truss_is_grabbed_between_lamps_and_does_not_jump(result):
    assert result["truss"] == pytest.approx([0.0, 0.5])
    assert result["below the truss"] == [2.5, -2.0, 0.5, "", False]


def test_a_dragged_lamp_hangs_unless_alt_is_held(result):
    assert result["hung"] == [-2.5, 0.5, 4.0, "Truss 1", True]
    assert result["passed with Alt"] == [-0.5, 0.5, 0.5, "", False]
    assert result["carried"][1] == 1.5 and result["not carried"][1] == 0.5


def test_the_panel_shows_where_the_lamp_went(result):
    assert result["panel"] == ["-2.50", "0.50", "4.00", "Truss 1 · 4 m", 4.0]


def test_the_3d_preview_is_no_strip_at_the_first_start(result):
    preview, inspector = result["3D preview"]
    assert preview >= 220
    assert preview / (preview + inspector) == pytest.approx(0.4, abs=0.02)


def test_the_menu_is_for_the_thing_under_the_mouse(result):
    assert result["truss turned"] == 45


def test_a_truss_takes_its_lamps_along(result):
    """Turned and shortened from its menu."""
    assert result["turned along"] == [-1.77, 3.27, 4.0, "Truss 1", True, 45.0]
    assert result["at the new end"] == [-1.06, 2.56, 4.0, "Truss 1", True]
    assert result["said"] == "1 fixture(s) moved to the end of the truss."


def test_a_truss_with_lamps_asks_before_it_goes(result):
    assert "carries 1 fixture(s)" in result["question"]
    assert result["deleted after No"] is False
    assert result["deleted after Yes"] is True
    assert result["after the truss"] == [-1.06, 2.56, 4.0, "Truss 1", False]


def test_the_keys_undo_and_redo_the_last_step(result):
    said, rotation, lamp = result["ctrl+z"]
    assert (said, rotation) == ("Undone: Turn Truss 1", 0)
    assert lamp == [-2.5, 1.5, 4.0, "Truss 1", True]
    said, rotation, lamp = result["ctrl+y"]
    assert (said, rotation) == ("Redone: Turn Truss 1", 45)
    assert lamp == result["turned along"][:5]


def test_everything_can_be_taken_back(result):
    """Down to the project as it was opened, and forward again."""
    lamps, elements, dirty = result["all taken back"]
    assert lamps == [[n - 3.5, -2.0, 0.5, "", False] for n in range(8)]
    assert (elements, dirty) == (0, False)
    assert result["all done again"] == result["after the truss"]


def test_a_dialog_during_a_drag_ends_it(result):
    """The release went to the dialog, and undo was dead after it."""
    assert result["saved"]
    assert result["after the dialog"] == [False, "Undo Move PAR 6", -3.0]


def test_the_key_waits_for_a_menu_and_passes_a_field(result):
    assert result["menu"] and result["key in the menu"] == 1
    assert result["key after the menu"] == [0, -2.0]
    assert result["arrow"] > 0
    assert result["key in the field"] == 0


def test_a_group_is_dragged_to_a_truss(result):
    """Four lamps in a frame; three get below the truss. Esc first."""
    assert result["framed"] == ["PAR 5", "PAR 6", "PAR 7", "PAR 8"]
    assert result["said during it"] == "3 hang on Truss 2 at 4 m"
    assert result["after esc"]
    assert result["many"] == [
        [0.5, 2.0, 4.0, "Truss 2", True], [1.5, 2.0, 4.0, "Truss 2", True],
        [2.5, 2.0, 4.0, "Truss 2", True], [3.5, 2.0, 0.5, "", False]]
    assert result["the step"] == ["Undo Move 4 fixtures", ""]


def test_eight_pars_evenly_on_a_ten_metre_truss(result):
    """Finding 16: it took about 14 actions and mental arithmetic. A
    right click and the choice in the menu are two."""
    length, lamps = result["eight"]
    assert length == 10.0
    assert lamps == [
        [pytest.approx(-4.375 + 1.25 * n, abs=0.006), 0.0, 4.0, "Truss 1",
         True] for n in range(8)]
    assert result["actions"] == 7
    assert result["steps"] == 3


def test_the_keys_of_the_plan(result):
    """The arrows go along the truss, not off it."""
    assert result["along"] == [pytest.approx(1.125, abs=0.006), 0.0]
    assert result["fine"] == pytest.approx(1.115, abs=0.006)
    assert result["ctrl+a"] == 8


def test_copies_at_a_distance(result):
    """The second one is just beyond the end of the truss, at 5 m, and is
    not pulled back to it."""
    assert result["copies"] == [
        ["PAR 7 (Copy)", pytest.approx(4.125, abs=0.006), True],
        ["PAR 7 (Copy 2)", pytest.approx(5.125, abs=0.006), False]]
    assert result["copies selected"] == 2


def test_in_a_field_the_keys_are_those_of_the_field(result):
    assert result["typed"] == [1.0, 1.0]


def test_a_number_typed_after_a_click_on_the_mark(result):
    """"-" says that they differ. It was taken for a minus."""
    text, places = result["X after esc"]
    assert text == "-" and places == pytest.approx([4.125, 5.125], abs=0.006)
    assert result["X after enter"] == ["2.00", [2.0, 2.0]]


def test_lamps_on_a_ring(result):
    """On its metal, not in its middle; spread around it; the arrow goes
    around to the side."""
    assert result["ring"] == [
        [-2.5, 2.35, 4.0, "Truss 1", True], [-2.5, 1.0, 0.5, "", False]]
    assert [lamp[4] for lamp in result["ring spread"]] == [True, True]
    for x, y, *_ in result["ring spread"]:
        assert ((x + 2.5) ** 2 + (y - 1.0) ** 2) ** 0.5 == pytest.approx(
            1.35, abs=0.02)
    assert result["around the ring"][:2] == [-1.15, 1.0]


def test_lamps_on_a_tower(result):
    """Each keeps its height, until the tower is lower than that."""
    assert result["tower"] == [
        [3.0, 1.0, 0.5, "Truss 2", True], [3.25, 1.0, 3.0, "Truss 2", True]]
    width, height, low, high, said = result["lower tower"]
    assert (width, height) == (0.5, 2.0)
    assert (low[2], high[2]) == (0.5, 2.0) and low[4] and high[4]
    assert said == "1 fixture(s) on Truss 2 moved down to its top."


def test_the_drop_down_of_the_layers(result):
    """A click on its button closes it and does not open it again."""
    assert result["layers"] == [
        ["open", True], ["eye", True, False], ["button", False],
        ["row", False, "Sky"], ["keys", False, None], ["arrow", True],
        ["esc", False, None]]


def test_stacked_lamps_are_reached_by_clicking_again(result):
    """From the highest down, around to the top, and the drag takes the one
    that was reached."""
    one, two, three = result["names"]
    down = [[[two], f"{two} · 3 m · 1 of 3 here"],
            [[three], f"{three} · 2 m · 2 of 3 here"],
            [[one], f"{one} · 1 m · 3 of 3 here"]]
    assert result["stacked"] == down + down[:2]
    assert result["pulled out"] == [
        [0.0, 0.5, 1.0], [0.0, 0.5, 3.0], [2.0, 0.5, 2.0]]


def test_a_truss_as_a_whole(result):
    """Numbered, turned in the panel, copied with its lamps, deleted: the
    keys reach the plan and the fields of the real window."""
    assert result["numbers"] == [1, 2]
    assert result["element page"] == [
        "Truss 1", "1 \u00b7 PAR 4", "2 \u00b7 PAR 5"]
    assert result["turned"] == [
        90.0, [0.0, 2.0, 4.0, "Truss 1", True],
        [0.0, 0.0, 4.0, "Truss 1", True]]
    assert result["copy"] == ["Truss 2", 90.0, 2, [
        ["PAR 4 (Copy)", 1, True, 0.0, 1.0],
        ["PAR 5 (Copy)", 2, True, 0.0, -1.0]]]
    assert result["deleted"] == [
        "Truss 2 carries 2 fixture(s).", ["Truss 1"], [False, False]]
