"""A first draft of the light of a song, by autogen (autogen/generator.py).

Autogen always looks at the whole song: how loud a part is only means
something next to the others. So the whole song is drafted, and the chosen
parts and groups are cut out of that. The draft is made in a child process
(analysis/child.py), because audio takes long and cannot be stopped in a
thread.

There is no chance in autogen, but its ties are decided by the order of a
set of names, which Python shuffles in every process: the same draft twice
needs PYTHONHASHSEED in the environment (mcp_server/cli.py sets it).

Autogen writes marks into a project that has none. That happens to the copy
in the child; :func:`add_draft` takes them over when the light it adds aims
at them, and says so.

Autogen gives every block a movement of its own that starts anew, and none
where the lamps rest. Heads cannot follow that. :func:`_calm_heads` makes one
long movement of it per part.
"""

import copy
import hashlib
import re
import sys
from collections import Counter
from dataclasses import dataclass, replace
from typing import Callable, Dict, List, Optional, Sequence

import numpy as np

from analysis import child
from authoring.check import Problem, check_song
from authoring.difference import new_problems
from authoring.edits import all_of, apply_operations, meets, \
    refuse_uneditable
from authoring.errors import AuthoringError, unknown
from authoring.handles import lanes_of
from authoring.outline import find_song
from authoring.project_store import ProjectStore
from authoring.song_time import SAME_S, SongClock
from authoring.structure import LEAD_IN
from config.models import LightBlock, LightLane, Spot, TimelineData
from utils.target_resolver import resolve_targets_unique, validate_targets

#: Four minutes of audio take about half a minute.
_LONGEST_S = 900.0
_NAMED = 6
#: What the heads are asked for, in degrees a second. analysis/measures.py
#: takes 300 for what they can do.
_CALM_DEG_PER_S = 240.0
#: Every so many frames are enough for that, and so many tries.
_STRIDE, _ROUNDS = 4, 6
_SLOWER = {"4": "2", "2": "1", "1": "1/2", "1/2": "1/4"}


@dataclass
class DraftResult:
    written: bool
    revision: str
    lanes: List[str]            # read back from the file
    reasons: List[str]          # one per part
    marks: List[str]            # that the project did not have
    notes: List[str]
    new_problems: List[Problem]
    version: Optional[int] = None
    config: object = None       # the project with the draft


def check_request(config, song_name: str, parts: Optional[Sequence[str]],
                  groups: Optional[Sequence[str]],
                  colours: Optional[Sequence[str]]) -> None:
    """What is wrong with the question, before any work."""
    from analysis.music import audio_path
    song = find_song(config, song_name)
    refuse_uneditable(song)
    if not song.parts:
        raise AuthoringError("no_parts", f"The song '{song_name}' has no "
                             f"parts. Give it parts first")
    clock = SongClock(song)
    for name in parts or ():
        clock.part(name)
    for name in groups or ():
        if name not in config.groups:
            raise unknown("group", name, config.groups)
    if not any(group.fixtures for name, group in config.groups.items()
               if not groups or name in groups):
        raise AuthoringError("no_fixtures", "There is no group with fixtures "
                             "to light")
    _palette(colours)
    audio_path(config, song)


def make_draft(path: str, revision: str, song_name: str,
               colours: Optional[Sequence[str]] = None,
               cancelled: Optional[Callable[[], bool]] = None) -> dict:
    """The draft of the whole song, for :func:`add_draft`. ``revision``:
    the whole one of the project file. ``colours``: one to three as
    #ff8800, else autogen takes them from the music."""
    _palette(colours)
    try:
        return child.run("authoring.generate", {
            "project": path, "revision": revision, "song": song_name,
            "colours": list(colours or ())}, _LONGEST_S, cancelled)
    except AuthoringError as error:
        if error.code != child.CRASHED:
            raise
        raise AuthoringError("draft_failed", f"The draft could not be made "
                             f"({error}). Can the audio file be read?"
                             ) from None


def add_draft(store: ProjectStore, path: str, revision: str, song_name: str,
              draft: dict, parts: Optional[Sequence[str]] = None,
              groups: Optional[Sequence[str]] = None, replace: bool = False,
              dry_run: bool = False, note: str = "") -> DraftResult:
    """Put the chosen parts and groups of a draft into the song.
    ``replace``: delete what lights these groups there now."""
    state: Dict[str, object] = {}

    def change(config) -> bool:
        song = find_song(config, song_name)
        refuse_uneditable(song)
        state["problems"] = check_song(config, song_name)
        state["notes"] = notes = []
        clock = SongClock(song)
        wanted = list(dict.fromkeys(parts)) if parts else clock.labels
        spans = [clock.bounds(label) for label in wanted]
        names = [lane["group"] for lane in draft["lanes"]
                 if not groups or lane["group"] in groups]
        new = [(name, _blocks_in(draft, name, spans)) for name in names]
        old_of = _make_room(config, song_name, names, wanted, spans, replace,
                            notes)
        song = config.songs[song_name]
        _wait_in_lead_in(config, song, clock, wanted, draft, new, notes)
        if song.timeline_data is None:
            song.timeline_data = TimelineData()
        lanes = song.timeline_data.lanes
        state["lanes"] = []
        for name, blocks in new:
            if not any(block.dimmer_blocks for block in blocks):
                continue            # heads that only wait
            lane = _lane_for(name, lanes, song_name, revision)
            lane.light_blocks += blocks
            state["lanes"].append(lane.lane_id)
        if any(lane.solo for lane in lanes):
            notes.append("a lane of the song is solo, so the new light is "
                         "not to be seen until the user ends that")
        # Only with something that aims at them. Both or none: with one of
        # them the next draft would be another.
        state["marks"] = []
        moves = [move for _name, blocks in new for block in blocks
                 for move in block.movement_blocks
                 if any(one.dimmer_blocks for one in blocks)]
        state["no_aim"] = any(not move.target_spot_name for move in moves)
        if moves:
            for name, place in draft["marks"].items():
                if name not in config.spots:
                    config.spots[name] = Spot(name, *place)
                    state["marks"].append(name)
        state["reasons"] = _reasons(draft, new, clock, wanted)
        state["old_of"] = {
            handle: old_of[id(item)] for lane_handle, lane in lanes_of(song)
            for handle, item in all_of(lane_handle, lane)
            if id(item) in old_of}
        return bool(state["lanes"])

    done = store.edit(path, revision, note or _description(
        song_name, parts, groups), change, dry_run)
    song = done.config.songs[song_name]
    notes = state["notes"] + _doubts(draft, song, state["no_aim"]) \
        + done.format_note()
    lanes = [f"{handle} '{lane.name}': {len(lane.light_blocks)} blocks"
             for handle, lane in lanes_of(song)
             if lane.lane_id in state["lanes"]]
    if not lanes:
        notes.insert(0, "autogen leaves these groups dark in these parts, so "
                     "there is nothing to add")
    marks = [f"{name} at {spot.x:g}, {spot.y:g}, {spot.z:g} m"
             for name, spot in done.config.spots.items()
             if name in state["marks"]]
    return DraftResult(
        done.written, done.revision, lanes, state["reasons"], marks, notes,
        new_problems(state["problems"], check_song(done.config, song_name),
                     state["old_of"]), done.version, done.config)


def _description(song_name, parts, groups) -> str:
    return f"{song_name}: draft by autogen" + (
        f", parts {', '.join(parts)}" if parts else "") + (
        f", groups {', '.join(groups)}" if groups else "")


def _blocks_in(draft, group, spans) -> list:
    """The blocks of a group that begin in one of the spans. Autogen ends
    every block with its part."""
    lane = next(lane for lane in draft["lanes"] if lane["group"] == group)
    return [block for block in map(LightBlock.from_dict, lane["blocks"])
            if any(low - SAME_S <= block.start_time < high - SAME_S
                   for low, high in spans)]


def _wait_in_lead_in(config, song, clock, wanted, draft, new, notes) -> None:
    """Who asks for the parts of the song leaves out the lead-in. Heads
    would then swing to their aim in the first part, in the light."""
    if len(clock.labels) < 2 or clock.labels[0] != LEAD_IN \
            or LEAD_IN in wanted or clock.labels[1] not in wanted:
        return
    span = clock.bounds(LEAD_IN)
    waiting = []
    for name, blocks in new:
        lit = {id(f) for f in config.groups[name].fixtures}
        if not any(block.dimmer_blocks for block in blocks) or any(
                meets(envelope, *span) for _handle, lane in lanes_of(song)
                if lit & _fixtures_of(lane, config)
                for envelope in lane.light_blocks):
            continue
        for block in _blocks_in(draft, name, [span]):
            if block.movement_blocks:
                block.dimmer_blocks, block.colour_blocks = [], []
                block.special_blocks = []
                blocks.insert(0, block)
                waiting.append(name)
    if waiting:
        notes.append(f"in the part '{LEAD_IN}' the heads of "
                     f"{', '.join(waiting)} go to their aim in the dark")


def _fixtures_of(lane, config) -> set:
    return {id(f) for f in resolve_targets_unique(
        [target for target in lane.fixture_targets
         if not validate_targets([target], config)], config)}


def _make_room(config, song_name, groups, parts, spans, replace,
               notes) -> dict:
    """Deal with the light that is there. Returns {id of a lane or block:
    its handle from before}."""
    song = config.songs[song_name]
    fixtures = {id(f) for name in groups for f in config.groups[name].fixtures}
    hit, clear = [], []
    for handle, lane in lanes_of(song):
        lit = _fixtures_of(lane, config)
        blocks = [name for name, envelope in _envelopes(handle, lane)
                  if any(meets(envelope, low, high) for low, high in spans)]
        if not lit & fixtures or not blocks:
            continue
        hit += blocks
        if lit <= fixtures:
            clear.append(handle)
        else:
            notes.append(f"{handle} '{lane.name}' also lights other groups, "
                         f"so nothing of it was deleted; where both drive "
                         f"the same channels the lower lane wins")
    if hit and not replace:
        raise AuthoringError(
            "would_replace", f"{len(hit)} effect blocks light these groups "
            f"in these parts already: {', '.join(hit[:_NAMED])}"
            + (f" and {len(hit) - _NAMED} more" if len(hit) > _NAMED else "")
            + ". Say \"replace\": true if they are to go, or choose other "
            "parts or groups")
    before = {}
    for handle, lane in lanes_of(song):
        for name, item in all_of(handle, lane):
            before[id(item)] = name
    if not clear:
        return before
    applied = apply_operations(config, song_name, [
        {"op": "clear_range", "part": part, "lanes": clear}
        for part in parts])
    notes.append(f"the light of these parts was deleted in "
                 f"{', '.join(clear)}")
    return {id(item): applied.old_of[name]
            for handle, lane in lanes_of(config.songs[song_name])
            for name, item in all_of(handle, lane) if name in applied.old_of}


def _envelopes(handle, lane):
    return [(f"{handle}.B{number}", envelope)
            for number, envelope in enumerate(lane.light_blocks, 1)]


def _lane_for(group, lanes, song_name, revision) -> LightLane:
    """The lane of an earlier draft, else a new one below all others."""
    name = f"Auto - {group}"
    for lane in lanes:
        if lane.name == name and lane.fixture_targets == [group] \
                and not lane.muted:
            return lane
    # Not by chance: the same draft of the same project is the same file.
    lane = LightLane(name=name, fixture_targets=[group], lane_id=hashlib.
                     sha256(repr((revision[:12], song_name, group))
                            .encode()).hexdigest()[:32])
    lanes.append(lane)
    return lane


# -- in words -----------------------------------------------------------------

def _reasons(draft, new, clock, wanted) -> List[str]:
    """What the music is like in each part, and what each group got. Read
    from the blocks, not from what autogen meant to do."""
    out = []
    for label in wanted:
        section = draft["sections"][clock.labels.index(label)]
        low, high = clock.bounds(label)
        lit, dark, moves = [], [], Counter()
        for group, blocks in new:
            here = [b for b in blocks
                    if low - SAME_S <= b.start_time < high - SAME_S
                    and b.dimmer_blocks]
            if not here:
                dark.append(f"{group} ({section['dark'].get(group, 'rests')})")
                continue
            effects = dict.fromkeys(
                d.effect_type for b in here for d in b.dimmer_blocks)
            level = max((d.intensity for b in here for d in b.dimmer_blocks),
                        default=0)
            lit.append(f"{group} {' and '.join(effects)} up to {level:.0f}")
            # The longest one, beside it they only come and go.
            moves.update(
                f"{m.effect_type} at {m.target_spot_name or 'no mark'}"
                for b in here if b.movement_blocks for m in [max(
                    b.movement_blocks,
                    key=lambda m: m.end_time - m.start_time)])
        out.append(
            f"{label}: relative energy {section['energy']:.2f}, onsets "
            f"{section['onsets_per_s']:.1f}/s, vocals "
            f"{section['vocal']:.2f} -> "
            + ("; ".join(lit) or "nothing")
            + (f"; heads {', '.join(moves)}" if moves else "")
            + (f"; dark: {', '.join(dark)}" if dark else ""))
    return out


def _doubts(draft, song, no_aim: bool) -> List[str]:
    out = []
    clock = SongClock(song)
    late = [label for label in clock.labels
            if clock.bounds(label)[1] > draft["audio_s"] + 0.05]
    if late:
        out.append(f"the audio file ends at {draft['audio_s']:.2f} s, before "
                   f"the end of {', '.join(late)}: there the draft is a "
                   f"guess. Are the parts and the start of the song right?")
    if no_aim:
        out.append("the project has marks, but none is called Crowd or "
                   "Stage, so the heads have no aim yet. Set one with "
                   "target_spot_name")
    return out


# -- colours ------------------------------------------------------------------

def _palette(colours):
    if not colours:
        return None
    from autogen.color_generator import SongPalette
    if len(colours) > 3 or not all(
            isinstance(one, str) and re.fullmatch(r"#[0-9a-fA-F]{6}", one)
            for one in colours):
        raise AuthoringError("bad_value", "colours are one to three texts "
                             "such as #ff8800")
    return SongPalette(*(tuple(bytes.fromhex(one[1:])) for one in colours),
                       include_white=False)


# -- heads --------------------------------------------------------------------

def _calm_heads(config, song_name, lanes) -> None:
    """One figure per part and group that its heads can follow, into which
    they glide during the first bar, and in the last one to its aim. In a part in which the group rests they
    wait in the dark with the figure of the next one. Every part stays
    complete in itself, so it can be cut out."""
    song = config.songs[song_name]
    clock = SongClock(song)
    moving = {}             # lane -> [its figure in each part]
    for number, lane in enumerate(lanes):
        figures = [_figure([move for block in _within(lane, *span)
                            for move in block.movement_blocks])
                   for span in map(clock.bounds, clock.labels)]
        for index in reversed(range(len(figures) - 1)):
            figures[index] = figures[index] or copy.copy(figures[index + 1])
        if any(figures):
            moving[number] = figures
    if not moving:
        return
    parts = {number: [_within(lanes[number], *clock.bounds(label))
                      for label in clock.labels] for number in moving}
    song.timeline_data = TimelineData(lanes)
    for _round in range(_ROUNDS):
        for number, figures in moving.items():
            lanes[number].light_blocks = [
                block for index, label in enumerate(clock.labels)
                if (block := _one_block(
                    parts[number][index], figures[index],
                    figures[index - 1] if index else None,
                    clock, label)) is not None]
        speeds = _head_speeds(config, song_name, clock, [
            lanes[number].fixture_targets[0] for number in moving])
        too_fast = [(figure, speed) for number, figures in moving.items()
                    for figure, speed in zip(figures, speeds[
                        lanes[number].fixture_targets[0]])
                    if figure is not None and speed > _CALM_DEG_PER_S]
        if not too_fast:
            return
        for figure, speed in too_fast:
            if figure.effect_speed in _SLOWER:
                figure.effect_speed = _SLOWER[figure.effect_speed]
                continue
            less = max(0.4, 0.95 * _CALM_DEG_PER_S / speed)
            figure.pan_amplitude *= less
            figure.tilt_amplitude *= less


def _within(lane, low, high) -> list:
    return [block for block in lane.light_blocks
            if low - SAME_S <= block.start_time < high - SAME_S]


def _figure(moves):
    """The movement of a part: the one autogen gives the most time."""
    time = Counter()
    for move in moves:
        time[_look_of(move)] += move.end_time - move.start_time
    return copy.copy(max(moves, key=lambda move: time[_look_of(move)])) \
        if moves else None


def _look_of(move) -> tuple:
    return tuple(sorted((key, repr(value)) for key, value
                        in move.to_dict().items()
                        if key not in ("start_time", "end_time")))


def _one_block(blocks, figure, before, clock, label):
    """Everything the group does in a part in one effect block."""
    if figure is None and not blocks:
        return None
    low, high = clock.bounds(label)
    whole = LightBlock(low, high, "")
    for attribute in ("dimmer_blocks", "colour_blocks", "special_blocks"):
        setattr(whole, attribute, [one for block in blocks
                                   for one in getattr(block, attribute)])
    if figure is None:
        whole.start_time = min(block.start_time for block in blocks)
        whole.end_time = max(block.end_time for block in blocks)
        return whole
    # How far round a figure is at its end depends on its length. So it
    # comes to rest on its aim, where the next part takes the heads over.
    # Blocks that start or end together do not crossfade, hence the moment.
    glide = min((high - low) / clock.part(label).num_bars, (high - low) / 4)
    first, rest = before and _at_rest(before), _at_rest(figure)
    moves = [replace(figure, start_time=low, end_time=high)]
    if figure.effect_type != rest.effect_type:
        moves[0].end_time = high - 0.01
        moves.append(replace(rest, start_time=high - glide, end_time=high,
                             crossfade=True))
    if first and _look_of(first) != _look_of(moves[0]):
        moves[0].start_time, moves[0].crossfade = low + 0.01, True
        moves.insert(0, replace(first, start_time=low, end_time=low + glide))
    whole.movement_blocks = moves
    return whole


def _at_rest(figure):
    return replace(figure, effect_type="static")


def _head_speeds(config, song_name, clock, groups) -> Dict[str, list]:
    """{group: [degrees per second of its fastest head in each part]},
    while it is lit."""
    from analysis.lamps import lamp_light
    from analysis.sampler import HZ, Sampler
    from utils.artnet.dmx_manager import channel_map_of
    sampler = Sampler(config, song_name, groups)
    times = np.arange(0, clock.duration, _STRIDE / HZ)
    frames: Dict[int, list] = {}
    for time in times:
        for universe, values in sampler.at(time).items():
            frames.setdefault(universe, []).append(
                np.frombuffer(bytes(values), np.uint8))
    frames = {universe: np.stack(rows) for universe, rows in frames.items()}
    bounds = np.searchsorted(times, [clock.bounds(label)[0] - 1e-6
                                     for label in clock.labels])
    speeds = {}
    for name in groups:
        fastest = np.zeros(len(times))
        for fixture in sampler.groups[name]:
            lamp = lamp_light(fixture, channel_map_of(
                sampler.manager.fixture_maps, fixture),
                frames[fixture.universe])
            if lamp is None or lamp.pan is None:
                continue
            lit = lamp.rgb.max(axis=(1, 2)) > 0
            for axis in (lamp.pan, lamp.tilt):
                way = np.abs(np.diff(axis, prepend=axis[:1])) * HZ / _STRIDE
                fastest = np.maximum(fastest, np.where(lit, way, 0))
        speeds[name] = [part.max(initial=0)
                        for part in np.split(fastest, bounds[1:])]
    return speeds


# -- in the child -------------------------------------------------------------

def _draft(order) -> dict:
    from analysis.music import audio_path
    from audio.spectral_analysis import LIBROSA_AVAILABLE
    from autogen.generator import generate_show
    from config.models import Configuration
    from utils.project_file import content_hash
    if not LIBROSA_AVAILABLE:
        raise AuthoringError("no_librosa", "Audio cannot be measured: the "
                             "package librosa is not installed")
    import librosa
    config = Configuration.load(order["project"])
    if content_hash(order["project"]) != order["revision"]:
        raise AuthoringError("old_revision", "The project was written "
                             "meanwhile. Read it again")
    song = find_song(config, order["song"])
    audio = audio_path(config, song)
    had = set(config.spots)
    # A copy of the parts: autogen gets their times written into them.
    structure = SongClock(copy.copy(song)).structure
    lanes, report = generate_show(audio, structure, config,
                                  song_palette=_palette(order["colours"]))
    _calm_heads(config, order["song"], lanes)
    return {
        "audio_s": float(librosa.get_duration(path=audio)),
        "lanes": [{"group": lane.fixture_targets[0],
                   "blocks": [block.to_dict() for block in lane.light_blocks]}
                  for lane in lanes],
        "marks": {name: [spot.x, spot.y, spot.z]
                  for name, spot in config.spots.items() if name not in had},
        "sections": [{
            "energy": section.relative_energy,
            "onsets_per_s": section.transient_sharpness * 10,
            "vocal": section.vocal_presence,
            "dark": {name: "too calm for it" if one.weight <= 0
                     else "only plays fills, and there is none"
                     for name, one in section.group_reports.items()}}
            for section in report.sections]}


if __name__ == "__main__":
    sys.exit(child.serve(_draft))
