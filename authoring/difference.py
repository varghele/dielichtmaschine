"""What differs between two states of a song or a project, in words.

Both are projects as they were loaded, so this says what is in the files
and not what somebody meant to do."""

import json
from collections import defaultdict
from dataclasses import fields, is_dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from authoring.check import Problem
from authoring.handles import SUBLANES, envelopes_of, lanes_of
from authoring.outline import (BLOCK_TEXTS, envelope_line, plain_value,
                               time_range)
from authoring.song_time import SongClock

#: A project file keeps the times inside of an effect block as a share of
#: its length with six decimals: less than this is no difference.
TIME_S = 1e-3
#: Lines before the rest is only counted.
SHOWN = 60
#: More blocks of a lane than this with the same difference get one line.
_ALIKE = 3

_TIMES = ("start_time", "end_time", "ramp_in", "ramp_out")


def same(a, b, tolerance: float = 1e-6) -> bool:
    """Equal, numbers within the tolerance."""
    if is_dataclass(a) and is_dataclass(b):
        return type(a) is type(b) and all(
            same(getattr(a, f.name), getattr(b, f.name),
                 TIME_S if f.name in _TIMES else tolerance)
            for f in fields(a) if f.name != "modified")
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(
            same(x, y, tolerance) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(
            same(a[key], b[key], tolerance) for key in a)
    if isinstance(a, float) or isinstance(b, float):
        try:
            return abs(a - b) <= tolerance
        except TypeError:
            return False
    return a == b


def compare_projects(before, after, shown: int = SHOWN) -> List[str]:
    """Songs first, then the names of other things that differ."""
    lines = [f"added song '{name}'" for name in after.songs
             if name not in before.songs]
    lines += [f"removed song '{name}'" for name in before.songs
              if name not in after.songs]
    for name in after.songs:
        if name in before.songs:
            lines += [f"'{name}': {line}" for line in compare_songs(
                before.songs[name], after.songs[name], shown=None)]
    other = [f.name.replace("_", " ") for f in fields(after)
             if f.name != "songs"
             and not same(getattr(before, f.name), getattr(after, f.name))]
    if other:
        lines.append("outside of the songs: " + ", ".join(other))
    return _limited(lines, shown)


def compare_songs(before, after, shown=SHOWN,
                  old_of: Optional[Dict[str, str]] = None) -> List[str]:
    """One line per difference, none for equal songs. What was removed has
    the handle it had before, everything else the one it has now.
    ``shown`` None: all of them, also those that say the same of many
    blocks. ``old_of``: new handle -> old one, when it is known which block
    was which; else that is guessed."""
    old_clock, clock = SongClock(before), SongClock(after)
    lines = []
    if not same(before.parts, after.parts):
        lines.append(f"parts: {_parts(before)} -> {_parts(after)}")
    for name in ("palette", "locked"):
        if getattr(before, name) != getattr(after, name):
            lines.append(f"{name}: {getattr(before, name)} -> "
                         f"{getattr(after, name)}")
    if _audio(before) != _audio(after):
        lines.append("another audio file")
    old_lanes, new_lanes = list(lanes_of(before)), list(lanes_of(after))
    partner = _lane_partners(old_lanes, new_lanes)
    gone = {handle for handle, _lane in old_lanes} \
        - {old for old, _lane in partner.values()}
    for handle, lane in old_lanes:
        if handle in gone:
            lines.append(f"removed lane {handle} '{lane.name}' with "
                         f"{len(lane.light_blocks)} blocks")
    for handle, lane in new_lanes:
        if handle not in partner:
            lines.append(f"added lane {handle} '{lane.name}' -> "
                         f"{', '.join(lane.fixture_targets) or 'no target'}")
            lines += ["added " + envelope_line(name, envelope, clock)
                      for name, envelope in envelopes_of(handle, lane)]
            continue
        old_handle, old = partner[handle]
        what = [f"{field} {getattr(old, name)!r} -> {getattr(lane, name)!r}"
                for name, field in (("name", "name"),
                                    ("fixture_targets", "targets"),
                                    ("muted", "muted"), ("solo", "solo"))
                if getattr(old, name) != getattr(lane, name)]
        if what:
            lines.append(f"changed lane {_now(handle, old_handle)}: "
                         + ", ".join(what))
        lines += _compare_lanes(old_handle, old, old_clock, handle, lane,
                                clock, shown is not None, old_of)
    kept = [partner[handle][0] for handle, _lane in new_lanes
            if handle in partner]
    if kept != [handle for handle, _lane in old_lanes if handle not in gone]:
        lines.append("the lanes have another order: "
                     + ", ".join(lane.name for _handle, lane in new_lanes))
    return _limited(lines, shown)


def new_problems(before: Sequence[Problem], after: Sequence[Problem],
                 old_of: Dict[str, str]) -> List[Problem]:
    """The problems of ``after`` that were not there ``before``, with only
    those handles that are new to them. ``old_of``: the handle each lane
    and block had before, for those that are not new."""
    known = defaultdict(set)
    for problem in before:
        known[_name(problem)].update(problem.handles or [""])
    out = []
    for problem in after:
        had = known.get(_name(problem), set())
        if problem.handles:
            fresh = [h for h in problem.handles if old_of.get(h) not in had]
        else:
            fresh = [] if had else [""]
        if fresh:
            out.append(Problem(problem.level, problem.code, problem.text,
                               [h for h in fresh if h]))
    return out


def _name(problem: Problem) -> Tuple[str, str]:
    # The text of this one has the seconds and a handle in it.
    return (problem.code,
            "" if problem.code == "lanes_compete" else problem.text)


def _limited(lines: List[str], shown) -> List[str]:
    if shown is None or len(lines) <= shown:
        return lines
    return lines[:shown] + [f"and {len(lines) - shown} more differences"]


def _parts(song) -> str:
    return ", ".join(
        f"{part.name} ({part.num_bars} bars {part.signature}, "
        f"{part.bpm:g} BPM"
        + (", gliding)" if part.transition == "gradual" else ")")
        for part in song.parts) or "none"


def _audio(song):
    return song.timeline_data.audio_file_path if song.timeline_data else None


def _now(handle: str, old: str) -> str:
    return handle if handle == old else f"{handle} (was {old})"


def _lane_partners(old_lanes, new_lanes) -> Dict[str, Tuple[str, object]]:
    """New handle -> (old handle, old lane)."""
    free = dict(old_lanes)
    partner = {}
    # Files from before lanes had an id get a new one with every load.
    for alike in (lambda a, b: a.lane_id == b.lane_id,
                  lambda a, b: a.name == b.name):
        for handle, lane in new_lanes:
            if handle in partner:
                continue
            for old_handle, old in free.items():
                if alike(old, lane):
                    partner[handle] = old_handle, old
                    del free[old_handle]
                    break
    return partner


def _compare_lanes(old_handle, old, old_clock, handle, lane, clock, short,
                   old_of):
    olds = dict(envelopes_of(old_handle, old))
    news = dict(envelopes_of(handle, lane))
    pairs = []
    # The same block at the same time, then somewhere else, then one that
    # shares most of its time with it.
    for key in (_whole,) if old_of is not None else (_whole, _content):
        waiting = defaultdict(list)
        for name, envelope in olds.items():
            waiting[key(envelope)].append(name)
        for name, envelope in list(news.items()):
            found = waiting.get(key(envelope))
            if found:
                pairs.append((found[0], olds.pop(found.pop(0)), name,
                              news.pop(name)))
    for name in list(news) if old_of is not None else ():
        old_name = old_of.get(name)
        if old_name in olds:
            pairs.append((old_name, olds.pop(old_name), name,
                          news.pop(name)))
    shares = sorted(((_shared_time(a, b), old_name, name)
                     for old_name, a in olds.items()
                     for name, b in news.items()
                     if a.riff_source == b.riff_source), reverse=True) \
        if old_of is None else ()
    for share, old_name, name in shares:
        if share > 0 and old_name in olds and name in news:
            pairs.append((old_name, olds.pop(old_name), name,
                          news.pop(name)))
    lines = ["removed " + envelope_line(name, envelope, old_clock)
             for name, envelope in olds.items()]
    if short and len(lines) > _ALIKE:
        first, last = min(e.start_time for e in olds.values()), \
            max(e.end_time for e in olds.values())
        lines = [f"removed {len(lines)} blocks between "
                 f"{old_clock.place(first)} and {old_clock.place(last)}: "
                 + ", ".join(olds)]
    here = [(name, "added " + envelope_line(name, envelope, clock))
            for name, envelope in news.items()]
    changed = defaultdict(list)
    for old_name, a, name, b in pairs:
        what = _changes(a, old_clock, b, clock)
        if what:
            changed[what].append((name, _now(name, old_name),
                                  time_range(b, clock)))
    order = {name: number for number, (name, _e) in enumerate(
        envelopes_of(handle, lane))}
    for what, blocks in changed.items():
        blocks.sort(key=lambda block: order[block[0]])
        if short and len(blocks) > _ALIKE:
            here.append((blocks[0][0], f"changed {len(blocks)} blocks alike "
                         f"({', '.join(now for _n, now, _t in blocks)}): "
                         f"{what}"))
            continue
        here += [(name, f"changed {now} {times}: {what}")
                 for name, now, times in blocks]
    here.sort(key=lambda item: int(item[0].rsplit("B", 1)[1]))
    return lines + [line for _name, line in here]


def _whole(envelope) -> str:
    return f"{envelope.start_time:.2f} {_content(envelope)}"


def _content(envelope) -> str:
    """Everything but where it is."""
    data = envelope.to_dict()
    start = data.pop("start_time")
    data["end_time"] = round(data["end_time"] - start, 2)
    data.pop("modified")
    for attr, _kind in SUBLANES.values():
        for block in data[attr]:
            block.pop("modified")
            for name in ("start_time", "end_time"):
                # "+ 0.0": no minus zero
                block[name] = round(block[name] - start, 2) + 0.0
    return json.dumps(data, sort_keys=True, default=str)


def _shared_time(a, b) -> float:
    return min(a.end_time, b.end_time) - max(a.start_time, b.start_time)


def _changes(a, old_clock, b, clock) -> str:
    shift = b.start_time - a.start_time
    if abs(shift) > TIME_S and _content(a) == _content(b):
        return f"moved here from {time_range(a, old_clock)}"
    what = []
    if a.name != b.name:
        what.append(f"name {a.name!r} -> {b.name!r}")
    for letter, (attr, kind) in SUBLANES.items():
        olds = {f"{letter}{n}": block
                for n, block in enumerate(getattr(a, attr), 1)}
        news = {f"{letter}{n}": block
                for n, block in enumerate(getattr(b, attr), 1)}
        for name, block in list(news.items()):
            for old_name, old in olds.items():
                if same(old, block):
                    del olds[old_name], news[name]
                    break
        for (old_name, old), (name, block) in list(
                zip(olds.items(), news.items())):
            what.append(f"{_now(name, old_name)} " + ", ".join(
                _field_changes(old, old_clock, block, clock)))
            del olds[old_name], news[name]
        what += [f"removed {name} {BLOCK_TEXTS[kind](block)} "
                 f"@{time_range(block, old_clock)}"
                 for name, block in olds.items()]
        what += [f"added {name} {BLOCK_TEXTS[kind](block)} "
                 f"@{time_range(block, clock)}"
                 for name, block in news.items()]
    return "; ".join(what)


def _field_changes(old, old_clock, new, clock) -> List[str]:
    """Values that look the same with four digits are only told when there
    is nothing else."""
    out, close = [], []
    for field in fields(new):
        name = field.name
        a, b = getattr(old, name), getattr(new, name)
        if name == "modified" or same(
                a, b, TIME_S if name in _TIMES else 1e-6):
            continue
        if name in ("start_time", "end_time"):
            out.append(f"{name[:-5]} {old_clock.place(a)} -> "
                       f"{clock.place(b)}")
        elif _text(name, a) == _text(name, b):
            close.append(f"{name} {a} -> {b}")
        else:
            out.append(f"{name} {_text(name, a)} -> {_text(name, b)}")
    return out or close


def _text(name, value) -> str:
    value = plain_value(name, value)
    if isinstance(value, float):
        return f"{value:.4g}"
    return "none" if value in (None, "") else str(value)
