"""What is wrong with a song, and what may not be meant that way.

Errors come from the rules of utils/project_check.py, which also run when
the app opens a project; here each one has the handle of its block. The
warnings need more than one block to see: light that cannot show, lanes
that fight over channels, parts nobody lights."""

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from autogen.spatial import compute_stage_planes
from authoring.handles import SUBLANES, blocks_of, envelopes_of, lanes_of
from authoring.outline import find_song
from authoring.song_time import SAME_S, SongClock
from authoring.vocabulary import FIELDS
from config.models import audible_lanes
from utils.project_check import (block_faults, faults_outside_songs,
                                 usable_tempo)
from utils.target_resolver import resolve_targets_unique, validate_targets
from utils.timeline_sampling import find_overlaps, needs_attention
from utils.yoke import degrees_out_of_reach

ERROR, WARNING = "error", "warning"
#: Handles listed for one problem; the rest is counted.
SHOWN = 6
#: Degrees a head may stop short of its aim before anybody is told.
REACH_TOLERANCE = 1.0


@dataclass
class Problem:
    level: str
    code: str
    text: str
    handles: List[str] = field(default_factory=list)

    def __str__(self) -> str:
        where = ", ".join(self.handles[:SHOWN])
        if len(self.handles) > SHOWN:
            where += f" and {len(self.handles) - SHOWN} more"
        return f"{self.level} {self.code}: {self.text}" \
            + (f" [{where}]" if where else "")


class _Collector:
    """The same problem of many blocks is one entry."""

    def __init__(self):
        self._problems: Dict[Tuple[str, str], Problem] = {}

    def add(self, level: str, code: str, text: str,
            *handles: str) -> None:
        problem = self._problems.setdefault(
            (code, text), Problem(level, code, text))
        problem.handles.extend(h for h in handles
                               if h not in problem.handles)

    def result(self) -> List[Problem]:
        return sorted(self._problems.values(),
                      key=lambda problem: problem.level != ERROR)


def check_project(config) -> List[Problem]:
    """What is wrong outside the songs: fixtures, setlist, song names.
    The songs themselves are the job of :func:`check_song`."""
    found = _Collector()
    for code, text in faults_outside_songs(config):
        found.add(ERROR, code, text)
    for key, song in config.songs.items():
        if song.name != key:
            found.add(ERROR, "song_name", f"the song '{key}' calls itself "
                      f"'{song.name}'; both have to be the same")
    return found.result()


def check_song(config, song_name: str) -> List[Problem]:
    """Errors first. Empty: nothing found."""
    song = find_song(config, song_name)
    found = _Collector()
    bad = [part.name for part in song.parts if not usable_tempo(part.bpm)]
    for name in bad:
        found.add(ERROR, "bad_tempo",
                  f"part '{name}' has no usable tempo")
    if not song.parts:
        found.add(ERROR, "no_parts", "the song has no parts, so no bars "
                  "and no length")
    lanes = list(lanes_of(song))
    planes = {plane.name: plane for plane in compute_stage_planes(config)}
    _check_blocks(config, lanes, planes, found)
    abilities = _Abilities(config)
    for handle, lane in lanes:
        _check_targets(config, handle, lane, abilities, found)
        _check_overlaps(handle, lane, found)
    playing = {id(lane) for lane in audible_lanes(
        [lane for _handle, lane in lanes])}
    heard = [(handle, lane) for handle, lane in lanes if id(lane) in playing]
    fixtures = {handle: {id(f): f for f in resolve_targets_unique(
        _known_targets(lane, config), config)} for handle, lane in heard}
    _check_dark_blocks(heard, fixtures, abilities, found)
    _check_shared_channels(heard, fixtures, found)
    _check_reach(config, heard, fixtures, abilities, planes, found)
    if song.parts and not bad:
        _check_places(SongClock(song), lanes, heard, found)
    return found.result()


def _known_targets(lane, config) -> List[str]:
    """Without the unknown ones: resolving those would warn the user of
    the app, and they are reported here already."""
    return [target for target in lane.fixture_targets
            if not validate_targets([target], config)]


def _check_blocks(config, lanes, planes, found) -> None:
    for lane_handle, lane in lanes:
        for handle, envelope in envelopes_of(lane_handle, lane):
            for name, kind, block in blocks_of(handle, envelope):
                for code, text in block_faults(kind, block, config, planes):
                    found.add(ERROR, code, text, name)
                _check_fields(kind, block, name, found)


def _check_fields(kind, block, handle, found) -> None:
    """Every field of the vocabulary against its range and choices."""
    for spec in FIELDS[kind]:
        value = getattr(block, spec.name)
        if spec.name in ("effect_type", "look", "target_plane_name",
                         "intensity") or value is None:
            continue                    # block_faults has a better text
        if spec.choices and value not in spec.choices:
            # Any other number plays as well, the editor just has none.
            level = WARNING if spec.name == "effect_speed" else ERROR
            found.add(level, "bad_choice", f"{spec.name} '{value}' is none "
                      f"of {', '.join(spec.choices)}", handle)
        elif spec.range:
            low, high = spec.range
            colour = kind == "colour" and spec.range == (0, 255) \
                and spec.name != "color_wheel_position"
            if not colour and not low <= value <= high:
                found.add(ERROR, "out_of_range", f"{spec.name} outside "
                          f"{low:g} to {high:g}", handle)


class _Abilities:
    """What a group can do, None when its definitions are not known."""

    def __init__(self, config):
        self._config = config
        self._known: Dict[tuple, Optional[set]] = {}
        self._mixes: Dict[tuple, bool] = {}

    def of_fixtures(self, fixtures: Sequence) -> Optional[set]:
        have = set()
        for fixture in fixtures:
            one = self._of_model(fixture)
            if one is None:
                return None
            have |= one
        return have

    def _of_model(self, fixture) -> Optional[set]:
        key = (fixture.manufacturer, fixture.model, fixture.current_mode)
        if key not in self._known:
            from utils.fixture_utils import detect_fixture_group_capabilities
            caps = detect_fixture_group_capabilities([fixture])
            have = {kind for _attr, kind in SUBLANES.values()
                    if getattr(caps, f"has_{kind}")}
            self._known[key] = have or None
        return self._known[key]

    def mixes_from_black(self, fixture) -> bool:
        """Its colours are added, so it is dark with all of them at 0."""
        key = (fixture.manufacturer, fixture.model, fixture.current_mode)
        if key not in self._mixes:
            from utils.fixture_utils import group_has_rgb
            self._mixes[key] = "colour" in (self._of_model(fixture) or ()) \
                and group_has_rgb([fixture])
        return self._mixes[key]


def _check_targets(config, handle, lane, abilities, found) -> None:
    for problem in validate_targets(lane.fixture_targets, config):
        found.add(ERROR, "unknown_target", problem, handle)
    if not lane.fixture_targets:
        if lane.light_blocks:
            found.add(WARNING, "no_target",
                      "the lane has blocks but no target", handle)
        return
    fixtures = resolve_targets_unique(_known_targets(lane, config), config)
    if not fixtures:
        return
    have = abilities.of_fixtures(fixtures)
    if have is None:
        return
    # Colour on lamps without any is common (one riff for all) and
    # harmless; the same goes for special. A movement is a whole idea
    # that is lost.
    if "movement" not in have:
        for name, envelope in envelopes_of(handle, lane):
            if envelope.movement_blocks:
                found.add(WARNING, "cannot_move", "movement on fixtures "
                          "that cannot move", name)


def _check_overlaps(handle, lane, found) -> None:
    names = {id(block): name for block_handle, envelope
             in envelopes_of(handle, lane)
             for name, _kind, block in blocks_of(block_handle, envelope)}
    for attr, kind in SUBLANES.values():
        blocks = [block for envelope in lane.light_blocks
                  for block in getattr(envelope, attr)]
        for overlap in find_overlaps(blocks):
            if needs_attention(overlap):
                found.add(WARNING, "overlap",
                          f"{kind} blocks overlap without a crossfade, the "
                          f"later one wins", names[id(overlap.lower)],
                          names[id(overlap.upper)])


def _spans(lane, attr) -> List[Tuple[float, float]]:
    return _joined([(block.start_time, block.end_time)
                    for envelope in lane.light_blocks
                    for block in getattr(envelope, attr)
                    if block.end_time > block.start_time])


def _joined(spans) -> List[Tuple[float, float]]:
    out: List[Tuple[float, float]] = []
    for start, end in sorted(spans):
        if out and start <= out[-1][1] + SAME_S:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out


def _uncovered(start, end, spans) -> float:
    """Seconds of start..end that no span covers."""
    return (end - start) - sum(
        max(0.0, min(end, e) - max(start, s)) for s, e in spans)


#: What a block needs beside it, or its light stays dark: (it, the other,
#: code, text).
_PAIRS = (
    ("colour", "dimmer", "dark_colour",
     "colour without a dimmer block at that time stays dark"),
    ("dimmer", "colour", "dark_dimmer",
     "dimmer without a colour block at that time: lamps that mix their "
     "colours stay dark"))


def _check_dark_blocks(heard, fixtures, abilities, found) -> None:
    for kind, other, code, text in _PAIRS:
        given = defaultdict(list)       # fixture -> spans of the other kind
        for handle, lane in heard:
            spans = _spans(lane, f"{other}_blocks")
            for key in fixtures[handle]:
                given[key].extend(spans)
        given = {key: _joined(spans) for key, spans in given.items()}
        for handle, lane in heard:
            # A fixture without a dimmer channel shows its colour anyway,
            # one with a wheel or CMY is white without a colour.
            needing = [key for key, fixture in fixtures[handle].items()
                       if ("dimmer" in (abilities.of_fixtures([fixture])
                                        or ()) if other == "dimmer"
                           else abilities.mixes_from_black(fixture))]
            cover = {tuple(given.get(key, ())) for key in needing}
            for block_handle, envelope in envelopes_of(handle, lane):
                for name, one, block in blocks_of(block_handle, envelope):
                    if one != kind or (
                            block.look if kind == "colour"
                            else block.intensity <= 0):
                        continue
                    length = block.end_time - block.start_time
                    if any(_uncovered(block.start_time, block.end_time,
                                      spans) > max(length - SAME_S, SAME_S)
                           for spans in cover):
                        found.add(WARNING, code, text, name)


def _check_shared_channels(heard, fixtures, found) -> None:
    for index, (upper, upper_lane) in enumerate(heard):
        for lower, lower_lane in heard[index + 1:]:
            if not fixtures[upper].keys() & fixtures[lower].keys():
                continue
            for attr, kind in SUBLANES.values():
                spans = _spans(lower_lane, attr)
                shared = sum(
                    (e - s) - _uncovered(s, e, spans)
                    for s, e in _spans(upper_lane, attr))
                if shared > 0.01:
                    found.add(
                        WARNING, "lanes_compete",
                        f"both drive the {kind} of the same fixtures for "
                        f"{shared:.1f} s, {lower} wins", upper, lower)


def _aim_of(block, config, planes):
    """(what it is called, the point) a movement is aimed at, in the order
    of the output: plane, mark, point. None for raw pan and tilt."""
    if block.target_plane_name in planes:
        return (f"the plane {block.target_plane_name}",
                tuple(planes[block.target_plane_name].point))
    spot = config.spots.get(block.target_spot_name) \
        if block.target_spot_name else None
    if spot is not None:
        return f"the mark '{spot.name}'", (spot.x, spot.y, spot.z)
    if block.target_point:
        point = tuple(block.target_point)
        return ("the point (" + ", ".join(f"{v:.1f}" for v in point) + ")",
                point)
    return None


def _check_reach(config, heard, fixtures, abilities, planes, found) -> None:
    """The middle of each movement; how far a figure swings around it is
    not looked at."""
    short: Dict[tuple, float] = {}      # (fixture, point) -> degrees
    for handle, lane in heard:
        heads = [f for f in fixtures[handle].values()
                 if "movement" in (abilities.of_fixtures([f]) or ())]
        for block_handle, envelope in envelopes_of(handle, lane):
            for name, kind, block in blocks_of(block_handle, envelope):
                aim = _aim_of(block, config, planes) \
                    if kind == "movement" else None
                if aim is None:
                    continue
                label, point = aim
                missing = {}
                for head in heads:
                    key = (id(head), point)
                    if key not in short:
                        short[key] = degrees_out_of_reach(head, config,
                                                          point)
                    if short[key] > REACH_TOLERANCE:
                        missing[head.name] = short[key]
                if not missing:
                    continue
                names = ", ".join(list(missing)[:SHOWN])
                if len(missing) > SHOWN:
                    names += f" and {len(missing) - SHOWN} more"
                found.add(WARNING, "out_of_reach",
                          f"{label} is out of reach for {names}: the real "
                          f"head stops up to {max(missing.values()):.0f} "
                          f"degrees short, the 3D view does not show it",
                          name)


def _check_places(clock, lanes, heard, found) -> None:
    for lane_handle, lane in lanes:
        for handle, envelope in envelopes_of(lane_handle, lane):
            for name, _kind, block in blocks_of(handle, envelope):
                if block.start_time < -SAME_S \
                        or block.end_time > clock.duration + SAME_S:
                    found.add(WARNING, "outside_song", f"reaches past the "
                              f"song (0 to {clock.duration:.2f} s)", name)
    lit = _joined([span for _handle, lane in heard for span in
                   _spans(lane, "dimmer_blocks")
                   + _spans(lane, "colour_blocks")])
    for label in clock.labels:
        start, end = clock.bounds(label)
        if end - start > SAME_S and \
                _uncovered(start, end, lit) >= end - start - SAME_S:
            found.add(WARNING, "dark_part",
                      f"no light in part '{label}'")
