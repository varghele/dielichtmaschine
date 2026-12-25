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
"""

import copy
import hashlib
import re
import sys
from collections import Counter
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence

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
from config.models import LightBlock, LightLane, Spot, TimelineData
from utils.target_resolver import resolve_targets_unique, validate_targets

#: Four minutes of audio take about half a minute.
_LONGEST_S = 900.0
_NAMED = 6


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
        if song.timeline_data is None:
            song.timeline_data = TimelineData()
        lanes = song.timeline_data.lanes
        state["lanes"] = []
        for name, blocks in new:
            if not blocks:
                continue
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
                 for move in block.movement_blocks]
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
                     state["old_of"]), done.version)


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


def _make_room(config, song_name, groups, parts, spans, replace,
               notes) -> dict:
    """Deal with the light that is there. Returns {id of a lane or block:
    its handle from before}."""
    song = config.songs[song_name]
    fixtures = {id(f) for name in groups for f in config.groups[name].fixtures}
    hit, clear = [], []
    for handle, lane in lanes_of(song):
        lit = {id(f) for f in resolve_targets_unique(
            [target for target in lane.fixture_targets
             if not validate_targets([target], config)], config)}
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
                    if low - SAME_S <= b.start_time < high - SAME_S]
            if not here:
                dark.append(f"{group} ({section['dark'].get(group, 'rests')})")
                continue
            effects = dict.fromkeys(
                d.effect_type for b in here for d in b.dimmer_blocks)
            level = max((d.intensity for b in here for d in b.dimmer_blocks),
                        default=0)
            lit.append(f"{group} {' and '.join(effects)} up to {level:.0f}")
            moves.update(
                f"{m.effect_type} at {m.target_spot_name or 'no mark'}"
                for b in here for m in b.movement_blocks)
        out.append(
            f"{label}: energy {section['energy']:.2f}, onsets "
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
