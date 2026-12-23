"""Prototype: a workspace with the effects of the songs but no show (option
``effects_only``, off by default; docs/trials/f.md).

Every different block becomes one Sequence that repeats until it is stopped,
one period of it where the effect has one, and every song part becomes a
Collection that starts what plays at its beginning. Nothing of the timeline
is left: no start times, no fades between blocks, no tempo changes.

The blocks are laid out one after another in a stand-in song and go through
the ordinary export, so they get the same values as in a show.
"""
from __future__ import annotations

import copy
import dataclasses
import math
import xml.etree.ElementTree as ET
from collections import defaultdict
from typing import Dict, List, Tuple

from config.models import (
    Configuration, ShowPart, Song, TimelineData, audible_lanes)

SUBLANES = ("dimmer_blocks", "colour_blocks", "movement_blocks",
            "special_blocks")


def _parts_of(block):
    return [part for name in SUBLANES for part in getattr(block, name)]


def _look(block, start: float) -> tuple:
    """What two blocks have in common when they are the same effect."""
    out = []
    for name in SUBLANES:
        for part in getattr(block, name):
            values = dataclasses.asdict(part)
            values["start_time"] = round(values["start_time"] - start, 4)
            values["end_time"] = round(values["end_time"] - start, 4)
            for key in ("ramp_in", "ramp_out", "crossfade"):
                values.pop(key, None)
            out.append((name, repr(sorted(values.items(), key=str))))
    return tuple(out)


def _title(block) -> str:
    dimmers = [f"{b.effect_type} {b.effect_speed}x"
               for b in block.dimmer_blocks[:1]]
    colours = ["#{:02X}{:02X}{:02X}".format(
        *(min(255, int(v)) for v in (b.red, b.green, b.blue)))
        for b in block.colour_blocks[:1]]
    moves = [b.effect_type for b in block.movement_blocks[:1]]
    return block.name or " ".join(dimmers + colours + moves) or "special"


def stand_in(song: Song) -> Tuple[Song, Dict[int, Tuple[str, List[str]]]]:
    """The song with every different block once, one after another, and
    {start in ms: (title, song parts it opens)}."""
    from timeline.song_structure import SongStructure
    structure = SongStructure()
    structure.load_from_show_parts(song.parts)
    at, parts, lanes = 0.0, [], []
    found: Dict[int, Tuple[str, List[str]]] = {}
    for lane in audible_lanes(song.timeline_data.lanes):
        seen: Dict[tuple, int] = {}
        blocks = []
        for block in lane.light_blocks:
            own = _parts_of(block)
            if not own:
                continue
            start = min(p.start_time for p in own)
            part = structure.get_part_at_time(start)
            bpm = part.bpm if part else 120.0
            key = (bpm, _look(block, start))
            if key not in seen:
                block = copy.deepcopy(block)
                length = max(p.end_time for p in own) - start
                for piece in [block] + _parts_of(block):
                    piece.start_time += at - start
                    piece.end_time += at - start
                for piece in _parts_of(block):
                    piece.ramp_in = piece.ramp_out = 0.0
                    piece.crossfade = False
                seen[key] = int(min(p.start_time
                                    for p in _parts_of(block)) * 1000)
                found[seen[key]] = (f"{lane.name} - {_title(block)}", [])
                blocks.append(block)
                bars = math.ceil(length * bpm / 240.0) + 1
                parts.append(ShowPart(f"{len(parts)}", "#000000", "4/4", bpm,
                                      bars, "instant"))
                at += bars * 240.0 / bpm
            end = max(p.end_time for p in own)
            for number, piece in enumerate(song.parts):
                if start <= piece.start_time + 1e-6 < end:
                    opens = found[seen[key]][1]
                    name = f"{number + 1:02d} {piece.name}"
                    if name not in opens:
                        opens.append(name)
        if blocks:
            lanes.append(dataclasses.replace(lane, light_blocks=blocks))
    out = copy.copy(song)
    out.parts, out.timeline_data = parts, TimelineData(lanes=lanes)
    return out, found


def create_effects(engine: ET.Element, config: Configuration, fixture_id_map,
                   definitions, overrides: dict):
    """Like ``create_shows``: (next free function id, what to do at the end).
    Call the second one when the shows are no longer needed."""
    from utils.to_xml.shows_to_xml import create_shows
    config = copy.copy(config)
    found = {}
    songs = {}
    for name, song in config.songs.items():
        if song.timeline_data and song.timeline_data.lanes:
            songs[name], found[name] = stand_in(song)
    config.songs = songs
    next_id = create_shows(engine, config, fixture_id_map, definitions,
                           export_overrides={**overrides, "loop_above": 0})

    def finish() -> None:
        _without_shows(engine, found, next_id)
    # The Collections need a number each.
    count = sum(len(song.parts) for song in config.songs.values())
    return next_id + count, finish


def _without_shows(engine: ET.Element, found: dict, next_id: int) -> None:
    functions = {f.get("ID"): f for f in engine.findall("Function")}
    for show in engine.findall("Function[@Type='Show']"):
        song = show.get("Name")
        opens = defaultdict(list)
        for track in show.findall("Track"):
            for use in track.findall("ShowFunction"):
                sequence = functions[use.get("ID")]
                title, parts = found[song][int(use.get("StartTime"))]
                sequence.set("Name", f"{song} - {title} - "
                                     f"{track.get('Name')}")
                sequence.set("Path", f"{song}/Effects")
                sequence.find("RunOrder").text = "Loop"
                for part in parts:
                    opens[part].append(use.get("ID"))
        for part in sorted(opens):
            collection = ET.SubElement(
                engine, "Function", ID=str(next_id), Type="Collection",
                Name=f"{song} - {part}", Path=f"{song}/Parts")
            next_id += 1
            for number, sequence in enumerate(opens[part]):
                ET.SubElement(collection, "Step",
                              Number=str(number)).text = sequence
        engine.remove(show)
