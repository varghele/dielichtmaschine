"""Edits of a song: a batch of operations, all of them or none.

An operation is a mapping with the name of the operation under "op"::

    {"op": "add_block", "lane": "L2", "start": {"part": "Chorus"},
     "end": {"part": "Chorus", "bar": 5},
     "dimmer": {"effect_type": "pulse", "intensity": 220},
     "colour": {"red": 255}}

First every operation is checked against the vocabulary, the project and
the song. Handles mean the song as it was before the batch; a new lane gets
a "ref" by which later operations name it. Then they are applied in their
order to a copy, which only takes the place of the song when all went well.

The rules are those of the app: what it has without Qt is used
(utils/sublane_edit.py, utils/envelope_edit.py, Riff.to_light_block), what
is in its widgets is written again here, and tests compare the two.
"""

import copy
import math
import re
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Callable, Dict, List, Optional, Sequence

from authoring.check import Problem, check_song
from authoring.difference import compare_songs, new_problems, same
from authoring.errors import AuthoringError, unknown
from authoring.handles import SUBLANES, blocks_of, envelopes_of, lanes_of, \
    resolve
from authoring.outline import find_song
from authoring.project_store import ProjectStore
from authoring.song_time import SAME_S, SongClock
from authoring.vocabulary import FIELDS, NOT_OFFERED, PLANES
from config.models import (ColourBlock, DimmerBlock, LightBlock, LightLane,
                           MovementBlock, SpecialBlock, TimelineData)
from effects.content import look_moves
from utils import envelope_edit, sublane_edit
from utils.target_resolver import parse_target, validate_targets
from utils.timeline_sampling import crossfade_predecessor

#: Shortest block that can be made, and shortest an edge can be moved to
#: (LightBlockWidget.MIN_SUBLANE_BLOCK_DURATION, envelope_edit).
SHORTEST_NEW_S = 0.05
SHORTEST_S = envelope_edit.MIN_DURATION
MOST_OPERATIONS = 200
#: Faulty operations named in one error.
ERRORS_SHOWN = 5

_CLASSES = {"dimmer": DimmerBlock, "colour": ColourBlock,
            "movement": MovementBlock, "special": SpecialBlock}
_ATTRS = {kind: attr for attr, kind in SUBLANES.values()}
_AIMS = ("target_plane_name", "target_spot_name", "target_point")
_RGB = ("red", "green", "blue")
_LEVELS = _RGB + ("white", "amber", "uv", "lime", "cyan", "magenta",
                  "yellow")

#: Operation -> (keys it needs, keys it may have).
OPERATIONS = {
    "add_lane": (("targets",), ("name", "ref", "before")),
    "update_lane": (("lane",), ("name", "targets", "muted", "solo")),
    "remove_lane": (("lane",), ()),
    "add_block": ((), ("lane", "block", "start", "end", "name", *FIELDS)),
    "update_block": (("block",), ("start", "end", "how", "name", "set")),
    "update_blocks": (("kind",), ("part", "start", "end", "lanes", "set",
                                  "scale")),
    "remove_block": (("block",), ()),
    "insert_riff": (("lane", "riff", "at"), ("replace",)),
    "copy_part": (("from", "to"), ("lanes", "replace")),
    "clear_range": ((), ("part", "start", "end", "lanes")),
}


@dataclass
class EditResult:
    written: bool               # False: a dry run, or nothing to change
    revision: str               # of the project file now
    changes: List[str]          # read back from the file
    notes: List[str]            # what the operations did beyond their words
    new_problems: List[Problem]
    lanes: Dict[str, str]       # ref -> handle of the new lane
    version: Optional[int] = None       # number of the state before
    before: object = None       # the song as it was
    config: object = None       # the project now


@dataclass
class Applied:
    """A batch that went well, on the project in memory."""
    notes: List[str] = field(default_factory=list)
    lanes: Dict[str, str] = field(default_factory=dict)
    #: Handle now -> handle before the batch, of what was there already.
    old_of: Dict[str, str] = field(default_factory=dict)


def song_edit(store: ProjectStore, path: str, revision: str, song_name: str,
              operations: Sequence[dict], dry_run: bool = False,
              note: str = "", riffs=None) -> EditResult:
    """Edit a song in the project file ``path``. ``note``: a few words for
    the history. ``dry_run``: say what would happen, write nothing."""
    state = {}

    def change(config) -> bool:
        song = find_song(config, song_name)
        state["song"] = song
        state["problems"] = check_song(config, song_name)
        state["applied"] = apply_operations(config, song_name, operations,
                                            riffs)
        return not same(song, config.songs[song_name])

    done = store.edit(path, revision,
                      note or _description(song_name, operations), change,
                      dry_run)
    applied = state["applied"]
    applied.notes += done.format_note()
    return EditResult(
        written=done.written, revision=done.revision,
        changes=compare_songs(state["song"], done.config.songs[song_name],
                              old_of=applied.old_of),
        notes=applied.notes, lanes=applied.lanes, version=done.version,
        new_problems=new_problems(
            state["problems"], check_song(done.config, song_name),
            applied.old_of), before=state["song"], config=done.config)


def apply_operations(config, song_name: str, operations: Sequence[dict],
                     riffs=None) -> Applied:
    """Apply the operations to the song in ``config``, all or none. The
    song becomes another object; the one from before is not touched."""
    song = find_song(config, song_name)
    refuse_uneditable(song)
    if not song.parts:
        raise AuthoringError(
            "no_parts", f"The song '{song_name}' has no parts, so no bars "
            f"and no length. Give it parts first")
    batch = _Batch(config, song, riffs)
    applied = batch.run(operations)
    config.songs[song_name] = batch.song
    return applied


def refuse_uneditable(song) -> None:
    if song.locked:
        raise AuthoringError(
            "song_locked", f"The song '{song.name}' is locked. The user can "
            f"unlock it in the app")
    if song.timeline_data is None and song.effects:
        raise AuthoringError(
            "old_song", f"The song '{song.name}' is in the old format "
            f"without a timeline. Open it in the app and save it once")


def _description(song_name: str, operations) -> str:
    counts = Counter(str(operation.get("op")) for operation in operations
                     if isinstance(operation, dict)) \
        if isinstance(operations, (list, tuple)) else {}
    return f"{song_name}: " + ", ".join(
        name if count == 1 else f"{count} {name}"
        for name, count in counts.items())


class _Batch:
    def __init__(self, config, song, riffs):
        self.config = config
        self.song = replace(song, timeline_data=copy.deepcopy(
            song.timeline_data) or TimelineData())
        self.lanes: List[LightLane] = self.song.timeline_data.lanes
        self.clock = SongClock(song)
        self._riffs = riffs
        self.refs: Dict[str, LightLane] = {}
        self.notes: List[str] = []
        self.label = ""                 # of the operation in its turn
        # (block, wanted flag, text for an error), see _finish
        self.crossfades: List[tuple] = []
        #: Everything that has a handle, kept alive: ids are compared.
        self.before = [(handle, item) for lane_handle, lane
                       in lanes_of(self.song)
                       for handle, item in all_of(lane_handle, lane)]
        self.handle_of = {id(item): handle for handle, item in self.before}
        self.edges = sorted({t for _handle, item in self.before
                             if not isinstance(item, LightLane)
                             for t in (item.start_time, item.end_time)})
        #: Overlaps that are not new, per lane.
        self.overlaps = {id(lane): sublane_edit.overlap_kinds(
            lane.light_blocks) for lane in self.lanes}

    def run(self, operations) -> Applied:
        if not isinstance(operations, (list, tuple)) or not operations \
                or len(operations) > MOST_OPERATIONS:
            raise AuthoringError(
                "bad_operations", f"Give a list of 1 to {MOST_OPERATIONS} "
                f"operations")
        steps, errors = [], []
        for number, operation in enumerate(operations, 1):
            self.label = _label(number, operation)
            try:
                steps.append((self.label, self._check(operation)))
            except AuthoringError as error:
                errors.append((self.label, error))
        if errors:
            _raise(errors)
        for self.label, step in steps:
            try:
                step()
            except AuthoringError as error:
                _raise([(self.label, error)])
        self._finish()
        after = [(handle, item) for lane_handle, lane in lanes_of(self.song)
                 for handle, item in all_of(lane_handle, lane)]
        return Applied(
            notes=self.notes,
            lanes={ref: handle for handle, lane in lanes_of(self.song)
                   for ref, new in self.refs.items() if new is lane},
            old_of={handle: self.handle_of[id(item)]
                    for handle, item in after if id(item) in self.handle_of})

    def _finish(self) -> None:
        """Overlaps the batch made crossfade, as after an edit in the app
        (D4 of docs/timeline-ramps-plan.md); older hard cuts stay."""
        as_cut = [block for block, wanted, _label in self.crossfades
                  if not wanted]
        for lane in self.lanes:
            for block in sublane_edit.flag_new_overlaps(
                    lane.light_blocks, self.overlaps.get(id(lane), {})):
                if any(block is cut for cut in as_cut):
                    block.crossfade = False
        for block, wanted, label in self.crossfades:
            attr = _ATTRS[_kind_of(block)]
            for lane in self.lanes:
                blocks = sublane_edit.sublane_blocks(lane.light_blocks, attr)
                if wanted and any(b is block for b in blocks) \
                        and crossfade_predecessor(blocks, block) is None:
                    _raise([(label, AuthoringError(
                        "no_effect", "crossfade does nothing here: the block "
                        "does not start inside of an earlier one that ends "
                        "before it"))])

    # -- checking one operation -------------------------------------------

    def _check(self, operation) -> Callable[[], None]:
        if not isinstance(operation, dict):
            raise AuthoringError("bad_operation", "An operation is a "
                                 "mapping such as {\"op\": \"remove_block\", "
                                 "\"block\": \"L1.B2\"}")
        name = operation.get("op")
        if name not in OPERATIONS:
            raise unknown("operation", name, OPERATIONS, every=True)
        needed, allowed = OPERATIONS[name]
        for key in operation:
            if key != "op" and key not in needed + allowed:
                if name == "update_block" and any(
                        key in _names(kind) for kind in FIELDS):
                    raise AuthoringError(
                        "unknown_key", f"'{key}' is a field of the block, "
                        f"so it goes into \"set\": {{\"{key}\": ...}}")
                raise unknown("key", key, needed + allowed, every=True)
        missing = [key for key in needed if key not in operation]
        if missing:
            raise AuthoringError(
                "missing_key", f"It needs {', '.join(missing)}")
        return getattr(self, f"_check_{name}")(
            {key: value for key, value in operation.items() if key != "op"})

    def _check_add_lane(self, given):
        name = _text(given, "name")
        lane = LightLane(name=name, fixture_targets=self._targets(given))
        ref = given.get("ref")
        if ref is not None:
            if not isinstance(ref, str) or not ref \
                    or re.fullmatch(r"L\d+(\..*)?", ref):
                raise AuthoringError("bad_ref", "A ref is a word of your own "
                                     "that is no handle, such as \"pars\"")
            if ref in self.refs:
                raise AuthoringError("bad_ref", f"The ref '{ref}' is used "
                                     f"twice")
        before = self._lane(given["before"]) if "before" in given else None
        # From here on later operations know it.
        if ref is not None:
            self.refs[ref] = lane

        def add():
            if not lane.name:
                lane.name = self._free_name()
            place = len(self.lanes) if before is None \
                else self._place_of(before)
            self.lanes.insert(place, lane)
        return add

    def _check_update_lane(self, given):
        lane = self._lane(given["lane"])
        values = {}
        if "name" in given:
            values["name"] = _text(given, "name")
            if not values["name"]:
                raise AuthoringError("bad_value", "A lane needs a name")
        if "targets" in given:
            values["fixture_targets"] = self._targets(given)
        for key in ("muted", "solo"):
            if key in given:
                values[key] = _flag(given, key)
        if not values:
            raise AuthoringError("missing_key", "Say what to change: name, "
                                 "targets, muted or solo")

        def update():
            self._place_of(lane)
            for key, value in values.items():
                setattr(lane, key, value)
        return update

    def _check_remove_lane(self, given):
        lane = self._lane(given["lane"])

        def remove():
            del self.lanes[self._place_of(lane)]
        return remove

    def _check_add_block(self, given):
        if ("lane" in given) == ("block" in given):
            raise AuthoringError(
                "missing_key", "It needs either lane, for a new effect "
                "block, or block, an effect block such as L1.B2 to add to")
        lane, envelope = (self._envelope(given["block"]) if "block" in given
                          else (self._lane(given["lane"]), None))
        if envelope is None:
            if "start" not in given or "end" not in given:
                raise AuthoringError("missing_key", "It needs start and end")
        elif "name" in given:
            raise AuthoringError("unknown_key", "The name of an effect "
                                 "block is changed with update_block")
        start = self._time(given["start"]) if "start" in given \
            else envelope.start_time
        end = self._time(given["end"]) if "end" in given \
            else envelope.end_time
        blocks = [(kind, self._new_block(kind, one, start, end))
                  for kind in FIELDS if kind in given
                  for one in _listed(given[kind], kind)]
        if not blocks:
            raise AuthoringError(
                "missing_key", "It needs at least one of "
                + ", ".join(FIELDS) + "; {} takes the defaults")
        name = _text(given, "name") or None

        def add():
            target = envelope
            if target is None:
                target = LightBlock(start, end, "", name=name)
            for kind, block in blocks:
                _refuse_special_overlap(target, kind, block)
                getattr(target, _ATTRS[kind]).append(block)
            target.update_envelope_bounds()
            self._place_of(lane)
            if envelope is None:
                lane.light_blocks.append(target)
            else:
                self._alive(lane, envelope)
                touched(envelope)
        return add

    def _new_block(self, kind, given, start, end):
        if not isinstance(given, dict):
            raise AuthoringError("bad_value", f"{kind} is a mapping of "
                                 f"fields, or a list of them")
        fields = dict(given)
        block = _CLASSES[kind](
            self._time(fields.pop("start")) if "start" in fields else start,
            self._time(fields.pop("end")) if "end" in fields else end)
        _refuse_short(block.start_time, block.end_time, SHORTEST_NEW_S)
        # As in the app: white, unless something says another colour.
        if kind == "colour" and not {
                *_LEVELS, "palette_role", "color_wheel_position"
                } & fields.keys():
            block.red = block.green = block.blue = 255.0
        self._set_fields(kind, block, fields)
        return block

    def _check_update_block(self, given):
        found = resolve(self.song, given["block"])
        if found.envelope is None:
            raise AuthoringError("not_a_block", f"{given['block']} is a "
                                 f"lane; use update_lane")
        if len(given) == 1:
            raise AuthoringError("missing_key", "Say what to change: start, "
                                 "end, name or set")
        start = self._time(given["start"]) if "start" in given else None
        end = self._time(given["end"]) if "end" in given else None
        if None not in (start, end):
            _refuse_short(start, end, SHORTEST_S)
        if found.block is None:
            return self._check_update_envelope(found, given, start, end)
        for key in ("how", "name"):
            if key in given:
                raise AuthoringError(
                    "unknown_key", f"{key} is for whole effect blocks such "
                    f"as {given['block'].rsplit('.', 1)[0]}")
        fields = given.get("set", {})
        if not isinstance(fields, dict):
            raise AuthoringError("bad_value", "set is a mapping of fields")
        kind, block = found.kind, found.block
        # Checked on a copy now, set on the block in its turn.
        self._set_fields(kind, copy.deepcopy(block), fields, checking=True)

        def update():
            self._alive(found.lane, found.envelope, block)
            new_start, new_end = block.start_time, block.end_time
            if start is not None:
                new_start = start
                if end is None:
                    new_end = start + (block.end_time - block.start_time)
            if end is not None:
                new_end = end
            if (new_start, new_end) != (block.start_time, block.end_time):
                _refuse_short(new_start, new_end, SHORTEST_S)
                block.start_time, block.end_time = new_start, new_end
                _refuse_special_overlap(found.envelope, kind, block)
            self._set_fields(kind, block, fields)
            found.envelope.update_envelope_bounds()
            touched(found.envelope)
        return update

    def _check_update_envelope(self, found, given, start, end):
        lane, envelope = found.lane, found.envelope
        if "set" in given:
            inside = [handle for handle, _kind, _block
                      in blocks_of(given["block"], envelope)]
            raise AuthoringError(
                "not_a_block", f"{given['block']} is an effect block; the "
                f"fields belong to the blocks in it: "
                f"{', '.join(inside) or 'none'}", inside)
        how = given.get("how", "move")
        if how not in ("move", "trim", "stretch"):
            raise AuthoringError("bad_choice", "how is move, trim or stretch",
                                 ["move", "trim", "stretch"])
        if how == "move" and end is not None:
            raise AuthoringError(
                "missing_key", "A new end needs how: trim cuts what is "
                "outside, stretch scales what is inside. Without an end the "
                "block moves to the start and keeps its length")
        if "how" in given and start is None and end is None:
            raise AuthoringError("missing_key", f"{how} needs a start or an "
                                 f"end")
        name = _text(given, "name")

        def update():
            self._alive(lane, envelope)
            if how == "move" and start is not None:
                _shift(envelope, start - envelope.start_time)
                if envelope.provenance.startswith("morphed:"):
                    envelope.provenance = "hand_edited"
            elif how != "move":
                self._set_edges(envelope, start, end, how == "stretch")
                touched(envelope)
            if "name" in given:
                envelope.name = name or None
        return update

    @staticmethod
    def _set_edges(envelope, start, end, stretch: bool) -> None:
        state = envelope_edit.EnvelopeState.capture(envelope)
        low, high = state.content_bounds()
        new_low = low if start is None else start
        new_high = high if end is None else end
        _refuse_short(new_low, new_high, SHORTEST_S)
        if not stretch and (new_low < low - SAME_S
                            or new_high > high + SAME_S):
            raise AuthoringError(
                "bad_time", f"trim only cuts: the block has nothing outside "
                f"of {low:.2f} to {high:.2f} s. Use stretch to make it "
                f"longer")
        edges = [("left", new_low, low), ("right", new_high, high)]
        if new_low >= high - SHORTEST_S:    # past the other edge
            edges.reverse()
        for edge, new, old in edges:
            if new != old:
                envelope_edit.apply(
                    envelope, envelope_edit.EnvelopeState.capture(envelope),
                    edge, new, stretch)
        if not filled(envelope):
            raise AuthoringError("bad_time", "Nothing would be left of the "
                                 "block; use remove_block")

    def _check_update_blocks(self, given):
        kind = given["kind"]
        if kind not in FIELDS:
            raise unknown("kind", kind, FIELDS, every=True)
        fields, factors = given.get("set", {}), given.get("scale", {})
        if not isinstance(fields, dict) or not isinstance(factors, dict):
            raise AuthoringError("bad_value", "set and scale are mappings "
                                 "of fields")
        if not fields and not factors:
            raise AuthoringError("missing_key", "Say what to change: set or "
                                 "scale")
        specs = {spec.name: spec for spec in FIELDS[kind]}
        for name, factor in factors.items():
            if name not in specs:
                raise unknown(f"{kind} field", name, specs, every=True)
            if specs[name].range is None or name in fields:
                raise AuthoringError("bad_value", f"{name} is in set too"
                                     if name in fields else
                                     f"{name} is no number to scale")
            _number(f"the factor of {name}", factor, 0, 100)
        low, high = self._range(given, whole=True)
        lanes = self._lanes(given)

        def update():
            changed = reaching = cut = 0
            for lane in self._still_there(lanes):
                for envelope in lane.light_blocks:
                    hit = False
                    for block in getattr(envelope, _ATTRS[kind]):
                        if not low - SAME_S <= block.start_time \
                                < high - SAME_S:
                            reaching += block.start_time < low \
                                and block.end_time > low + SAME_S
                            continue
                        values = dict(fields)
                        for name, factor in factors.items():
                            least, most = specs[name].range
                            old = getattr(block, name)
                            new = old * factor
                            cut += not least <= new <= most
                            new = min(max(new, least), most)
                            values[name] = round(new) \
                                if isinstance(old, int) else new
                        self._set_fields(kind, block, values)
                        changed, hit = changed + 1, True
                    if hit:
                        touched(envelope)
            if not changed:
                raise AuthoringError("nothing_to_change", f"No {kind} block "
                                     f"begins there on these lanes")
            self._note(f"{changed} {kind} blocks")
            if cut:
                self._note(f"{cut} values would leave their range and stay "
                           f"at its end")
            if reaching:
                self._note(f"{reaching} blocks reach in from before and "
                           f"were left as they are")
        return update

    def _check_remove_block(self, given):
        found = resolve(self.song, given["block"])
        if found.envelope is None:
            raise AuthoringError("not_a_block", f"{given['block']} is a "
                                 f"lane; use remove_lane")

        def remove():
            if found.block is None:
                self._alive(found.lane, found.envelope)
                _without(found.lane.light_blocks, found.envelope)
                return
            self._alive(found.lane, found.envelope, found.block)
            _without(getattr(found.envelope, _ATTRS[found.kind]),
                     found.block)
            touched(found.envelope)
            if filled(found.envelope):
                found.envelope.update_envelope_bounds()
            else:
                _without(found.lane.light_blocks, found.envelope)
                self._note("nothing was left in the effect block, so it is "
                           "gone too")
        return remove

    def _check_insert_riff(self, given):
        lane = self._lane(given["lane"])
        library = self._library()
        riff = library.get_riff(given["riff"]) \
            if isinstance(given["riff"], str) else None
        if riff is None:
            raise unknown("riff", given["riff"], sorted(library.riffs))
        at = self._time(given["at"])
        over = "replace" in given and _flag(given, "replace")

        def insert():
            self._place_of(lane)
            # The first target decides, as in the app.
            group = self.config.groups.get(parse_target(
                lane.fixture_targets[0])[0]) if lane.fixture_targets \
                else None
            if group is not None:
                fits, reason = riff.is_compatible_with(group)
                if not fits:
                    raise AuthoringError(
                        "riff_does_not_fit", f"The riff {given['riff']} does "
                        f"not fit the lane '{lane.name}'. {reason}")
            new = riff.to_light_block(at, self.clock.structure)
            for block in (new, *filled(new)):
                block.start_time = self._snapped(block.start_time)
                block.end_time = self._snapped(block.end_time)
            hit = [envelope for envelope in lane.light_blocks
                   if meets(envelope, new.start_time, new.end_time)]
            if hit and not over:
                raise AuthoringError(
                    "would_replace", f"The riff lasts until "
                    f"{self.clock.place(new.end_time)} and would delete "
                    f"{self._called(hit)}. Say \"replace\": true if that is "
                    f"meant")
            for envelope in hit:
                _without(lane.light_blocks, envelope)
            lane.light_blocks.append(new)
            # What overlaps inside of a riff is meant that way.
            self.overlaps.setdefault(id(lane), {}).update(
                sublane_edit.overlap_kinds([new]))
        return insert

    def _check_copy_part(self, given):
        source, target = given["from"], given["to"]
        for label in (source, target):
            self._part(label)
        if source == target:
            raise AuthoringError("bad_value", "from and to are the same part")
        lanes = self._lanes(given)
        over = "replace" in given and _flag(given, "replace")
        low, high = self.clock.bounds(target)
        have, room = self.clock.beats_in(source), self.clock.beats_in(target)

        def copy_part():
            start = self.clock.bounds(source)[0]
            stop = self.clock.at_beat(source, min(have, room))
            copies = []
            for lane in self._still_there(lanes):
                for envelope in lane.light_blocks:
                    if meets(envelope, start, stop):
                        piece = copy.deepcopy(envelope)
                        if clip(piece, start, stop):
                            copies.append((lane, piece))
            if not copies:
                raise AuthoringError("nothing_to_copy", f"There is nothing "
                                     f"in '{source}' on these lanes")
            hit = [envelope for lane in self._still_there(lanes)
                   for envelope in lane.light_blocks
                   if meets(envelope, low, high)]
            if hit and not over:
                raise AuthoringError(
                    "would_replace", f"In '{target}' there is already "
                    f"{self._called(hit)}. Say \"replace\": true to clear "
                    f"it first")
            for lane in self._still_there(lanes):
                self._clear(lane, low, high)
            for lane, piece in copies:
                self._carry(piece, source, target)
                lane.light_blocks.append(piece)
            if have > room + 1e-6:
                self._note(f"'{target}' is shorter, the end of '{source}' "
                           f"was cut off")
            elif room > have + 1e-6:
                last = self.clock.place(self.clock.at_beat(target, have))
                self._note(f"'{target}' is longer, nothing was copied to it "
                           f"after {last}")
            if self.clock.beats_per_bar(source) \
                    != self.clock.beats_per_bar(target):
                self._note("the parts have different meters; it was copied "
                           "beat by beat, so the bars do not match")
        return copy_part

    def _check_clear_range(self, given):
        low, high = self._range(given)
        lanes = self._lanes(given)

        def clear():
            counts = [self._clear(lane, low, high)
                      for lane in self._still_there(lanes)]
            gone, cut = map(sum, zip(*counts)) if counts else (0, 0)
            self._note(f"{gone} effect blocks removed, {cut} cut at the "
                       f"border" if gone or cut else
                       "there was nothing to clear")
        return clear

    # -- values -----------------------------------------------------------

    def _set_fields(self, kind, block, given: dict,
                    checking: bool = False) -> None:
        """Set fields of a sublane block as its dialog does, where one
        value decides about others, and refuse one that would do nothing."""
        specs = {spec.name: spec for spec in FIELDS[kind]}
        values = {}
        for name, value in given.items():
            if name in NOT_OFFERED[kind]:
                raise AuthoringError(
                    "not_offered", f"{name} cannot be set: "
                    f"{NOT_OFFERED[kind][name]}")
            if name not in specs:
                raise unknown(f"{kind} field", name, specs, every=True)
            values[name] = self._value(kind, specs[name], value)
        for name, value in values.items():
            setattr(block, name, copy.copy(value))
        if kind == "colour":
            self._settle_colour(block, values)
        elif kind == "movement":
            _settle_movement(block, values)
        if not checking and values.keys() & {"ramp_in", "ramp_out"}:
            length = block.end_time - block.start_time
            if block.ramp_in + block.ramp_out > length + SAME_S:
                raise AuthoringError(
                    "out_of_range", f"The fades take {block.ramp_in:g} + "
                    f"{block.ramp_out:g} s, the block lasts only "
                    f"{length:.2f} s")
        for name, value in values.items():
            if getattr(block, name) != value:
                raise AuthoringError(
                    "no_effect", f"{name} would do nothing: "
                    + _why_not(name, block))
        if "crossfade" in values and not checking:
            self.crossfades.append((block, values["crossfade"],
                                    self.label))

    def _value(self, kind, spec, value):
        name = spec.name
        default = getattr(_CLASSES[kind](0, 1), name)
        if name == "second_color":
            return None if value is None else _numbers(name, value, 3, 0, 255)
        if name == "target_point":
            return None if value is None else _numbers(name, value, 3,
                                                       -1000, 1000)
        if isinstance(default, bool):
            return _flag({name: value}, name)
        if isinstance(default, (int, float)):
            value = _number(name, value, *spec.range)
            if isinstance(default, int):
                if value != int(value):
                    raise AuthoringError("bad_value",
                                         f"{name} is a whole number")
                return int(value)
            return float(value)
        if name == "effect_speed" and isinstance(value, int) \
                and not isinstance(value, bool):
            value = str(value)
        if value is None and not default:
            value = ""
        if not isinstance(value, str):
            raise AuthoringError("bad_value", f"{name} is a text")
        if value == "" and not default:
            return default              # none
        if name in ("target_spot_name", "target_plane_name"):
            what, known = ("mark", self.config.spots) \
                if name == "target_spot_name" else ("plane", PLANES)
            if value not in known:
                raise unknown(what, value, known)
        elif name in ("palette_role", "second_role"):
            if value not in self.song.palette:
                raise unknown("palette role", value, self.song.palette)
        elif name == "look_text":
            from effects.content import TEXT_MAX_LENGTH
            if len(value) > TEXT_MAX_LENGTH:
                raise AuthoringError("out_of_range", f"look_text has at most "
                                     f"{TEXT_MAX_LENGTH} characters")
        elif spec.choices and value not in spec.choices:
            if name in ("effect_type", "look"):
                raise unknown("look" if name == "look" else "effect", value,
                              spec.choices)
            raise AuthoringError(
                "bad_choice", f"{name} '{value}' is none of "
                f"{', '.join(spec.choices)}", spec.choices)
        return value

    def _settle_colour(self, block, given) -> None:
        """ColourBlockDialog.pending_values."""
        if not given.keys() - {"ramp_in", "ramp_out", "crossfade"}:
            return
        if block.look == "text" and not block.look_text:
            raise AuthoringError("missing_key", "The look text needs "
                                 "look_text")
        if block.look == "picture" and not block.look_picture:
            raise AuthoringError("not_offered", "A picture is chosen in the "
                                 "app")
        if block.look != "text":
            block.look_text = ""
        if block.look != "picture":
            block.look_picture = ""
            block.look_fit = block.look_drift = False
        if not block.look:
            block.second_color, block.second_role = None, ""
        if not block.look or not look_moves(block):
            block.effect_speed = "1"
        palette = self.song.palette
        for role, names in ((block.palette_role, _RGB),
                            (block.second_role, ("second_color",))):
            if role in palette:
                rgb = [float(v) for v in palette[role][:3]]
                for name, value in zip(names, rgb if names is _RGB
                                       else [rgb]):
                    setattr(block, name, value)
        if "color_mode" not in given and given.keys() & {
                *_LEVELS, "palette_role"}:
            block.color_mode = "RGB"
        if "color_wheel_position" in given and block.color_mode != "Wheel":
            raise AuthoringError(
                "no_effect", "color_wheel_position would do nothing: the "
                "block is in mode RGB. Set color_mode to Wheel as well")

    def _targets(self, given) -> List[str]:
        targets = given["targets"]
        if not isinstance(targets, (list, tuple)) or not targets \
                or not all(isinstance(target, str) for target in targets):
            raise AuthoringError(
                "bad_value", "targets is a list of groups, or single "
                "fixtures of one such as \"Movers:0\"")
        for target in targets:
            if validate_targets([target], self.config):
                group, index = parse_target(target)
                if group in self.config.groups:
                    count = len(self.config.groups[group].fixtures)
                    raise AuthoringError(
                        "unknown_target", f"The group '{group}' has "
                        f"{count} fixtures, counted from 0; there is no "
                        f"{index}")
                raise unknown("group", group, self.config.groups)
        return list(targets)

    def _time(self, place) -> float:
        return self._snapped(self.clock.seconds(place))

    def _snapped(self, seconds: float) -> float:
        """The edge of a block that is there, when it is the same place:
        files round, and blocks that touch must not overlap by that."""
        at = bisect_left(self.edges, seconds - SAME_S)
        near = [edge for edge in self.edges[at:at + 8]
                if abs(edge - seconds) <= SAME_S]
        return min(near, key=lambda edge: abs(edge - seconds)) if near \
            else seconds

    def _range(self, given, whole: bool = False):
        """Of an operation that takes a part, or start and end."""
        if "part" in given:
            if "start" in given or "end" in given:
                raise AuthoringError("unknown_key", "Give either part, or "
                                     "start and end")
            self._part(given["part"])
            return self.clock.bounds(given["part"])
        if "start" in given and "end" in given:
            low, high = self._time(given["start"]), self._time(given["end"])
            _refuse_short(low, high, SHORTEST_NEW_S)
            return low, high
        if whole and "start" not in given and "end" not in given:
            return -math.inf, math.inf
        raise AuthoringError("missing_key", "It needs part, or start and end")

    def _part(self, label) -> None:
        if not isinstance(label, str):
            raise AuthoringError("bad_value", "A part is named by its label "
                                 "in the outline, such as \"Chorus#2\"")
        self.clock.part(label)

    def _lane(self, name) -> LightLane:
        if isinstance(name, str) and name in self.refs:
            return self.refs[name]
        named = [handle for handle, item in self.before
                 if isinstance(item, LightLane) and item.name == name]
        if len(named) == 1:
            name = named[0]
        elif named:
            raise AuthoringError("bad_handle", f"Several lanes are called "
                                 f"'{name}': {', '.join(named)}", named)
        try:
            found = resolve(self.song, name)
        except AuthoringError as error:
            if error.code == "bad_handle" and self.refs:
                raise AuthoringError(
                    "bad_handle", f"'{name}' is neither a handle nor the "
                    f"ref of a lane added before; there are: "
                    f"{', '.join(self.refs)}", self.refs) from None
            raise
        if found.envelope is not None:
            raise AuthoringError("not_a_lane", f"{name} is a block; the lane "
                                 f"is {name.split('.')[0]}")
        return found.lane

    def _lanes(self, given) -> Optional[List[LightLane]]:
        """None for all there are when it is their turn."""
        if "lanes" not in given:
            return None
        names = given["lanes"]
        if not isinstance(names, (list, tuple)) or not names:
            raise AuthoringError("bad_value", "lanes is a list of handles, "
                                 "such as [\"L1\", \"L3\"]")
        lanes = []
        for name in names:
            lane = self._lane(name)
            if not any(lane is other for other in lanes):
                lanes.append(lane)
        return lanes

    def _envelope(self, handle):
        found = resolve(self.song, handle)
        if found.envelope is None or found.block is not None:
            raise AuthoringError("not_a_block", f"{handle} is no effect "
                                 f"block; those look like L1.B2")
        return found.lane, found.envelope

    def _library(self):
        if self._riffs is None:
            from riffs.riff_library import RiffLibrary
            self._riffs = RiffLibrary()
        return self._riffs

    # -- in the song ------------------------------------------------------

    def _note(self, text: str) -> None:
        self.notes.append(f"{self.label}: {text}")

    def _place_of(self, lane) -> int:
        for place, other in enumerate(self.lanes):
            if other is lane:
                return place
        raise AuthoringError("removed_before", "The lane was removed by an "
                             "earlier operation")

    def _still_there(self, lanes) -> List[LightLane]:
        if lanes is None:
            return list(self.lanes)
        for lane in lanes:
            self._place_of(lane)
        return lanes

    def _alive(self, lane, envelope, block=None) -> None:
        """Nothing of it was removed by an earlier operation."""
        self._place_of(lane)
        if not any(other is envelope for other in lane.light_blocks) or (
                block is not None
                and not any(other is block for other in filled(envelope))):
            raise AuthoringError("removed_before", "The block was removed by "
                                 "an earlier operation")

    def _called(self, envelopes) -> str:
        names = [self.handle_of.get(id(envelope), "a block of this batch")
                 for envelope in envelopes]
        return ", ".join(names[:6]) + (
            f" and {len(names) - 6} more" if len(names) > 6 else "")

    def _free_name(self) -> str:
        """ShowsTab._add_new_lane."""
        names = {lane.name for lane in self.lanes}
        number = len(self.lanes) + 1
        while f"Lane {number}" in names:
            number += 1
        return f"Lane {number}"

    def _clear(self, lane, low: float, high: float):
        """(effect blocks removed, cut). One that reaches over both ends
        becomes two."""
        kept, gone, cut = [], 0, 0
        for envelope in lane.light_blocks:
            if not meets(envelope, low, high):
                kept.append(envelope)
                continue
            after = copy.deepcopy(envelope)
            whole = content_bounds(envelope)
            left = low > whole[0] + SAME_S \
                and clip(envelope, whole[0], low)
            right = high < whole[1] - SAME_S \
                and clip(after, high, whole[1])
            if left:
                kept.append(envelope)
            if right:
                if not left:            # it keeps its handle
                    _take_over(envelope, after)
                    after = envelope
                kept.append(after)
            for piece in (envelope, after):
                touched(piece)
            gone += not (left or right)
            cut += bool(left or right)
        lane.light_blocks[:] = kept
        return gone, cut

    # -- between parts ----------------------------------------------------

    def _carry(self, envelope, source: str, target: str) -> None:
        """From one part to the same beats of the other. Fades keep their
        beats, as those of a riff do."""
        def there(seconds):
            return self.clock.at_beat(target,
                                      self.clock.beat_at(source, seconds))
        for block in filled(envelope):
            start, end = block.start_time, block.end_time
            new_start, new_end = there(start), there(end)
            if getattr(block, "ramp_in", 0) > 0:
                block.ramp_in = there(start + block.ramp_in) - new_start
            if getattr(block, "ramp_out", 0) > 0:
                block.ramp_out = new_end - there(end - block.ramp_out)
            block.start_time = self._snapped(new_start)
            block.end_time = self._snapped(new_end)
        envelope.update_envelope_bounds()


# -- small things -------------------------------------------------------------

def _label(number: int, operation) -> str:
    name = operation.get("op") if isinstance(operation, dict) else None
    return f"Operation {number}" + (f" ({name})" if name else "")


def _raise(errors) -> None:
    """One error for all of them, with the code of the first."""
    lines = [f"{label}: {error}" for label, error in errors[:ERRORS_SHOWN]]
    if len(errors) > ERRORS_SHOWN:
        lines.append(f"and {len(errors) - ERRORS_SHOWN} more")
    first = errors[0][1]
    raise AuthoringError(first.code, "Nothing was changed. "
                         + "\n".join(lines), first.candidates) from first


def all_of(lane_handle, lane):
    yield lane_handle, lane
    for handle, envelope in envelopes_of(lane_handle, lane):
        yield handle, envelope
        for name, _kind, block in blocks_of(handle, envelope):
            yield name, block


def filled(envelope) -> list:
    """All sublane blocks of an effect block."""
    return [block for _handle, _kind, block in blocks_of("", envelope)]


def content_bounds(envelope):
    return envelope_edit.EnvelopeState.capture(envelope).content_bounds()


def meets(envelope, low: float, high: float) -> bool:
    return envelope.start_time < high - SAME_S \
        and envelope.end_time > low + SAME_S


def clip(envelope, low: float, high: float) -> bool:
    """Keep what is between the two times, by the rules of a trim.
    False when nothing worth it is left."""
    if not filled(envelope):
        return False
    for edge, time in (("left", low), ("right", high)):
        first, last = content_bounds(envelope)
        if min(last, high) - max(first, low) < SHORTEST_S:
            return False
        if (time - first if edge == "left" else last - time) > 1e-9:
            envelope_edit.apply(
                envelope, envelope_edit.EnvelopeState.capture(envelope),
                edge, time, False)
            if not filled(envelope):
                return False
    for attr, _kind in SUBLANES.values():       # slivers
        blocks = getattr(envelope, attr)
        blocks[:] = [b for b in blocks
                     if b.end_time - b.start_time > SAME_S]
    envelope.update_envelope_bounds()
    return bool(filled(envelope))


def _kind_of(block) -> str:
    return next(kind for kind, cls in _CLASSES.items()
                if type(block) is cls)


def _without(items: list, item) -> None:
    items[:] = [other for other in items if other is not item]


def _take_over(envelope, other) -> None:
    """``envelope`` gets the content of ``other``."""
    for attr, _kind in SUBLANES.values():
        setattr(envelope, attr, getattr(other, attr))
    envelope.start_time, envelope.end_time = other.start_time, other.end_time


def touched(envelope) -> None:
    """LightBlockWidget._mark_hand_edit."""
    envelope.modified = True
    if envelope.provenance.startswith("morphed:"):
        envelope.provenance = "hand_edited"


def _shift(envelope, seconds: float) -> None:
    for block in (envelope, *filled(envelope)):
        block.start_time += seconds
        block.end_time += seconds


def _refuse_short(start: float, end: float, shortest: float) -> None:
    if end - start < shortest - 1e-9:
        raise AuthoringError(
            "bad_time", f"From {start:.2f} to {end:.2f} s is too short; a "
            f"block lasts at least {shortest:g} s" if end > start else
            f"The end ({end:.2f} s) is not after the start ({start:.2f} s)")


def _refuse_special_overlap(envelope, kind: str, block) -> None:
    """LightBlockWidget._check_overlap: they cannot fade into another."""
    if kind == "special" and any(
            block.start_time < other.end_time - SAME_S
            and other.start_time < block.end_time - SAME_S
            for other in envelope.special_blocks if other is not block):
        raise AuthoringError("special_overlap", "Special blocks of one "
                             "effect block cannot overlap")


def _settle_movement(block, given) -> None:
    """MovementBlockDialog.pending_values: one aim replaces the others."""
    aims = [name for name in _AIMS if given.get(name) is not None]
    if len(aims) > 1:
        raise AuthoringError("no_effect", f"A movement has one aim, not "
                             f"{' and '.join(aims)}")
    for name in _AIMS if aims else ():
        if name != aims[0]:
            setattr(block, name, None)
    aim = next((name for name in _AIMS if getattr(block, name)), None)
    raw = given.keys() & {"pan", "tilt"}
    if aim and raw:
        raise AuthoringError(
            "no_effect", f"{' and '.join(sorted(raw))} would do nothing: "
            f"{aim} is the aim. Set it to null as well to aim by hand")
    for axis in ("pan", "tilt"):
        if getattr(block, f"{axis}_min") > getattr(block, f"{axis}_max"):
            raise AuthoringError("out_of_range", f"{axis}_min is above "
                                 f"{axis}_max")


def _why_not(name: str, block) -> str:
    if name in _RGB:
        return (f"the palette role '{block.palette_role}' decides the "
                f"colour. Set palette_role to \"\" as well")
    if name == "second_color" and block.look:
        return (f"the palette role '{block.second_role}' decides it. Set "
                f"second_role to \"\" as well")
    if name == "look_text":
        return "only the look text shows it"
    if name in ("look_fit", "look_drift"):
        return "only the look picture has it"
    if name == "effect_speed" and block.look:
        return "the picture stands still. Set look_drift to true as well"
    return "the block has no look"


def _listed(value, kind: str) -> list:
    if isinstance(value, (list, tuple)):
        if not value:
            raise AuthoringError("bad_value", f"The list of {kind} blocks is "
                                 f"empty")
        return list(value)
    return [value]


def _names(kind: str) -> set:
    return {spec.name for spec in FIELDS[kind]}


def _text(given: dict, key: str) -> str:
    value = given.get(key, "")
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > 200:
        raise AuthoringError("bad_value", f"{key} is a short text")
    return value.strip()


def _flag(given: dict, key: str) -> bool:
    if not isinstance(given[key], bool):
        raise AuthoringError("bad_value", f"{key} is true or false")
    return given[key]


def _number(name: str, value, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not math.isfinite(value):
        raise AuthoringError("bad_value", f"{name} is a number from {low:g} "
                             f"to {high:g}")
    if not low <= value <= high:
        raise AuthoringError("out_of_range", f"{name} {value:g} is outside "
                             f"{low:g} to {high:g}")
    return value


def _numbers(name: str, value, count: int, low, high) -> List[float]:
    if not isinstance(value, (list, tuple)) or len(value) != count:
        raise AuthoringError("bad_value", f"{name} is a list of {count} "
                             f"numbers")
    return [float(_number(name, one, low, high)) for one in value]
