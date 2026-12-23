"""The prototype that exports the effects without the show
(utils/to_xml/effects_only.py)."""

import os
import xml.etree.ElementTree as ET

from config.models import (
    ColourBlock, Configuration, DimmerBlock, LightBlock, LightLane, Setlist,
    ShowPart, Song, TimelineData)
from utils.create_workspace import create_qlc_workspace

NS = "{http://www.qlcplus.org/Workspace}"
SHOWS = os.path.join(os.path.dirname(__file__), "..", "..", "demos", "shows")


def _block(start, effect="chase", red=255):
    return LightBlock(start, start + 8, "bars.static", dimmer_blocks=[
        DimmerBlock(start, start + 8, effect_type=effect)], colour_blocks=[
        ColourBlock(start, start + 8, red=red)])


def test_equal_blocks_become_one_looped_sequence_and_parts_start_them(
        tmp_path):
    config = Configuration.load(os.path.join(SHOWS, "club_band.lms"))
    song = Song("Song", parts=[
        ShowPart(name, "#F0562E", "4/4", 120.0, 4, "instant")
        for name in ("Verse", "Chorus", "Verse")],
        timeline_data=TimelineData(lanes=[LightLane(
            "Lane", ["Front PARs"], light_blocks=[
                _block(0), _block(8, red=10), _block(16)])]))
    config.songs, config.setlist = {"Song": song}, Setlist()
    path = str(tmp_path / "a.qxw")
    create_qlc_workspace(config, {"generate_vc": False, "compact": True,
                                  "effects_only": True}, path)
    functions = list(ET.parse(path).getroot().iter(NS + "Function"))
    of = {kind: [f for f in functions if f.get("Type") == kind]
          for kind in ("Show", "Sequence", "Collection")}
    assert not of["Show"]
    assert len(of["Sequence"]) == 2
    for sequence in of["Sequence"]:
        assert sequence.find(NS + "RunOrder").text == "Loop"
        # One round of the chase, a bar, not the four of the block.
        assert sum(int(s.get("Hold")) for s in
                   sequence.iter(NS + "Step")) == 2000
    first, second = (s.get("ID") for s in of["Sequence"])
    assert {c.get("Name"): [s.text for s in c] for c in of["Collection"]} == {
        "Song - 01 Verse": [first], "Song - 02 Chorus": [second],
        "Song - 03 Verse": [first]}
    ids = [f.get("ID") for f in functions]
    assert len(ids) == len(set(ids))
    # The project itself keeps its show.
    assert len(song.timeline_data.lanes[0].light_blocks) == 3
