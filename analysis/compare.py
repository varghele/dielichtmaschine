"""Two versions of a song side by side: what was added, removed and changed
on the timeline, and which numbers of the light moved with it."""

from collections import Counter
from dataclasses import fields
from typing import List

from authoring.handles import blocks_of, envelopes_of, lanes_of
from authoring.outline import _TEXTS, _envelope_line, _range, find_song
from authoring.song_time import SongClock

#: Smaller steps than these are not worth a line.
_MOVED = {"brightness": 0.03, "peak": 0.05, "lit": 0.05,
          "changes_per_bar": 0.5, "on_beat": 0.1, "head_deg_per_s": 30}
#: Where a block came from; does not change the light.
_ORIGIN = {"modified", "riff_source", "riff_version", "provenance"}


def compare_blocks(old_config, new_config, song_name: str) -> List[str]:
    """A line for each difference, in the words of the outline; empty when
    there is none. Handles after "-" belong to the old version, all others
    to the new one."""
    old, new = (find_song(c, song_name) for c in (old_config, new_config))
    clocks = SongClock(old), SongClock(new)
    lines = _parts(*clocks)
    if old.palette != new.palette:
        lines.append("~ palette changed")
    audio = [s.timeline_data.audio_file_path if s.timeline_data else None
             for s in (old, new)]
    if audio[0] != audio[1]:
        lines.append("~ audio file changed")
    old_lanes, new_lanes = list(lanes_of(old)), list(lanes_of(new))
    pairs = _lane_pairs(old_lanes, new_lanes)
    kept = {number for number, _other in pairs}
    for number, (handle, lane) in enumerate(old_lanes):
        if number not in kept:
            lines.append(f"- {handle} '{lane.name}' with "
                         f"{len(lane.light_blocks)} blocks")
    partner = {other: number for number, other in pairs}
    for number, (handle, lane) in enumerate(new_lanes):
        if number in partner:
            lines += _lane(old_lanes[partner[number]], (handle, lane),
                           clocks)
        else:
            lines.append(f"+ {handle} '{lane.name}' -> "
                         f"{', '.join(lane.fixture_targets) or 'no target'}")
            lines += [f"  + {_envelope_line(h, e, clocks[1])}"
                      for h, e in envelopes_of(handle, lane)]
    # The lower lane wins on shared channels.
    order = [partner[n] for n in range(len(new_lanes)) if n in partner]
    if order != sorted(order):
        lines.append("~ the order of the lanes changed")
    return lines


def _parts(old, new) -> List[str]:
    def texts(clock):
        return {label: f"{part.num_bars} bars {part.signature}, "
                       f"{part.bpm:g} BPM {part.transition}"
                for label, part in clock.parts.items()}
    before, after = texts(old), texts(new)
    lines = [f"- part {label}: {text}" for label, text in before.items()
             if label not in after]
    for label, text in after.items():
        if label not in before:
            lines.append(f"+ part {label}: {text}")
        elif before[label] != text:
            lines.append(f"~ part {label}: {before[label]} -> {text}")
    if [p for p in before if p in after] != [p for p in after if p in before]:
        lines.append("~ the order of the parts changed")
    return lines


def _lane_pairs(old, new) -> List[tuple]:
    """By the id of the lane, then by name for a lane made anew."""
    pairs, left = [], set(range(len(new)))
    open_ones = list(range(len(old)))
    for same in (lambda a, b: a.lane_id == b.lane_id,
                 lambda a, b: a.name == b.name):
        for number in list(open_ones):
            match = next((other for other in sorted(left)
                          if same(old[number][1], new[other][1])), None)
            if match is not None:
                pairs.append((number, match))
                left.remove(match)
                open_ones.remove(number)
    return pairs


def _lane(old, new, clocks) -> List[str]:
    (old_handle, before), (handle, after) = old, new
    lines = []
    if before.name != after.name:
        lines.append(f"  ~ name '{before.name}' -> '{after.name}'")
    if before.fixture_targets != after.fixture_targets:
        lines.append(f"  ~ targets {', '.join(before.fixture_targets)} -> "
                     f"{', '.join(after.fixture_targets)}")
    for flag in ("muted", "solo"):
        if getattr(before, flag) != getattr(after, flag):
            lines.append(f"  ~ {flag} "
                         f"{'on' if getattr(after, flag) else 'off'}")
    lines += _envelopes(list(envelopes_of(old_handle, before)),
                        list(envelopes_of(handle, after)), clocks)
    return [f"{handle} '{after.name}':"] + lines if lines else []


def _envelopes(old, new, clocks) -> List[str]:
    new = list(new)
    gone = []
    for entry in old:           # what is the same first
        match = next((other for other in new
                      if not _differences(entry[1], other[1])), None)
        if match:
            new.remove(match)
        else:
            gone.append(entry)
    lines = []
    changed = {}
    for entry in list(gone):    # then what lies in the same place
        match = max(new, key=lambda o: _overlap(entry[1], o[1]),
                    default=None)
        if match and _overlap(entry[1], match[1]) > 0.5:
            new.remove(match)
            gone.remove(entry)
            changed[match[0]] = (entry, match)
    lines += [f"  - {_envelope_line(h, e, clocks[0])}" for h, e in gone]
    lines += [f"  + {_envelope_line(h, e, clocks[1])}" for h, e in new]
    for (_old_handle, before), (handle, after) in changed.values():
        lines += _changed(before, handle, after, clocks)
    return lines


def _overlap(one, two) -> float:
    """1 for the same span, 0 for none in common."""
    common = min(one.end_time, two.end_time) \
        - max(one.start_time, two.start_time)
    whole = max(one.end_time, two.end_time) \
        - min(one.start_time, two.start_time)
    return common / whole if whole > 0 else float(common == 0)


def _differences(one, two) -> List[str]:
    """The names of the fields that differ and matter."""
    return [f.name for f in fields(one)
            if f.name not in _ORIGIN
            and getattr(one, f.name) != getattr(two, f.name)]


def _changed(before, handle, after, clocks) -> List[str]:
    where = _range(after, clocks[1])
    lines = []
    if _range(before, clocks[0]) != where:
        lines.append(f"  ~ {handle} {_range(before, clocks[0])} -> {where}")
    if before.name != after.name:
        lines.append(f"  ~ {handle} name '{before.name or ''}' -> "
                     f"'{after.name or ''}'")
    old = {h.rsplit(".", 1)[-1]: (kind, block)
           for h, kind, block in blocks_of("", before)}
    new = {h.rsplit(".", 1)[-1]: (kind, block)
           for h, kind, block in blocks_of("", after)}
    # Equal ones first: one taken out shifts the numbers of the others.
    gone, came = _without_twins(old, new), _without_twins(new, old)
    for short, (kind, block) in gone.items():
        if short not in came:
            lines.append(f"  - {handle} {where}: {_TEXTS[kind](block)} "
                         f"@{_range(block, clocks[0])}")
    for short, (kind, block) in came.items():
        if short in gone:
            lines.append(f"  ~ {handle}.{short} {where}: "
                         + _step(kind, gone[short][1], block, clocks))
        else:
            lines.append(f"  + {handle}.{short} {where}: "
                         f"{_TEXTS[kind](block)} "
                         f"@{_range(block, clocks[1])}")
    return lines or [f"  ~ {handle} {where}: " + ", ".join(
        _differences(before, after))]


def _without_twins(some, others) -> dict:
    """The blocks of ``some`` with no equal one in ``others``."""
    left = list(others.values())
    found = {}
    for short, entry in some.items():
        if entry in left:
            left.remove(entry)
        else:
            found[short] = entry
    return found


def _step(kind, old, new, clocks) -> str:
    texts = [f"{_TEXTS[kind](block)}" for block in (old, new)]
    spans = [_range(block, clock) for block, clock in zip((old, new), clocks)]
    said = []
    if texts[0] != texts[1]:
        said.append(f"{texts[0]} -> {texts[1]}")
    if spans[0] != spans[1]:
        said.append(f"@{spans[0]} -> @{spans[1]}")
    # Nothing of it shows in the short text.
    return "; ".join(said) or ", ".join(
        f"{name} {getattr(old, name)!s:.40} -> {getattr(new, name)!s:.40}"
        for name in _differences(old, new))


# -- the light -----------------------------------------------------------

def compare_light(old: dict, new: dict) -> dict:
    """What moved between two results of analysis.measures.analyze:
    ``moved`` a row for each number, ``found`` and ``solved`` the findings
    that came and went."""
    moved = []
    before = {part["part"]: part for part in old["parts"]}
    for part in new["parts"]:
        last = before.get(part["part"])
        if last is None:
            continue
        for group, one, two in [("", last["rig"], part["rig"])] + [
                (name, last["groups"].get(name, {}),
                 part["groups"].get(name, {}))
                for name in {**last["groups"], **part["groups"]}]:
            for name, step in _MOVED.items():
                a, b = one.get(name), two.get(name)
                if a is None and b is None:
                    continue
                if a is None or b is None or abs(b - a) >= step - 1e-9:
                    moved.append({"part": part["part"], "group": group,
                                  "measure": name, "old": a, "new": b})
            a, b = (list(dict.fromkeys(
                c["name"] for c in numbers.get("colours", ())))
                for numbers in (one, two))
            if set(a) != set(b):
                moved.append({"part": part["part"], "group": group,
                              "measure": "colours", "old": a, "new": b})
    known, now = ([f"{f['code']}: {f['text']}" for f in report["findings"]]
                  for report in (old, new))
    return {
        "moved": moved,
        "found": list((Counter(now) - Counter(known)).elements()),
        "solved": list((Counter(known) - Counter(now)).elements()),
        "parts_only_old": [p for p in before if p not in
                           {q["part"] for q in new["parts"]}],
        "parts_only_new": [p["part"] for p in new["parts"]
                           if p["part"] not in before]}


def light_text(difference: dict) -> str:
    def value(v):
        if isinstance(v, list):
            return "+".join(v) or "none"
        return "none" if v is None else f"{v:g}"
    rows = {}
    for row in difference["moved"]:
        rows.setdefault((row["part"], row["group"]), []).append(
            f"{row['measure'].replace('_', ' ')} {value(row['old'])} -> "
            f"{value(row['new'])}")
    out = [f"{part}{f', {group}' if group else ''}: {', '.join(steps)}"
           for (part, group), steps in rows.items()]
    out += [f"new: {text}" for text in difference["found"]]
    out += [f"gone: {text}" for text in difference["solved"]]
    return "\n".join(out) or "The light is the same"
