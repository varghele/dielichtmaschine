"""The parts of a song: a new song, other parts, its audio file.

A change of the parts moves the time grid under the blocks that are there.
What happens to them is never decided quietly. They ``follow`` their part,
staying on their beats, or they ``stay`` at their seconds; and one that
would have no place any more is only deleted when the caller says so.

In the app the audio file always starts with the song. Where the music has
a click or a pause before the first part, that time becomes a part of its
own, LEAD_IN (docs/mcp-plan.md, "From REAPER to a show").
"""

import copy
import math
import os
import re
from collections import Counter
from dataclasses import dataclass, replace
from typing import Dict, List, Optional, Sequence, Tuple

from authoring.check import Problem, check_song
from authoring.difference import compare_songs, new_problems
from authoring.edits import (SHORTEST_S, all_of, clip, content_bounds,
                             filled, refuse_uneditable, touched)
from authoring.errors import AuthoringError, unknown
from authoring.handles import lanes_of
from authoring.outline import find_song, time_range
from authoring.project_store import ProjectStore
from authoring.song_time import SAME_S, SongClock
from config.models import SetlistEntry, ShowPart, Song, TimelineData
from utils.project_check import usable_tempo

LEAD_IN = "Lead-in"
FOLLOW, STAY = "follow", "stay"
AUDIO_FILES = (".wav", ".mp3", ".flac", ".ogg")
#: The fields of a part, as a caller writes them. ``was``: the label of the
#: old part that it is, for one with another name or number.
PART_KEYS = ("name", "bars", "bpm", "signature", "transition", "colour",
             "was")
MOST_PARTS = 200
LONGEST_S = 3 * 3600.0
#: What the editor of the app takes.
_BPM, _BARS, _SIGNATURE = (1.0, 999.0), (1, 9999), (1, 99)
#: Of a new part, as in the app.
_COLOUR = "#4CAF50"
#: The lead-in is a part, and no tempo makes one shorter than this.
_SHORTEST_LEAD_IN_S = 0.02
#: Deleted blocks named in one text.
_NAMED = 6


@dataclass
class StructureResult:
    written: bool               # False: a dry run, or nothing to change
    revision: str               # of the project file now
    parts: List[str]            # read back from the file
    notes: List[str]
    new_problems: List[Problem]
    version: Optional[int] = None       # number of the state before


def song_structure(store: ProjectStore, path: str, revision: str,
                   song_name: str, create: bool = False,
                   parts: Optional[Sequence[dict]] = None,
                   csv_path: Optional[str] = None,
                   audio: Optional[str] = None,
                   audio_offset_s: Optional[float] = None,
                   blocks: Optional[str] = None, delete_blocks: bool = False,
                   dry_run: bool = False, note: str = "") -> StructureResult:
    """Give a song parts and audio. ``audio_offset_s``: the second of the
    audio file at which the first part starts. It has to be said with a new
    audio file, a wrong guess would shift the whole show. New parts for the
    audio there is start where the old ones did."""
    state: Dict[str, object] = {"notes": [], "copied": None}
    notes: List[str] = state["notes"]
    if blocks not in (None, FOLLOW, STAY):
        raise AuthoringError("bad_choice", f"blocks is {FOLLOW} or {STAY}",
                             [FOLLOW, STAY])
    if parts is not None and csv_path is not None:
        raise AuthoringError("bad_argument", "Give either parts or a csv")
    if parts is None and csv_path is None and audio is None:
        raise AuthoringError("missing_key", "Say what to set: parts, csv or "
                             "audio")
    if audio is not None:
        state["audio_s"] = audio_seconds(audio)

    def change(config) -> bool:
        song = _the_song(config, song_name, create, parts, csv_path)
        before = copy.deepcopy(song)
        state["before"] = before
        state["problems"] = check_song(config, song_name) \
            if not create else []
        # Kept alive with their handles: ids are compared.
        state["items"] = _handles_of(song)
        old_of = {id(item): handle for handle, item in state["items"]}
        old_parts = song.parts
        was = list(range(len(old_parts)))
        if csv_path is not None:
            song.parts = _read_csv(csv_path)
            was = _partners(song.parts, [None] * len(song.parts), before)
        elif parts is not None:
            song.parts, named = _parts_from(parts, before)
            was = _partners(song.parts, named, before)
        has_audio = bool(audio or (song.timeline_data
                                   and song.timeline_data.audio_file_path))
        offset = audio_offset_s
        if offset is None and audio is None and old_parts and has_audio:
            offset = _start_as_before(song, before)
        was = _set_lead_in(song, was, has_audio, offset, notes)
        if offset and offset is not audio_offset_s:
            was = [0, *was[1:]]         # it is the lead-in from before
        clock = SongClock(song)
        if clock.duration > LONGEST_S:
            raise AuthoringError("out_of_range", f"The parts last "
                                 f"{clock.duration / 3600:.1f} hours")
        old_of.update(_place_blocks(song, SongClock(before), clock, was,
                                    blocks, delete_blocks, notes))
        if clock.structure.parts and not _same_grid(before, song):
            # Measured part by part, for the parts there were.
            song.analysis_cache = {}
        if audio is not None:
            if song.timeline_data is None:
                song.timeline_data = TimelineData()
            song.timeline_data.audio_file_path = os.path.basename(audio) \
                if dry_run else _bundle(config, audio, state)
        after = _handles_of(song)
        state["old_of"] = {handle: old_of[id(item)] for handle, item in after
                           if id(item) in old_of}
        return create or bool(compare_songs(before, song))

    try:
        done = store.edit(path, revision, note or _description(
            song_name, create, parts, csv_path, audio), change, dry_run)
    except BaseException:
        _take_back(state["copied"])
        raise
    if not done.written:
        _take_back(state["copied"])
    song = done.config.songs[song_name]
    notes += _about_audio(done.config, song, state.get("audio_s"))
    notes += done.format_note()
    problems = new_problems(state["problems"],
                            check_song(done.config, song_name),
                            state["old_of"])
    if not any(lane.light_blocks for _handle, lane in lanes_of(song)):
        problems = [p for p in problems if p.code != "dark_part"]
    return StructureResult(done.written, done.revision, describe_parts(song),
                           notes, problems, done.version)


def describe_parts(song) -> List[str]:
    clock = SongClock(song)
    return [f"{label}: {part.num_bars} bars {part.signature}, "
            f"{part.bpm:.6g} BPM"
            + (" (gliding there)" if part.transition == "gradual" else "")
            + f", {clock.bounds(label)[0]:.2f} to "
            f"{clock.bounds(label)[1]:.2f} s"
            for label, part in clock.parts.items()]


def _description(song_name, create, parts, csv_path, audio) -> str:
    what = (["new song"] if create else []) \
        + (["parts"] if parts is not None else []) \
        + (["parts from a csv"] if csv_path is not None else []) \
        + (["audio"] if audio is not None else [])
    return f"{song_name}: {', '.join(what)}"


def _the_song(config, name, create, parts, csv_path):
    """The song to change, already in the project when it is a new one."""
    if not create:
        if name not in config.songs:
            error = unknown("song", name, config.songs)
            raise AuthoringError(error.code, f"{error} For a new song say "
                                 f"\"create\": true", error.candidates)
        song = find_song(config, name)
        refuse_uneditable(song)
        return song
    if not isinstance(name, str) or not name.strip() or name != name.strip() \
            or len(name) > 100 or not name.isprintable():
        raise AuthoringError("bad_value", "A song needs a short name without "
                             "spaces around it")
    if name in config.songs:
        raise AuthoringError("song_exists", f"There is a song '{name}' "
                             f"already. Leave create out to change it")
    if parts is None and csv_path is None:
        raise AuthoringError("missing_key", "A new song needs parts or a csv")
    # StructureTab._create_new_show
    song = Song(name=name, timeline_data=TimelineData())
    config.songs[name] = song
    config.setlist.entries.append(SetlistEntry(song=name))
    return song


# -- parts --------------------------------------------------------------------

def _read_csv(path) -> List[ShowPart]:
    from utils.show_io import CSV_FIELDNAMES, read_show_structure_csv
    name = os.path.basename(path)
    try:
        parts = read_show_structure_csv(path, only_utf8=True)
    except KeyError as error:
        raise AuthoringError(
            "bad_csv", f"'{name}' has no column {error}. The first line has "
            f"to be: {','.join(CSV_FIELDNAMES)}", CSV_FIELDNAMES) from None
    except UnicodeDecodeError:
        raise AuthoringError("bad_csv", f"'{name}' is no text in UTF-8"
                             ) from None
    except (ValueError, TypeError) as error:
        raise AuthoringError("bad_csv", f"'{name}' cannot be read: {error}"
                             ) from None
    except OSError as error:
        raise AuthoringError("bad_csv", f"'{name}' cannot be read: "
                             f"{error.strerror}") from None
    if not parts:
        raise AuthoringError("bad_csv", f"'{name}' has no parts")
    for number, part in enumerate(parts, 1):
        for key in ("name", "signature", "transition", "color"):
            setattr(part, key, (getattr(part, key) or "").strip())
        part.color = part.color or _COLOUR
        _check_part(part, f"Line {number + 1} of '{name}'")
    return _not_too_many(parts)


def _parts_from(given, song) -> Tuple[List[ShowPart], List[Optional[str]]]:
    """The parts, and for each the label of the old one it names."""
    if not isinstance(given, (list, tuple)) or not given:
        raise AuthoringError("bad_value", "parts is the list of all parts, "
                             "in their order")
    labels = SongClock(song).labels
    old_of_name: Dict[Tuple[str, int], ShowPart] = {
        key: part for key, part in zip(_numbered(song.parts), song.parts)}
    parts, named, seen = [], [], Counter()
    for number, one in enumerate(given, 1):
        where = f"Part {number}"
        if not isinstance(one, dict):
            raise AuthoringError("bad_value", f"{where} is no mapping such "
                                 f"as {{\"name\": \"Verse\", \"bars\": 8}}")
        for key in one:
            if key not in PART_KEYS:
                raise unknown("key of a part", key, PART_KEYS, every=True)
        was = one.get("was")
        if was is not None and was not in labels:
            raise unknown("part", was, labels)
        if was is not None and was in named:
            raise AuthoringError("bad_value", f"Two parts were '{was}'")
        old = song.parts[labels.index(was)] if was is not None else None
        name = one.get("name", old.name if old else None)
        if not isinstance(name, str) or not name.strip():
            raise AuthoringError("missing_key", f"{where} needs a name")
        name = name.strip()
        old = old or old_of_name.get((name, seen[name]))
        seen[name] += 1
        # What is left out: as it was, else as in the part before.
        like = old or (parts[-1] if parts else None)
        if "bars" not in one and old is None \
                or "bpm" not in one and like is None:
            raise AuthoringError("missing_key", f"{where} '{name}' is new, "
                                 f"it needs bars" + ("" if like else
                                                     " and bpm"))
        part = ShowPart(
            name=name,
            color=one.get("colour", old.color if old else next(
                (p.color for p in parts if p.name == name), _COLOUR)),
            signature=one.get("signature", like.signature if like else "4/4"),
            bpm=one.get("bpm", like.bpm if like else None),
            num_bars=one.get("bars", old.num_bars if old else None),
            transition=one.get("transition",
                               old.transition if old else "instant"))
        _check_part(part, f"{where} '{name}'")
        parts.append(part)
        named.append(was)
    return _not_too_many(parts), named


def _check_part(part, where: str) -> None:
    def refuse(text):
        raise AuthoringError("bad_value", f"{where}: {text}")
    if not part.name or len(part.name) > 100:
        refuse("a part needs a short name")
    bars = part.num_bars
    if isinstance(bars, bool) or not isinstance(bars, int) \
            or not _BARS[0] <= bars <= _BARS[1]:
        refuse(f"bars is a whole number from {_BARS[0]} to {_BARS[1]}, not "
               f"{bars!r}")
    if isinstance(part.bpm, (bool, str)) or not usable_tempo(part.bpm) \
            or not _BPM[0] <= part.bpm <= _BPM[1]:
        refuse(f"bpm is a number from {_BPM[0]:g} to {_BPM[1]:g}, not "
               f"{part.bpm!r}")
    part.bpm = float(part.bpm)
    match = re.fullmatch(r"([0-9]{1,2})/([0-9]{1,2})", part.signature) \
        if isinstance(part.signature, str) else None
    if match is None or not all(
            _SIGNATURE[0] <= int(n) <= _SIGNATURE[1] for n in match.groups()):
        refuse(f"signature is a text such as 4/4 or 6/8, not "
               f"{part.signature!r}")
    if part.transition not in ("instant", "gradual"):
        refuse(f"transition is instant or gradual (the tempo glides there "
               f"from the part before), not {part.transition!r}")
    if not isinstance(part.color, str) \
            or not re.fullmatch(r"#[0-9a-fA-F]{6}", part.color):
        refuse(f"the colour is written as #ff8800, not {part.color!r}")


def _not_too_many(parts):
    if len(parts) > MOST_PARTS:
        raise AuthoringError("out_of_range", f"A song has at most "
                             f"{MOST_PARTS} parts")
    return parts


def _numbered(parts) -> List[Tuple[str, int]]:
    """(name, how many had it before) of each part."""
    seen, out = Counter(), []
    for part in parts:
        out.append((part.name, seen[part.name]))
        seen[part.name] += 1
    return out


def _partners(parts, named, before) -> List[Optional[int]]:
    """For each part the place of the old one it is: the one it names, else
    the one with the same name, the first with the first and so on."""
    labels = SongClock(before).labels
    out = [labels.index(was) if was is not None else None for was in named]
    by_name = {key: place for place, key
               in enumerate(_numbered(before.parts))}
    for number, key in enumerate(_numbered(parts)):
        place = by_name.get(key)
        if out[number] is None and place is not None and place not in out:
            out[number] = place
    return out


def _start_as_before(song, before) -> float:
    """The offset that leaves the first part where it is in the file."""
    if before.parts[0].name != LEAD_IN or len(before.parts) < 2 \
            or song.parts and song.parts[0].name == LEAD_IN:
        return 0.0
    return SongClock(before).structure.parts[1].start_time


def _set_lead_in(song, was, has_audio, offset, notes):
    """Put the time of the audio file before the first part into a part."""
    if not has_audio:
        if offset is not None:
            raise AuthoringError("no_audio", "audio_offset_s says where the "
                                 "song starts in its audio file, but there "
                                 "is none")
        return was
    if offset is None:
        raise AuthoringError(
            "missing_key", "Say audio_offset_s: the second of the audio file "
            "at which the first part starts, 0 when they start together. Ask "
            "the user whether the file has a click or a pause at the start "
            "that the parts do not have")
    if isinstance(offset, bool) or not isinstance(offset, (int, float)) \
            or not math.isfinite(offset) or offset > 600:
        raise AuthoringError("bad_value", "audio_offset_s is a number of "
                             "seconds, at most 600")
    if offset < 0:
        raise AuthoringError(
            "not_possible", "The app starts the audio file with the song, it "
            "cannot start later. Leave out what the parts have before the "
            "music (a click?), or the user makes a file with silence at the "
            "start")
    if offset < _SHORTEST_LEAD_IN_S:
        if song.parts and song.parts[0].name == LEAD_IN and len(song.parts) \
                > 1:
            notes.append(f"the song keeps its part '{LEAD_IN}', so "
                         f"'{song.parts[1].name}' starts at "
                         f"{SongClock(song).structure.parts[1].start_time:.2f}"
                         f" s of the audio file")
        return was
    old = None
    if len(song.parts) > 1 and song.parts[0].name == LEAD_IN:
        old, was = was[0], was[1:]
        song.parts = song.parts[1:]
    if not song.parts:
        raise AuthoringError("no_parts", "The song has no parts yet, give "
                             "parts or a csv as well")
    first = song.parts[0]
    signature = first.signature
    bar_s = SongClock(replace(song, parts=[replace(
        first, num_bars=1, transition="instant")])).duration
    bars = min(max(1, round(offset / bar_s)), _BARS[1])
    bpm = first.bpm * bar_s * bars / offset
    if not _BPM[0] <= bpm <= _BPM[1]:       # far shorter than a bar
        signature, bars, bpm = "1/16", 1, 0.25 * 60 / offset
    song.parts = [ShowPart(LEAD_IN, "#808080", signature, bpm, bars,
                           "instant"),
                  replace(first, transition="instant"), *song.parts[1:]]
    notes.append(f"'{LEAD_IN}' holds the {offset:g} s of the audio file "
                 f"before '{first.name}'. For other tools the song now "
                 f"starts at second 0 of the file")
    return [old, *was]


# -- the blocks that are there ------------------------------------------------

def _place_blocks(song, old_clock, clock, was, how, may_delete,
                  notes) -> Dict[int, str]:
    """{id of a copy that took the place of a block: its old handle}"""
    lanes = [lane for _handle, lane in lanes_of(song)]
    count = sum(len(lane.light_blocks) for lane in lanes)
    if not count or not old_clock.labels:
        return {}
    move = _Move(old_clock, clock, was)
    handles = {id(item): handle for handle, item in _handles_of(song)}
    moved = split = cut = 0
    gone, after = [], []
    for lane in lanes:
        kept = []
        for envelope in lane.light_blocks:
            pieces, lost = move.of(envelope)
            kept += pieces
            if not pieces:
                gone.append(f"{handles[id(envelope)]} "
                            f"{time_range(envelope, old_clock)}")
                continue
            other = lost or len(pieces) > 1
            split += len(pieces) > 1
            cut += lost
            for piece in pieces if other else ():
                touched(piece)
            if other or abs(envelope.start_time - pieces[0].start_time) \
                    + abs(envelope.end_time - pieces[0].end_time) > SAME_S:
                moved += 1
                for piece in pieces:    # as after a move by hand
                    if piece.provenance.startswith("morphed:"):
                        piece.provenance = "hand_edited"
        after.append(kept)
    if not (moved or gone):
        return {}                       # both ways are the same
    if how is None:
        raise AuthoringError(
            "blocks_need_a_decision", f"The song has {count} effect blocks, "
            f"and with these parts {moved + len(gone)} of them are no longer "
            f"at their beats. Say blocks: \"{FOLLOW}\" to move them with "
            f"their parts" + (f" ({len(gone)} have no place any more)"
                              if gone else "")
            + f", or \"{STAY}\" to leave them at their seconds",
            [FOLLOW, STAY])
    if how == STAY:
        late = sum(envelope.end_time > clock.duration + SAME_S
                   for lane in lanes for envelope in lane.light_blocks)
        notes.append(f"all {count} effect blocks stay at their seconds, for "
                     f"{moved + len(gone)} of them these are other beats now"
                     + (f"; {late} reach past the end of the song"
                        if late else ""))
        return {}
    if gone and not may_delete:
        named = ", ".join(gone[:_NAMED]) + (
            f" and {len(gone) - _NAMED} more" if len(gone) > _NAMED else "")
        raise AuthoringError(
            "would_delete", f"{len(gone)} effect blocks are in parts or bars "
            f"that are gone: {named}. When a part only has a new name, name "
            f"the old one with \"was\". Else say \"delete_blocks\": true if "
            f"that is meant, or blocks: \"{STAY}\"")
    for lane, kept in zip(lanes, after):
        lane.light_blocks[:] = kept
    text = f"{moved} of {count} effect blocks moved with their parts"
    if split:
        text += f", {split} of them were split where parts were parted"
    if cut:
        text += f", {cut} of them lost what was in bars that are gone"
    if gone:
        text += f"; {len(gone)} were deleted"
    notes.append(text)
    return {copied: handles[id(item)] for copied, item
            in move.origin.items() if id(item) in handles}


class _Move:
    """Where the time of the old parts is in the new ones."""

    def __init__(self, old_clock, clock, was):
        self.old, self.new = old_clock, clock
        # Old part -> new part. What lies past the end stays past it.
        self.to = {old: new for new, old in enumerate(was)
                   if old is not None}
        self.to[len(old_clock.labels)] = len(clock.labels)
        self.origin = {}                # id of a copy -> what it was

    def of(self, envelope) -> Tuple[list, bool]:
        """The effect block at its new places, and whether some of it is
        lost. In one piece as long as its parts still follow each
        other."""
        if not filled(envelope):            # nothing in it to lose
            return [envelope], False
        low, high = content_bounds(envelope)
        runs, lost = [], False
        for place in self._parts_of(low, high):
            if place not in self.to:
                lost = True
            elif runs and runs[-1][-1] == place - 1 \
                    and self.to[place] == self.to[place - 1] + 1:
                runs[-1].append(place)
            else:
                runs.append([place])
        pieces = []
        for run in runs:
            memo = {}
            piece = copy.deepcopy(envelope, memo)
            for item in (envelope, *filled(envelope)):
                self.origin[id(memo[id(item)])] = item
            start = max(low, self._bounds(run[0])[0])
            stop = min(high, self._bounds(run[-1])[1])
            if (len(runs) > 1 or lost) and not clip(piece, start, stop):
                continue
            here, less = self._carry(piece, run)
            lost = lost or less
            if here:
                pieces.append(piece)
        return pieces, lost

    def _parts_of(self, low, high) -> List[int]:
        return [place for place in range(len(self.old.labels) + 1)
                if self._bounds(place)[0] < high - SAME_S
                and self._bounds(place)[1] > low + SAME_S]

    def _bounds(self, place) -> Tuple[float, float]:
        if place == len(self.old.labels):
            return self.old.duration, math.inf
        return self.old.bounds(self.old.labels[place])

    def _carry(self, envelope, run) -> Tuple[bool, bool]:
        """(something is left, something is lost)"""
        lost = False
        for name in ("dimmer_blocks", "colour_blocks", "movement_blocks",
                     "special_blocks"):
            kept = []
            for block in getattr(envelope, name):
                start, end = block.start_time, block.end_time
                new_start, less = self._there(start, run, False)
                new_end, more = self._there(end, run, True)
                lost = lost or less or more
                if new_end - new_start < SHORTEST_S:
                    lost = True
                    continue
                for ramp, sign in (("ramp_in", 1), ("ramp_out", -1)):
                    length = getattr(block, ramp, 0)
                    if length > 0:
                        edge = start if sign > 0 else end
                        here = new_start if sign > 0 else new_end
                        there = self._there(edge + sign * length, run,
                                            sign > 0)[0]
                        setattr(block, ramp, min(abs(there - here),
                                                 new_end - new_start))
                block.start_time, block.end_time = new_start, new_end
                kept.append(block)
            setattr(envelope, name, kept)
        if not filled(envelope):
            return False, True
        envelope.update_envelope_bounds()
        return True, lost

    def _there(self, seconds, run, is_end) -> Tuple[float, bool]:
        """The new time, and whether it had to come forward because the
        part is shorter now. On a border an end belongs to the part before
        it, a start to the one after it."""
        place = next((p for p in run if seconds < self._bounds(p)[1] + (
            SAME_S if is_end else -SAME_S)), run[-1])
        if place == len(self.old.labels):
            return self._kept(seconds, self.new.duration
                              + seconds - self.old.duration), False
        old = self.old.labels[place]
        new = self.new.labels[self.to[place]]
        beats = max(0.0, self.old.beat_at(old, seconds))
        room = self.new.beats_in(new)
        return self._kept(seconds, self.new.at_beat(
            new, min(beats, room))), beats > room + 1e-3

    @staticmethod
    def _kept(old: float, new: float) -> float:
        return old if abs(old - new) <= SAME_S else new


def _same_grid(before, song) -> bool:
    one, two = SongClock(before), SongClock(song)
    return len(one.labels) == len(two.labels) and all(
        abs(a - b) <= SAME_S for old, new in zip(one.labels, two.labels)
        for a, b in zip(one.bounds(old), two.bounds(new)))


def _handles_of(song) -> list:
    return [found for lane_handle, lane in lanes_of(song)
            for found in all_of(lane_handle, lane)]


# -- audio --------------------------------------------------------------------

def audio_seconds(path: str) -> Optional[float]:
    """How long the file lasts, None when nothing here can tell. One that
    cannot be read is refused."""
    name = os.path.basename(path)
    if not name.lower().endswith(AUDIO_FILES):
        raise AuthoringError("not_audio", f"'{name}' is no audio file "
                             f"({', '.join(AUDIO_FILES)})")
    try:
        import soundfile
    except (ImportError, OSError):
        return None
    try:
        seconds = float(soundfile.info(path).duration)
    except (RuntimeError, OSError):
        seconds = 0.0
    if not seconds > 0:
        raise AuthoringError("audio_unreadable", f"The audio file '{name}' "
                             f"cannot be read")
    return seconds


def _bundle(config, audio: str, state) -> str:
    """Copy the file to where the app keeps the audio of a project. Never
    over another one."""
    from utils.audio_bundle import bundle_audio_file
    try:
        folder = config.audio_bundle_dir(create=True)
        there = set(os.listdir(folder))
        name = bundle_audio_file(audio, folder)
    except OSError as error:
        raise AuthoringError("cannot_write", f"The audio file could not be "
                             f"copied to the project ({error.strerror})"
                             ) from error
    if name not in there:
        state["copied"] = os.path.join(folder, name)
    return name


def _take_back(copied: Optional[str]) -> None:
    if copied:
        try:
            os.remove(copied)
        except OSError:
            pass


def _about_audio(config, song, seconds) -> List[str]:
    if not (song.timeline_data and song.timeline_data.audio_file_path):
        return []
    if seconds is None:
        from analysis.music import audio_path
        try:
            seconds = audio_seconds(audio_path(config, song))
        except AuthoringError as error:
            return [str(error)]
    if seconds is None:
        return []
    return [f"the parts last {SongClock(song).duration:.2f} s, the audio "
            f"file {seconds:.2f} s"]
