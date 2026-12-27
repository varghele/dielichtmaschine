"""Undo for the rig: one list for the Stage tab and the Fixtures tab, because
both change the same lamps in one order.

How an action becomes a step:

    with self.rig_undo.step("delete", [element]):
        ...change the project as always...

Only the project belongs in there; the tabs and the output are told after it.

``step`` looks at the rig before and after and keeps what differs, field by
field and list by list, never a copy of the project. An action that changed
nothing leaves no step, a step inside a step is part of the outer one. A
mouse drag calls ``begin`` and ``end`` itself.

Undo writes the kept values back into the SAME objects: the output, the views
and the other tabs hold references to them. What was edited elsewhere in the
meantime stays, because a step touches only what it changed. When it cannot be
taken back without losing something (a lamp is gone, a value was changed by
something that is no step), nothing is written, the list ends and the user is
told.

Not steps, because they are about looking: selection, zoom, axes, the active
layer and whether a layer is visible (``NOT_A_STEP``). The grid size is one:
it is a number of the project, typed next to the stage size.
"""

import time
from contextlib import contextmanager
from typing import NamedTuple

from PyQt6.QtCore import QCoreApplication, QEvent, QObject, pyqtSignal
from PyQt6.QtGui import QKeySequence, QUndoCommand, QUndoStack
from PyQt6.QtWidgets import (
    QAbstractSpinBox, QApplication, QComboBox, QLineEdit)

from config.models import (
    Configuration, Fixture, FixtureGroup, Spot, StageElement, StageLayer)
from utils.stage_element_catalog import CATALOG
from utils.timeline_edit_lock import TIMELINE_EDIT_LOCK

#: The lists and tables of the project that hold things of the rig.
LISTS = ("fixtures", "stage_elements", "stage_layers")
TABLES = ("groups", "spots", "universes")
#: The fields of the project itself.
SIZES = ("stage_width", "stage_height", "grid_size", "removed_universes",
         "plot_title")
#: Left alone by undo and redo.
NOT_A_STEP = {StageLayer: ("visible",)}

#: A typed number or a held key is one step until this long a pause.
MERGE_PAUSE_S = 1.5


def step_text(what: str, things=()) -> str:
    """The name of a step in the Edit menu, after "Undo"."""
    if len(things) == 1:
        named = name_of(things[0])
    elif all(isinstance(thing, Fixture) for thing in things):
        named = QCoreApplication.translate(
            "StageUndo", "{0} fixtures").format(len(things))
    elif all(isinstance(thing, FixtureGroup) for thing in things):
        named = QCoreApplication.translate(
            "StageUndo", "{0} groups").format(len(things))
    else:
        named = QCoreApplication.translate(
            "StageUndo", "{0} objects").format(len(things))
    return {
        "add": QCoreApplication.translate("StageUndo", "Add {0}"),
        "delete": QCoreApplication.translate("StageUndo", "Delete {0}"),
        "duplicate": QCoreApplication.translate("StageUndo", "Duplicate {0}"),
        "move": QCoreApplication.translate("StageUndo", "Move {0}"),
        "align": QCoreApplication.translate("StageUndo", "Align {0}"),
        "spread": QCoreApplication.translate("StageUndo", "Spread {0}"),
        "turn": QCoreApplication.translate("StageUndo", "Turn {0}"),
        "resize": QCoreApplication.translate("StageUndo", "Resize {0}"),
        "rename": QCoreApplication.translate("StageUndo", "Rename {0}"),
        "edit": QCoreApplication.translate("StageUndo", "Edit {0}"),
        "height": QCoreApplication.translate("StageUndo", "Set height of {0}"),
        "layer": QCoreApplication.translate("StageUndo", "Set layer of {0}"),
        "number": QCoreApplication.translate("StageUndo", "Number {0}"),
        "set number": QCoreApplication.translate(
            "StageUndo", "Set number of {0}"),
        "orientation": QCoreApplication.translate(
            "StageUndo", "Set orientation of {0}"),
        "mode": QCoreApplication.translate("StageUndo", "Set mode of {0}"),
        "universe": QCoreApplication.translate(
            "StageUndo", "Set universe of {0}"),
        "address": QCoreApplication.translate(
            "StageUndo", "Set address of {0}"),
        "untangle": QCoreApplication.translate(
            "StageUndo", "Untangle addresses"),
        "compact": QCoreApplication.translate(
            "StageUndo", "Compact addresses"),
        "order": QCoreApplication.translate("StageUndo", "Set order of {0}"),
        "matrix": QCoreApplication.translate(
            "StageUndo", "Set matrix grid of {0}"),
        "role": QCoreApplication.translate("StageUndo", "Set role of {0}"),
        "groups": QCoreApplication.translate("StageUndo", "Set groups of {0}"),
        "primary": QCoreApplication.translate(
            "StageUndo", "Set primary group of {0}"),
        "stage size": QCoreApplication.translate(
            "StageUndo", "Change stage size"),
        "grid size": QCoreApplication.translate(
            "StageUndo", "Change grid size"),
        "title block": QCoreApplication.translate(
            "StageUndo", "Change title block"),
    }[what].format(named)


def name_of(thing) -> str:
    """What a thing of the rig is called in a message."""
    if isinstance(thing, StageElement):
        spec = CATALOG.get(thing.kind)
        return thing.label or (spec.label if spec else thing.kind)
    if isinstance(thing, Configuration):
        return QCoreApplication.translate("StageUndo", "Stage")
    name = str(getattr(thing, "name", ""))
    if isinstance(thing, Fixture) and not name.strip():
        return thing.model
    return name


# -- the rig at one moment ---------------------------------------------------

class _Contents(NamedTuple):
    """A list or table and what was in it."""
    holder: object
    items: tuple


_PLAIN = (str, int, float, bool, tuple, type(None))


def _is(a, b) -> bool:
    """The same thing or an equal plain value. Never compares two lamps by
    their fields: a copy equals its original."""
    if a is b:
        return True
    if isinstance(a, float) and isinstance(b, float):
        return abs(a - b) < 1e-9        # metres through pixels and back
    return isinstance(a, _PLAIN) and isinstance(b, _PLAIN) and a == b


def _same(a, b) -> bool:
    if isinstance(a, _Contents) and isinstance(b, _Contents):
        return len(a.items) == len(b.items) and all(
            map(_is, a.items, b.items))
    return _is(a, b)


def _hold(value):
    if isinstance(value, list):
        return _Contents(value, tuple(value))
    if isinstance(value, dict):
        return _Contents(value, tuple(value.items()))
    return value


def _fields(thing) -> dict:
    if isinstance(thing, Configuration):
        return {name: _hold(getattr(thing, name)) for name in SIZES}
    skip = NOT_A_STEP.get(type(thing), ())
    return {name: _hold(value) for name, value in vars(thing).items()
            if name not in skip}


def _pair_ids(members) -> list:
    return [(id(key), id(thing)) for key, thing in members]


def _members(config, name) -> tuple:
    """(key, thing) of a table, (None, thing) of a list."""
    holder = getattr(config, name)
    if name in TABLES:
        return tuple((holder or {}).items())
    return tuple((None, thing) for thing in holder or ())


class RigState:
    """The rig at one moment: every object of it with its values. Shallow,
    under 2 ms for 480 lamps, so it can be taken for every mouse press."""

    def __init__(self, config):
        self.config = config
        self.members = {name: _members(config, name)
                        for name in (*LISTS, *TABLES)}
        self.things = {id(config): (config, _fields(config))}
        for name, pairs in self.members.items():
            if name == "universes":     # edited on the Setup tab only
                continue
            for _key, thing in pairs:
                self.things[id(thing)] = (thing, _fields(thing))
                grid = getattr(thing, "matrix", None)
                if grid is not None:
                    self.things[id(grid)] = (grid, _fields(grid))


def _merged(now, leave, enter, first_counts=False) -> list:
    """The members ``now``, brought from the state ``leave`` to ``enter``.
    What others added or took away in between stays so. ``first_counts``:
    the first has a meaning of its own (the primary group), so nothing
    that was not first gets there."""
    def key(item):
        return item if isinstance(item, _PLAIN) else id(item)

    if list(map(key, now)) == list(map(key, leave)):
        return list(enter)
    left, entered = set(map(key, leave)), set(map(key, enter))
    result = [item for item in now
              if key(item) in entered or key(item) not in left]
    there = set(map(key, result))
    for place, item in enumerate(enter):
        if key(item) in left or key(item) in there:
            continue
        places = {key(other): i for i, other in enumerate(result)}
        # Behind the nearest of those that stood before it. When none of
        # them is left, before the nearest of those behind it.
        at = 0 if place == 0 else next(
            (places[key(other)] + 1 for other in reversed(enter[:place])
             if key(other) in there), None)
        if at is None and not first_counts:
            at = next((places[key(other)] for other in enter[place + 1:]
                       if key(other) in there), None)
        if at is None:
            at = len(result)
        result.insert(at, item)
        there.add(key(item))
    return result


#: The values of a lamp that its group can give.
FROM_GROUP = ("z", "mounting", "yaw", "pitch", "roll")


def _follows_group(thing, name) -> bool:
    """A value of a lamp that is only a copy of the default of its group.
    Every save writes it anew, so it can differ without having been
    edited."""
    if not isinstance(thing, Fixture):
        return False
    if name == "z":
        return thing.z_uses_group_default
    return name in FROM_GROUP \
        and thing.orientation_uses_group_default


class RigChange:
    """What differs between two moments: ``fields`` {(id, name): [thing,
    name, before, after]} and ``members`` {name: (before, after)}."""

    def __init__(self, before: RigState):
        config = self.config = before.config
        self.fields, self.members, self.orders = {}, {}, []
        for thing, old in before.things.values():
            for name, new in _fields(thing).items():
                was = old.get(name)
                if not _same(was, new):
                    self.fields[id(thing), name] = [thing, name, was, new]
                elif was is not new and not isinstance(was, _Contents):
                    # Equal, but a string of its own or metres that went
                    # through pixels: the saved project would look edited.
                    setattr(thing, name, was)
        for thing, name, *_ in list(self.fields.values()):
            if name == "groups":
                # The next save writes the defaults of the other group into
                # the lamp. Once it is in none again, its own ones count.
                for own in FROM_GROUP:
                    if _follows_group(thing, own):
                        value = before.things[id(thing)][1][own]
                        self.fields.setdefault(
                            (id(thing), own), [thing, own, value, value])
        for name, was in before.members.items():
            now = _members(config, name)
            # The very key too: the marker for unsaved changes tells equal
            # strings apart, and a group is filed under that of its first
            # lamp.
            if _pair_ids(was) != _pair_ids(now):
                self.members[name] = (was, now)
        moved = {id(thing) for thing, name, *_ in self.fields.values()
                 if isinstance(thing, Fixture) and name in ("x", "y", "name")}
        if moved:
            # Groups that are ordered by place (and by name where two hang
            # in one) are sorted at the next save.
            self.orders = [
                (group, list(map(id, group.fixtures)))
                for group in config.groups.values()
                if group.order_mode == "spatial"
                and moved & set(map(id, group.fixtures))]

    def __bool__(self):
        return bool(self.fields or self.members)

    def absorb(self, later: "RigChange") -> None:
        """Become the change from before this one to after the later one."""
        for key, entry in later.fields.items():
            mine = self.fields.setdefault(key, entry)
            mine[3] = entry[3]
            if _same(mine[2], mine[3]):
                if not isinstance(mine[2], _Contents):
                    setattr(mine[0], mine[1], mine[2])
                del self.fields[key]
        self.orders = self.orders or later.orders
        for name, (was, now) in later.members.items():
            if name in self.members:
                was = self.members[name][0]
            if _pair_ids(was) == _pair_ids(now):
                self.members.pop(name, None)
            else:
                self.members[name] = was, now

    def goes_on_in(self, later: "RigChange") -> bool:
        """Whether both can be one. Of the lists only the universes, which
        come and go while fixtures walk through them, and only when nothing
        else changed them in between."""
        return {*self.members, *later.members} <= {"universes"} and (
            not (self.members and later.members)
            or _pair_ids(self.members["universes"][1])
            == _pair_ids(later.members["universes"][0]))

    def way(self, forward: bool, name: str) -> tuple:
        """Members of a list before and after going that way."""
        was, now = self.members.get(name, ((), ()))
        return (was, now) if forward else (now, was)

    def moves(self, forward: bool, name: str) -> tuple:
        """The things that leave and those that come, going that way."""
        leave, enter = self.way(forward, name)
        left = {id(thing) for _key, thing in leave}
        entered = {id(thing) for _key, thing in enter}
        return ([thing for _key, thing in leave if id(thing) not in entered],
                [thing for _key, thing in enter if id(thing) not in left])

    def touched(self) -> set:
        """The ids of the things that changed or came or went. Not of lamps
        that only had the default of their group written into them."""
        ids = {id(thing) for thing, name, *_ in self.fields.values()
               if not _follows_group(thing, name)}
        for name in self.members:
            for things in self.moves(True, name):
                ids.update(map(id, things))
        return ids

    def touches_patch(self) -> bool:
        """Whether lamps, groups or universes came or went, or anything the
        table of the Fixtures tab shows."""
        return bool({"fixtures", "groups", "universes"} & set(self.members)) \
            or any(isinstance(thing, Fixture) and name in (
                "name", "universe", "address", "current_mode", "groups")
                   or isinstance(thing, FixtureGroup)
                   and not name.startswith("default_")
                   for thing, name, *_ in self.fields.values())

    # -- may it be done --------------------------------------------------

    def problem(self, forward: bool):
        """What stands in the way: ("gone" or "changed", a name) or None."""
        config = self.config
        present = {id(config)}
        for name in (*LISTS, *TABLES):
            pairs = _members(config, name)
            here = {id(thing) for _key, thing in pairs}
            leaving, entering = self.moves(forward, name)
            for thing in leaving:
                if id(thing) not in here:
                    return "gone", name_of(thing)
            present |= here | set(map(id, entering))
            if name in TABLES and name in self.members:
                taken = {}      # two of one name: one would be lost
                for key, thing in self._table(forward, name):
                    if key in taken:
                        return "changed", name_of(taken[key])
                    taken[key] = thing
        groups = {key for key, _group in self._table(forward, "groups")}
        for lamp in self.moves(forward, "fixtures")[1]:
            for group in lamp.groups:
                if group not in groups:     # deleted or renamed since
                    return "gone", group
        present |= {id(group.matrix) for group in config.groups.values()}
        for thing, name, was, now in self.fields.values():
            if id(thing) not in present:
                return "gone", name_of(thing)
            if _follows_group(thing, name) or _same(was, now):
                continue
            if not isinstance(now if forward else was, _Contents) \
                    and not _same(getattr(thing, name),
                                  was if forward else now):
                return "changed", name_of(thing)
        return self._still_used(forward)

    def _still_used(self, forward: bool):
        """A truss, layer, group or lamp that would go while something that
        is not part of this step holds on to it."""
        def value(thing, name):
            entry = self.fields.get((id(thing), name))
            return (entry[3 if forward else 2] if entry
                    else _hold(getattr(thing, name)))

        trusses = {e.element_id: e for e in
                   self.moves(forward, "stage_elements")[0] if e.element_id}
        layers = {layer.name: layer for layer in
                  self.moves(forward, "stage_layers")[0]}
        groups = {group.name: group for group in
                  self.moves(forward, "groups")[0]}
        going = {id(thing) for name in ("fixtures", "stage_elements")
                 for thing in self.moves(forward, name)[0]}
        for thing in [*self.config.fixtures, *self.config.stage_elements]:
            if id(thing) in going:
                continue
            used = [layers.get(value(thing, "layer"))]
            if isinstance(thing, Fixture):
                used += [trusses.get(value(thing, "docked_to")),
                         *map(groups.get, value(thing, "groups").items)]
            for held in used:
                if held is not None:
                    return "changed", name_of(held)
        # A lamp that would go but that another group got since.
        for group in self.config.groups.values():
            *_, was, now = self.fields.get(
                (id(group), "fixtures"), (None, None, None, None))
            leaves = (was, now) if forward else (now, was)
            taken = set() if was is None else (
                set(map(id, leaves[0].items)) - set(map(id, leaves[1].items)))
            for lamp in group.fixtures:
                if id(lamp) in going and id(lamp) not in taken \
                        and group.name not in groups:
                    return "changed", name_of(lamp)
        return None

    # -- do it -----------------------------------------------------------

    def _table(self, forward: bool, name: str) -> list:
        """(key, thing) of a table once it is done. A thing that got
        another key elsewhere since keeps that one. An equal key is not
        another: the very string of the step goes back, see ``MarkName``."""
        now = _members(self.config, name)
        if name not in self.members:
            return list(now)
        leave, enter = self.way(forward, name)
        if name == "universes":
            # Made for a lamp of this step, but others are patched there by
            # now: it stays, with its ArtNet address.
            going = set(map(id, self.moves(forward, "fixtures")[0]))
            used = {lamp.universe for lamp in self.config.fixtures
                    if id(lamp) not in going}
            here = {id(thing) for _key, thing in enter}
            enter = (*enter, *(
                (key, thing) for key, thing in leave
                if key in used and id(thing) not in here))
        old, keys = ({id(thing): key for key, thing in pairs}
                     for pairs in (leave, enter))
        for key, thing in now:
            if id(thing) not in keys or key not in (
                    old.get(id(thing)), keys[id(thing)]):
                keys[id(thing)] = key
        return [(keys[id(thing)], thing) for thing in _merged(
            [thing for _key, thing in now],
            [thing for _key, thing in leave],
            [thing for _key, thing in enter])]

    def write(self, forward: bool) -> None:
        mixed = []      # groups that were also changed elsewhere since
        for thing, name, was, now in self.fields.values():
            have, want = (was, now) if forward else (now, was)
            if _same(was, now) and not _follows_group(thing, name):
                continue        # it got a value of its own since
            if not isinstance(want, _Contents):
                setattr(thing, name, want)
                continue
            holder, current = want.holder, getattr(thing, name)
            table = isinstance(holder, dict)
            items = want.items
            if isinstance(have, _Contents):
                items = _merged(tuple(current.items() if table else current),
                                have.items, want.items,
                                isinstance(thing, Fixture)
                                and name == "groups")
                if name in ("fixtures", "fixture_order") and not _same(
                        _hold(current), have):
                    mixed.append(thing)
            if table:
                setattr(thing, name, dict(items))
            else:
                holder[:] = items
                if current is not holder:
                    setattr(thing, name, holder)
        for name in self.members:
            table = self._table(forward, name)
            if name in TABLES:
                # A new table: the output reads the old one meanwhile.
                setattr(self.config, name, dict(table))
            else:
                getattr(self.config, name)[:] = [x for _key, x in table]
        for group in mixed:
            # The order by name follows; names may repeat or be new.
            group.fixture_order = [lamp.name for lamp in group.fixtures]
        for group, order in self.orders:
            if list(map(id, group.fixtures)) != order:
                group.apply_fixture_order()


def aims_in(light_blocks) -> list:
    """The movements of light blocks as ``MarkName`` keeps them: a table
    and the key under which it has the name of a mark."""
    return [(vars(block), "target_spot_name") for light_block in light_blocks
            for block in light_block.movement_blocks]


class MarkName:
    """The part of a renamed mark that is not in the rig: every movement,
    MIDI pad and Live position that aims at it. ``tell(old, new)`` reaches
    those outside the project, as it does for the user's own renaming, and
    ``keep_outside(names)`` returns what puts them back (RigUndo)."""

    def __init__(self, config, old: str, new: str, tell, keep_outside):
        self.config, self.old, self.new = config, old, new
        self.tell, self.keep_outside = tell, keep_outside
        self._keep()

    def _keep(self) -> None:
        """What aims at either name now. Some can already carry the new
        one, from a mark that was deleted: that is not renamed back with
        the others. And the very strings go back that were there, because
        the marker for unsaved changes tells equal ones apart."""
        config, names = self.config, (self.old, self.new)
        aims = aims_in(config._all_light_blocks())
        aims += [(vars(effect), "spot") for song in config.songs.values()
                 for effect in song.effects]
        self.aims = [(table, key, table[key], self.old)
                     for table, key in aims if table[key] in names]
        pads = [f"position:mark:{name}" for name in names]
        self.aims += [(table, control, function, pads[0])
                      for board in config.midi_boards.values()
                      for table in (*board.pages, board.shared)
                      for control, function in table.items()
                      if function in pads]
        self.put_back_outside = self.keep_outside(names)

    def go(self, forward: bool) -> None:
        if forward:
            self._keep()
            self.config.rename_spot(self.old, self.new)
            self.tell(self.old, self.new)
            return
        with TIMELINE_EDIT_LOCK:
            self.config.rename_spot(self.new, self.old)
            for table, key, value, renamed in self.aims:
                if table.get(key) == renamed:   # not aimed elsewhere since
                    table[key] = value
        self.tell(self.new, self.old)
        self.put_back_outside()


# -- the list ----------------------------------------------------------------

class RigStep(QUndoCommand):
    """One step of the list. Pushed after it was done."""

    def __init__(self, action: "_OpenStep", change):
        super().__init__()
        self.change, self.parts = change, list(action.parts)
        # Not the action itself: it holds the whole rig as it was.
        self._what, self._named, self._all_about = (
            action.what, action.named, action.about)
        self._describe()
        self.active_layer = action.active_layer
        #: {group: what the shell keeps of it outside the project}
        self.levels = {}
        #: {group: the mark or element its Live position was at}
        self.positions = {}
        self._run, self._pause = action.run, action.pause
        self._last = time.monotonic()
        self._done = True

    def _describe(self) -> None:
        """The name, and what is selected after an undo: of the things it
        is about only those that changed."""
        about = self._all_about
        if len(about) > 1:
            touched = self.change.touched()
            about = [thing for thing in about if id(thing) in touched] \
                or about
        self.about = about
        self.setText(
            step_text(self._what, self._named or about) if self._what
            else QCoreApplication.translate("StageUndo", "Change the stage"))

    def id(self):
        return -1 if self._run is None else 1

    def mergeWith(self, later):
        if self._run != later._run \
                or not self.change.goes_on_in(later.change):
            return False
        if self._pause is not None \
                and later._last - self._last > self._pause:
            return False
        self.change.absorb(later.change)
        self._describe()    # it may be about more lamps now
        self._last = later._last
        self.setObsolete(not self.change)
        return True

    def redo(self):
        if self._done:      # push() calls this for what was just done
            self._done = False
        else:
            self._go(True)

    def undo(self):
        self._go(False)

    def _go(self, forward: bool) -> None:
        for part in self.parts:
            part.go(forward)
        self.change.write(forward)


class _OpenStep:
    """An action that is under way."""

    def __init__(self, state, what, about, run, pause):
        self.state, self.what, self.about = state, what, list(about)
        self.run, self.pause, self.parts = run, pause, []
        #: What the name of the step says, if not ``about``: a copy is
        #: named after its original.
        self.named = None
        #: The active layer before and after, when the action chose another.
        self.active_layer = None


class RigUndo(QObject):
    """The undo list of the rig. The shell owns the one that the tabs
    share; a plan without a shell has its own."""

    #: A step was done and goes on the list; the tabs have not heard of it.
    recorded = pyqtSignal(object)
    #: Before an undo or redo writes to the project. The scene of the plan
    #: has to hear of new outlines before they are there.
    stepping = pyqtSignal()
    #: (step, forward) after an undo or redo: everything has to follow.
    stepped = pyqtSignal(object, bool)
    #: Something to tell the user in the status bar.
    notice = pyqtSignal(str)

    def __init__(self, config=None, parent=None):
        super().__init__(parent)
        self.stack = QUndoStack(self)
        self.config = config
        self._open = None
        #: Whether the mouse is dragging something that is no step.
        self.mouse_busy = lambda: False
        #: Asks before marks go that songs aim at (StageView).
        self.may_delete_marks = lambda names: True
        #: What outside the project aims at marks of these names (the
        #: shell). Returns a function that puts it back as it was.
        self.keep_aims_outside = lambda names: lambda: None

    def follow(self, config) -> None:
        """The project that is open now; another one starts empty."""
        if config is not self.config:
            self.config = config
            self._open = None
            self.stack.clear()

    # -- recording -------------------------------------------------------

    def begin(self, what="", about=(), run=None, pause=MERGE_PAUSE_S):
        """Start a step that ``end`` finishes. One still open (a drag whose
        end never came) is finished first."""
        self.end()
        if self.config is not None:
            self._open = _OpenStep(
                RigState(self.config), what, about, run, pause)
        return self._open

    def end(self, step=None) -> None:
        """Finish the open step, or only ``step`` if that is the one."""
        open_step = self._open
        if open_step is None or step not in (None, open_step):
            return
        self._open = None
        change = RigChange(open_step.state)
        if not change:
            return
        step = RigStep(open_step, change)
        # First: a step that merges into the one before is deleted by push.
        self.recorded.emit(step)
        self.stack.push(step)

    @contextmanager
    def step(self, what="", about=(), run=None, pause=MERGE_PAUSE_S):
        """Everything in here is one step.

        ``what`` is a key of ``step_text``, ``about`` the things it is
        about: they give the name and are selected after an undo. Steps with
        the same ``run`` become one while no more than ``pause`` seconds lie
        between them (None: any time)."""
        if self._open is not None or self.config is None:
            step = self._open
            if step is not None and not step.what:
                step.what, step.about = what, list(about)
            yield step
            return
        step = self.begin(what, about, run, pause)
        try:
            yield step
        finally:
            self.end(step)

    @contextmanager
    def outside(self):
        """Something that is no step may change the rig in here (an import,
        the pre-flight). If it does, the list ends."""
        before = RigState(self.config)
        try:
            yield
        finally:
            if RigChange(before) and self.stack.count():
                self.stack.clear()
                self.notice.emit(QCoreApplication.translate(
                    "StageUndo", "The rig was changed as a whole. The "
                    "undo list is empty now."))

    # -- undo and redo ---------------------------------------------------

    def busy(self) -> bool:
        """While the mouse holds something, and while a menu is open: it
        was made for the things that are there now."""
        return (self._open is not None or bool(self.mouse_busy())
                or QApplication.activePopupWidget() is not None)

    def undo(self) -> None:
        self._go(False)

    def redo(self) -> None:
        self._go(True)

    def _go(self, forward: bool) -> None:
        stack = self.stack
        if self.busy() or not (
                stack.canRedo() if forward else stack.canUndo()):
            return
        step = stack.command(stack.index() - (0 if forward else 1))
        problem = step.change.problem(forward)
        if problem is not None:
            why, name = problem
            text = (QCoreApplication.translate(
                "StageUndo", "\"{0}\" is not possible any more: {1} is no "
                "longer in the project. Nothing was changed, the undo list "
                "is empty now.") if why == "gone"
                else QCoreApplication.translate(
                    "StageUndo", "\"{0}\" is not possible any more: {1} was "
                    "changed or used elsewhere since. Nothing was changed, "
                    "the undo list is empty now."))
            text = text.format(step.text(), name)
            stack.clear()       # deletes the step
            self.notice.emit(text)
            return
        marks = [mark.name for mark in step.change.moves(forward, "spots")[0]
                 if isinstance(mark, Spot)]
        if marks and not self.may_delete_marks(marks):
            return
        self.stepping.emit()
        (stack.redo if forward else stack.undo)()
        self.stepped.emit(step, forward)


# -- the keys in a field -----------------------------------------------------

class _FieldKeys(QObject):
    """Ctrl+Z and Redo in a field of a tab: the field takes back its own
    typing first. Qt lets it have the keys also when there is nothing of
    that left, which is so after Enter or a click on an arrow; then they
    go on to the undo list."""

    def eventFilter(self, field, event):
        if event.type() == QEvent.Type.ShortcutOverride:
            undo = event.matches(QKeySequence.StandardKey.Undo)
            if undo or event.matches(QKeySequence.StandardKey.Redo):
                line = (field if isinstance(field, QLineEdit)
                        else field.lineEdit())
                if line is not None and not (
                        line.isUndoAvailable() if undo
                        else line.isRedoAvailable()):
                    event.ignore()
                    return True
        return False


def share_undo_keys(tab) -> None:
    """All fields that are on the tab now let the undo list have its keys.
    A spin box answers for the line in it, so both are asked."""
    keys = _FieldKeys(tab)
    for kind in (QLineEdit, QAbstractSpinBox, QComboBox):
        for field in tab.findChildren(kind):
            field.installEventFilter(keys)
