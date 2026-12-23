"""The same show in a smaller workspace (option ``compact``, off by default;
docs/trials/f.md).

A step of a QLC+ Sequence starts from the values of its bound Scene and
replaces those it names (engine/src/sequence.cpp, chaserstep.cpp), so what
stays the same all through a track belongs into the Scene, once:

- a value that a track never changes goes into its Scene,
- a channel that no step writes is not in the Scene: QLC+ keeps every
  channel of the Scene in memory for every step,
- the values of a step are in ascending order. In any other order QLC+
  adds them a second time instead of replacing the ones from the Scene,
- equal blocks of a track share one Sequence,
- the steps of the master chasers leave out the lamps that are dark.

Only channels that are never 0 may go into the Scene: QLC+ leaves zeros out
when it saves a Sequence, and they would come back as the Scene's value.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from typing import Dict, List, Optional, Set, Tuple

from utils.effects_utils import get_channels_by_property

Values = Dict[Tuple[int, int], str]

#: A Sequence may play again this long after it ended. QLC+ starts blocks
#: before it stops others: without a pause the new start would be ignored.
PAUSE_MS = 200


def _read(text: Optional[str]) -> Values:
    """Of a channel named twice the last value counts, as in QLC+."""
    out: Values = {}
    tokens = text.split(":") if text else []
    for i in range(0, len(tokens) - 1, 2):
        lamp, pairs = int(tokens[i]), tokens[i + 1].split(",")
        for j in range(0, len(pairs) - 1, 2):
            out[lamp, int(pairs[j])] = pairs[j + 1]
    return out


def _by_lamp(values: Values) -> Dict[int, str]:
    lamps: Dict[int, List[str]] = defaultdict(list)
    for (lamp, channel), value in sorted(values.items()):
        lamps[lamp].append(f"{channel},{value}")
    return {lamp: ",".join(pairs) for lamp, pairs in lamps.items()}


def _never_zero(steps: List[Values]) -> Values:
    """The most frequent value of each channel that every step has."""
    seen: Dict[Tuple[int, int], Counter] = defaultdict(Counter)
    for step in steps:
        for key, value in step.items():
            seen[key][value] += 1
    return {key: counts.most_common(1)[0][0] for key, counts in seen.items()
            if sum(counts.values()) == len(steps)}


def _length_ms(show_function: ET.Element, sequence: ET.Element) -> int:
    return int(show_function.get("Duration", 0)) or sum(
        int(step.get("FadeIn", 0)) + int(step.get("Hold", 0))
        for step in sequence.iter("Step"))


def _compact_track(track: ET.Element, functions: Dict[str, ET.Element],
                   written: Set[Tuple[int, int]]) -> List[ET.Element]:
    """Rewrites one track; returns the Sequences nothing uses any more."""
    scene = functions[track.get("SceneID")]
    uses = sorted(track.findall("ShowFunction"),
                  key=lambda f: int(f.get("StartTime")))
    sequences = [functions[use.get("ID")] for use in uses]
    steps = {id(step): _read(step.text)
             for sequence in sequences for step in sequence.iter("Step")}
    usual = _never_zero(list(steps.values()))

    lamps = _by_lamp({**{key: "0" for key in written}, **usual})
    for lamp in scene.findall("FixtureVal"):
        lamp.text = lamps.get(int(lamp.get("ID")), "")

    unused = []
    kept: Dict[tuple, List[List]] = defaultdict(list)   # [Sequence, end]
    for use, sequence in zip(uses, sequences):
        for step in sequence.iter("Step"):
            values = {key: value for key, value in steps[id(step)].items()
                      if usual.get(key) != value}
            step.text = ":".join(f"{lamp}:{pairs}" for lamp, pairs
                                 in _by_lamp(values).items())
            step.set("Values", str(len(values)))
        start = int(use.get("StartTime"))
        end = start + _length_ms(use, sequence)
        same = kept[tuple(
            (part.tag, part.text, *part.attrib.items()) for part in sequence)]
        free = next((entry for entry in same
                     if entry[1] + PAUSE_MS <= start), None)
        if free is None:
            same.append([sequence, end])
        else:
            use.set("ID", free[0].get("ID"))
            free[1] = end
            unused.append(sequence)
    return unused


def _leave_out_dark(engine: ET.Element, functions, fixtures,
                    definitions) -> None:
    """A chaser step that only dims: without the lamps that are at 0."""
    dimmers = {}
    for lamp, fixture in fixtures.items():
        definition = definitions.get(
            f"{fixture.manufacturer}_{fixture.model}")
        found = get_channels_by_property(
            definition, fixture.current_mode,
            ["IntensityMasterDimmer", "IntensityDimmer"]) if definition else {}
        dimmers[lamp] = {c["channel"] for channels in found.values()
                         for c in channels}
    for chaser in engine.findall("Function[@Type='Chaser']"):
        for step in chaser.iter("Step"):
            scene = functions.get(step.text)
            if scene is None or scene.get("Hidden") != "True":
                continue
            for lamp in scene.findall("FixtureVal"):
                own = dimmers.get(int(lamp.get("ID")))
                pairs = (lamp.text or "").split(",")
                values = dict(zip(map(int, pairs[::2]), pairs[1::2])
                              if len(pairs) > 1 else ())
                if own and own <= set(values) and all(
                        values[c] == "0" for c in own):
                    scene.remove(lamp)


def compact(engine: ET.Element, written: Dict[str, Set[Tuple[int, int]]],
            fixtures: Dict[int, object], definitions: dict) -> None:
    """``written``: the channels the steps of each track write, zeros too, by
    the id of its Scene. ``fixtures``: by their number in the file."""
    functions = {f.get("ID"): f for f in engine.findall("Function")}
    unused = set()
    for show in engine.findall("Function[@Type='Show']"):
        for track in show.findall("Track"):
            unused.update(map(id, _compact_track(
                track, functions, written.get(track.get("SceneID"), set()))))
    if unused:
        engine[:] = [e for e in engine if id(e) not in unused]
    for sequence in engine.findall("Function[@Type='Sequence']"):
        for step in sequence.iter("Step"):
            for name in ("FadeIn", "FadeOut"):
                if step.get(name) == "0":       # what QLC+ takes without it
                    del step.attrib[name]
    _leave_out_dark(engine, functions, fixtures, definitions)
