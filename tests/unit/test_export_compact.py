"""The compact export is the same show (utils/to_xml/compact.py). Reads both
files the way QLC+ does: a step starts from the values of its bound Scene."""

import os
import xml.etree.ElementTree as ET

import pytest

from config.models import Configuration
from demos.generate_large_rig import build_large_show
from utils.create_workspace import create_qlc_workspace
from utils.to_xml.setup_to_xml import create_universe_elements

NS = "{http://www.qlcplus.org/Workspace}"
SHOWS = os.path.join(os.path.dirname(__file__), "..", "..", "demos", "shows")


def _pairs(lamp, text):
    numbers = (text or "").split(",")
    return {(lamp, int(c)): int(v)
            for c, v in zip(numbers[::2], numbers[1::2])}


def _played(path):
    """[(track, start, duration, loops, [(fade, hold, values not 0)])] and
    how many Sequences there are."""
    functions = {f.get("ID"): f for f in ET.parse(path).getroot().iter(
        NS + "Function")}
    blocks = []
    for show in functions.values():
        for track in show.iter(NS + "Track"):
            for use in track.iter(NS + "ShowFunction"):
                sequence = functions[use.get("ID")]
                assert sequence.get("BoundScene") == track.get("SceneID")
                scene = {}
                for lamp in functions[track.get("SceneID")].iter(
                        NS + "FixtureVal"):
                    scene.update(_pairs(lamp.get("ID"), lamp.text))
                steps = []
                for step in sequence.iter(NS + "Step"):
                    values, parts = dict(scene), (step.text or "").split(":")
                    for lamp, text in zip(parts[::2], parts[1::2]):
                        values.update(_pairs(lamp, text))
                    steps.append((
                        int(step.get("FadeIn", 0)), int(step.get("Hold")),
                        {k: v for k, v in values.items() if v}))
                blocks.append((track.get("ID"), int(use.get("StartTime")),
                               use.get("Duration"),
                               sequence.find(NS + "RunOrder").text, steps))
    count = sum(f.get("Type") == "Sequence" for f in functions.values())
    return blocks, count


@pytest.mark.parametrize("name", ["club_band", "dj_edm", "large"])
def test_every_block_plays_the_same_values(tmp_path, name):
    config = (build_large_show(1, bars=16) if name == "large" else
              Configuration.load(os.path.join(SHOWS, name + ".lms")))
    files = []
    for compact in (False, True):
        files.append(str(tmp_path / f"{compact}.qxw"))
        create_qlc_workspace(config, {"generate_vc": False,
                                      "compact": compact}, files[-1])
    (before, many), (after, fewer) = map(_played, files)
    assert after == before
    assert os.path.getsize(files[1]) < os.path.getsize(files[0])
    if name != "large":
        assert fewer < many


def test_a_block_is_not_used_again_while_it_may_still_run(tmp_path):
    config = Configuration.load(os.path.join(SHOWS, "dj_edm.lms"))
    path = str(tmp_path / "a.qxw")
    create_qlc_workspace(config, {"generate_vc": False, "compact": True}, path)
    root = ET.parse(path).getroot()
    functions = {f.get("ID"): f for f in root.iter(NS + "Function")}
    for track in root.iter(NS + "Track"):
        ends = {}
        for use in sorted(track.iter(NS + "ShowFunction"),
                          key=lambda u: int(u.get("StartTime"))):
            start = int(use.get("StartTime"))
            assert ends.get(use.get("ID"), -1000) + 200 <= start
            ends[use.get("ID")] = start + (int(use.get("Duration", 0)) or sum(
                int(s.get("FadeIn", 0)) + int(s.get("Hold"))
                for s in functions[use.get("ID")].iter(NS + "Step")))


def test_universes_are_written_in_the_order_of_their_numbers(tmp_path):
    """A project file keeps them as text: 1, 10, 11, 2. QLC+ then loses the
    outputs of 2 to 9, and QLC+ 5 the whole show."""
    path = str(tmp_path / "large.lms")
    build_large_show(12, bars=1).save(path)
    config = Configuration.load(path)
    assert list(config.universes)[1] == 10
    ids = [int(u.get("ID")) for u in create_universe_elements(
        ET.Element("InputOutputMap"), config)]
    assert ids == list(range(12))
